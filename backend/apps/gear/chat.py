"""
"Chat with this listing": follow-up Q&A about a specific listing.

Each turn sends Gemini a dossier (listing, photos, identification, valuation,
price history, local comps, the rider's profile + fit) plus the conversation so
far. Google Search grounding is on so spec questions ("what's the waist width?",
"what binding is that?") get real answers; falls back to no-search if the model
rejects the tool.
"""
from __future__ import annotations

import logging
import os
import time
from decimal import Decimal
from functools import lru_cache
from typing import List, Optional, Sequence

import httpx

from .fit import best_fit, board_range, ski_range
from .media import image_mime
from .pricing import cost_usd
from .models import GearListing, ListingChatMessage, PipelineSettings, RiderProfile

log = logging.getLogger("flippy.chat")

MAX_HISTORY = 20  # messages
MAX_PHOTOS = 4
IMAGE_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

SYSTEM = """You are FLIPPY's gear advisor: an expert ski/snowboard tech, boot fitter and
used-gear flipper in Colorado. The user is looking at one Facebook Marketplace listing
and asking follow-up questions about it. They may want to flip it for profit, use it
themselves, or both.

Be direct and concise (short paragraphs or bullets, no fluff). Use the listing data,
photos and the user's rider profile below. When you look something up, prefer
manufacturer specs and reputable reviews. Say clearly when you're unsure or when the
photos don't show something; suggest what to ask the seller or check in person
(base/edge damage, core shots, delam, binding DIN/BSL compatibility, boot liner packing,
sole wear/ISO norm, etc.). When asked, draft short, friendly seller messages or
negotiation offers grounded in the comps and valuation. Use US dollars."""


def _money(v) -> str:
    return "?" if v is None else f"${Decimal(v):,.0f}"


def dossier(listing: GearListing, profiles: Sequence[RiderProfile]) -> str:
    ident = (listing.identification or {}).get("identify") or {}
    val = listing.valuation or {}
    llm_val = val.get("llm") or {}
    comps = val.get("local_comps") or {}
    seller = listing.seller or {}
    lines = [
        "## Listing",
        f"Title: {listing.title}",
        f"Asking: {_money(listing.asking_price)}"
        + (f" (was {_money(listing.original_price)})" if listing.original_price else ""),
        f"Location: {listing.city_text or '?'}"
        + (f", ~{listing.distance_mi:.0f} mi from home" if listing.distance_mi is not None else ""),
        f"Still live: {'yes' if listing.is_live else 'no (sold/removed)'}",
        f"FB condition field: {(listing.raw_attributes or {}).get('condition', '?')}",
        f"Seller: {seller.get('name', '?')}, {seller.get('review_count', '?')} reviews"
        + (", highly rated" if seller.get("highly_rated") else "")
        + (f", on FB since {seller['joined_year']}" if seller.get("joined_year") else ""),
        "",
        "Description:",
        (listing.description or "(none)")[:4000],
        "",
        "## FLIPPY identification",
        f"Product: {listing.catalog_item or '?'} ({listing.category or '?'})",
        f"Size: {listing.size_cm and str(listing.size_cm) + 'cm' or ''}"
        f"{listing.boot_mondo and 'mondo ' + format(listing.boot_mondo, 'g') or ''} {listing.size_text}".strip(),
        f"Gender: {ident.get('gender', '?')}",
        f"Condition grade: {listing.condition_grade or '?'} — {listing.condition_notes}",
        f"Includes: {listing.includes or {}}",
        f"Red flags: {', '.join(ident.get('red_flags') or []) or 'none noted'}",
        f"Retail new (est): {_money(ident.get('retail_price_new_usd'))}",
        f"ID confidence: {listing.id_confidence}%",
        "",
        "## FLIPPY valuation",
        f"Est. resale: {_money(listing.est_resale_value)} (source: {val.get('resale_source', '?')}); "
        f"quick sale ~{_money(llm_val.get('quick_sale_usd'))}; sells in ~{llm_val.get('sell_days_estimate', '?')} days; "
        f"demand {llm_val.get('demand', '?')}",
        f"Est. flip profit: {_money(listing.est_profit)} after pickup + 5% selling friction; confidence {listing.confidence}%",
        f"Valuation reasoning: {llm_val.get('reasoning', '')}",
    ]
    if comps.get("n"):
        lines.append(f"Local comps: {comps['n']} similar listings, median {_money(comps.get('median'))}")
    history = [p for p in listing.price_history.all()]
    if len(history) > 1:
        lines.append("Price history: " + " → ".join(_money(p.price) for p in history))

    active = [p for p in profiles if p.is_active]
    if active:
        lines += ["", "## The user's rider profile(s)"]
        for p in active:
            sr, br = ski_range(p), board_range(p)
            lines.append(
                f"- {p.name}: height {p.height_cm or '?'}cm, weight {p.weight_kg or '?'}kg, "
                f"boot mondo {p.boot_mondo or '?'}" + (f" (last {p.boot_last_mm}mm)" if p.boot_last_mm else "")
                + (f", boot flex {p.boot_flex_min or '?'}–{p.boot_flex_max or '?'}" if (p.boot_flex_min or p.boot_flex_max) else "")
                + (f", best-fitting boot so far: {p.current_boot}" if p.current_boot else "")
                + f", {p.ability}, styles {', '.join(p.styles or []) or '?'}, wants {', '.join(p.wants or []) or 'anything'}, "
                f"gear gender pref {p.gear_gender}, budget {_money(p.max_budget)}"
                + (f", ski range {sr[0]}–{sr[1]}cm" if sr else "")
                + (f", board range {br[0]}–{br[1]}cm" if br else "")
                + (f", wishlist: {', '.join(p.wishlist)}" if p.wishlist else "")
                + (f". Notes: {p.notes}" if p.notes else "")
            )
        fit = best_fit(listing, active)
        if fit:
            lines.append(f"Automatic fit check: {fit['status'].upper()} for {fit['profile']} — "
                         + "; ".join(fit["reasons"]))
    return "\n".join(lines)


