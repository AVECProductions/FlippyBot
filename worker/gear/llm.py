"""
Gemini wrapper for the v2 pipeline.

- Structured output: pass a Pydantic model as `schema`; you get a validated
  instance back (no hand-rolled JSON parsing → no "Extra data" failures).
- Optional images (downloaded from fbcdn URLs, failures skipped).
- Returns token usage + estimated cost so every call lands in PipelineEvent.

Services take an `llm` object with a `.generate(...)` method, so tests can pass
a stub instead of calling the API.
"""
from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any, List, Optional, Sequence, Type

import httpx
from pydantic import BaseModel

log = logging.getLogger("flippy.llm")

IMAGE_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


@dataclass
class LLMResult:
    parsed: Any
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    duration_ms: int = 0
    images_sent: int = 0
    served_model: str = ""  # what Google actually ran (aliases get re-routed)

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out

    @property
    def cost_usd(self) -> float:
        from apps.gear.pricing import cost_usd
        return cost_usd(self.served_model or self.model, self.tokens_in, self.tokens_out)


class LLMError(Exception):
    """The model answered but the answer was unusable — counts against the listing."""


class LLMUnavailable(Exception):
    """Provider-side problem (credits, quota, auth, outage) — NOT the listing's fault.
    Services release claims without counting an error and back off."""


_UNAVAILABLE_CODES = {401, 402, 403, 429, 500, 502, 503, 504}


def _provider_error(e: Exception) -> bool:
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    if code in _UNAVAILABLE_CODES:
        return True
    msg = str(e).upper()
    return any(s in msg for s in ("RESOURCE_EXHAUSTED", "PERMISSION_DENIED", "UNAVAILABLE", "API KEY"))


def download_images(urls: Sequence[str], limit: int = 3, timeout: float = 10.0) -> List[bytes]:
    """Download up to `limit` real images. Videos and other non-images are skipped."""
    from apps.gear.media import image_mime
    out: List[bytes] = []
    with httpx.Client(timeout=timeout, headers={"User-Agent": IMAGE_UA}, follow_redirects=True) as client:
        for url in urls:
            if len(out) >= limit:
                break
            try:
                r = client.get(url)
                if r.status_code == 200 and r.content and image_mime(r.content):
                    out.append(r.content)
            except Exception as e:
                log.debug(f"image download failed: {e}")
    return out


_OVERLOAD_CODES = {500, 502, 503, 504}


def _is_overload(e: Exception) -> bool:
    """Model-specific capacity problems — worth trying another model."""
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    if code in _OVERLOAD_CODES:
        return True
    msg = str(e).upper()
    return any(s in msg for s in ("UNAVAILABLE", "DEADLINE", "HIGH DEMAND", "TIMED OUT", "TIMEOUT"))


def _is_quota(e: Exception) -> bool:
    """429 = rate/quota limit on a model (402 = no credits at all, handled as fatal)."""
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    return code == 429 or ("429" in str(e)[:20] and "RESOURCE_EXHAUSTED" in str(e))


def _retry_delay_s(e: Exception, default: float = 3600.0) -> float:
    """Parse Google's retryDelay ('42592s') if present; cap at 12h, floor at 60s."""
    m = re.search(r"retryDelay'?\"?:\s*'?\"?(\d+(?:\.\d+)?)s", str(e))
    delay = float(m.group(1)) if m else default
    return max(60.0, min(delay, 12 * 3600.0))


class GeminiLLM:
    REQUEST_TIMEOUT_MS = 60_000

    def __init__(self, api_key: Optional[str] = None):
        self._exhausted_until: dict = {}
        from google import genai
        from google.genai import types
        key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not key:
            raise LLMError("GEMINI_API_KEY is not set (worker/.env)")
        self._client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=self.REQUEST_TIMEOUT_MS))

    def generate(self, *, model: str, schema: Type[BaseModel], prompt: str, system: str = "",
                 images: Sequence[bytes] = (), temperature: float = 0.2,
                 max_output_tokens: int = 8192, fallbacks: Sequence[str] = ()) -> LLMResult:
        """Try `model`, then each of `fallbacks` on overload/timeout. Quota/auth errors stop immediately."""
        chain = [model] + [m for m in fallbacks if m != model]
        last: Optional[Exception] = None
        now = time.monotonic()
        for m in chain:
            if self._exhausted_until.get(m, 0) > now:
                continue  # known out of quota; don't waste a call
            try:
                return self._generate_once(m, schema, prompt, system, images, temperature, max_output_tokens)
            except Exception as e:
                last = e
                if _is_overload(e):
                    log.info(f"{m} overloaded/timed out, trying next model: {str(e)[:100]}")
                    continue
                if _is_quota(e):
                    # Per-model quota (e.g. free-tier daily cap): park this model, try the next.
                    delay = _retry_delay_s(e)
                    self._exhausted_until[m] = time.monotonic() + delay
                    log.warning(f"{m} quota exhausted — skipping it for {delay / 60:.0f} min: {str(e)[:120]}")
                    continue
                if _provider_error(e):
                    raise LLMUnavailable(str(e)[:500]) from e
                raise
        raise LLMUnavailable(f"no model available ({', '.join(chain)}): {str(last)[:400]}")

    def _generate_once(self, model, schema, prompt, system, images, temperature, max_output_tokens) -> LLMResult:
        from google.genai import types
        from apps.gear.media import image_mime

        images = [img for img in images if image_mime(img)]
        contents: list = [prompt]
        for img in images:
            contents.append(types.Part.from_bytes(data=img, mime_type=image_mime(img)))

        config = types.GenerateContentConfig(
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            response_mime_type="application/json",
            response_schema=schema,
            system_instruction=system or None,
        )
        start = time.perf_counter()
        resp = self._client.models.generate_content(model=model, contents=contents, config=config)
        ms = int((time.perf_counter() - start) * 1000)

        parsed = getattr(resp, "parsed", None)
        if parsed is None:
            text = getattr(resp, "text", "") or ""
            try:
                parsed = schema.model_validate_json(text)
            except Exception as e:
                raise LLMError(f"unparseable response ({e}); head={text[:200]!r}")

        usage = getattr(resp, "usage_metadata", None)
        return LLMResult(
            parsed=parsed, model=model, duration_ms=ms, images_sent=len(images),
            tokens_in=getattr(usage, "prompt_token_count", 0) or 0,
            tokens_out=getattr(usage, "candidates_token_count", 0) or 0,
            served_model=getattr(resp, "model_version", "") or "",
        )