@lru_cache(maxsize=64)
def _photo_bytes(urls: tuple) -> tuple:
    out = []
    with httpx.Client(timeout=10, headers={"User-Agent": IMAGE_UA}, follow_redirects=True) as c:
        for u in urls:
            if len(out) >= MAX_PHOTOS:
                break
            try:
                r = c.get(u)
                if r.status_code == 200 and r.content and image_mime(r.content):
                    out.append(r.content)
            except Exception:
                pass
    return tuple(out)


class ChatUnavailable(Exception):
    pass


def _client():
    from google import genai
    from google.genai import types
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not key:
        raise ChatUnavailable("GEMINI_API_KEY is not set in backend/.env")
    return genai.Client(api_key=key, http_options=types.HttpOptions(timeout=90_000))


def _sources(resp) -> List[dict]:
    out, seen = [], set()
    try:
        for cand in resp.candidates or []:
            gm = getattr(cand, "grounding_metadata", None)
            for ch in (getattr(gm, "grounding_chunks", None) or []):
                web = getattr(ch, "web", None)
                if web and web.uri and web.uri not in seen:
                    seen.add(web.uri)
                    out.append({"title": web.title or web.uri, "url": web.uri})
    except Exception:
        pass
    return out[:6]


def reply(listing: GearListing, user, message: str) -> ListingChatMessage:
    """Store the user's message, ask Gemini, store + return the assistant reply."""
    from google.genai import types

    profiles = list(RiderProfile.objects.filter(user=user, is_active=True))
    history = list(ListingChatMessage.objects.filter(listing=listing, user=user)
                   .order_by("-created_at", "-id")[:MAX_HISTORY])[::-1]
    ListingChatMessage.objects.create(listing=listing, user=user, role="user", content=message)

    contents = []
    for m in history:
        contents.append(types.Content(role="user" if m.role == "user" else "model",
                                      parts=[types.Part.from_text(text=m.content)]))
    parts = [types.Part.from_bytes(data=b, mime_type=image_mime(b))
             for b in _photo_bytes(tuple(listing.photos or ()))]
    parts.append(types.Part.from_text(text=message))
    contents.append(types.Content(role="user", parts=parts))

    system = SYSTEM + "\n\n" + dossier(listing, profiles)
    settings = PipelineSettings.get()
    chain = [settings.llm_model] + [m for m in settings.fallbacks() if m != settings.llm_model]

    client = _client()
    last_err: Optional[Exception] = None
    for model in chain:
        for use_search in (True, False):
            cfg = types.GenerateContentConfig(
                system_instruction=system, temperature=0.4, max_output_tokens=2048,
                tools=[types.Tool(google_search=types.GoogleSearch())] if use_search else None,
            )
            start = time.perf_counter()
            try:
                resp = client.models.generate_content(model=model, contents=contents, config=cfg)
            except Exception as e:
                last_err = e
                code = getattr(e, "code", None)
                log.warning(f"chat {model} search={use_search} failed: {str(e)[:160]}")
                if code == 400 and use_search:
                    continue          # tool not supported → retry without search
                break                 # overload/quota → next model
            text = (getattr(resp, "text", "") or "").strip()
            if not text:
                last_err = RuntimeError("empty response")
                break
            usage = getattr(resp, "usage_metadata", None)
            tin = getattr(usage, "prompt_token_count", 0) or 0
            tout = getattr(usage, "candidates_token_count", 0) or 0
            served = getattr(resp, "model_version", "") or model
            cost = cost_usd(served, tin, tout)
            log.info(f"chat {model} {int((time.perf_counter() - start) * 1000)}ms {tin}+{tout} tok")
            return ListingChatMessage.objects.create(
                listing=listing, user=user, role="assistant", content=text, model=served,
                sources=_sources(resp), tokens=tin + tout, cost_usd=Decimal(str(round(cost, 6))),
            )
    raise ChatUnavailable(f"All models failed: {str(last_err)[:300]}")
