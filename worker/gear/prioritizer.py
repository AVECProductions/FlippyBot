"""
Prioritizer — decides what deserves attention first.

raw → queued (priority ≥ threshold) | skipped
Tier 0: free rule checks. Tier 1: one Flash call per batch of ~20 titles.
"""
from __future__ import annotations

from typing import List

from apps.gear.models import GearListing, PipelineSettings, Stage

from . import queue
from .db import retry_on_locked
from .llm import LLMUnavailable
from .prompts import TRIAGE_SYSTEM, TriageBatch, triage_prompt
from .scoring import tier0_reject_reason
from .service import ServiceLoop

BATCH_SIZE = 20
PRICE_DROP_BONUS = 10


def _fmt_price(p) -> str:
    if p is None:
        return "?"
    return "FREE" if p == 0 else f"${p:.0f}"


def prioritize_batch(listings: List[GearListing], llm, settings: PipelineSettings,
                     service: str = "prioritizer") -> dict:
    """Score a claimed batch and advance each listing. Returns counts."""
    counts = {"queued": 0, "skipped": 0, "rule_skipped": 0}

    to_llm = []
    for l in listings:
        reason = tier0_reject_reason(l.title, l.asking_price)
        if reason:
            l.priority, l.priority_reason = 0, f"rule: {reason}"
            queue.advance(l, Stage.SKIPPED, service, fields=["priority", "priority_reason"],
                          detail={"rule": reason})
            counts["rule_skipped"] += 1
        else:
            to_llm.append(l)
    if not to_llm:
        return counts

    rows = [{"idx": i, "title": l.title, "price": _fmt_price(l.asking_price),
             "city": l.city_text or "?", "search": l.search_category or "?"}
            for i, l in enumerate(to_llm)]
    res = llm.generate(model=settings.triage_model, schema=TriageBatch, fallbacks=settings.fallbacks(),
                       prompt=triage_prompt(rows), system=TRIAGE_SYSTEM)
    by_idx = {it.idx: it for it in res.parsed.items}

    per_item_tokens = res.tokens // len(to_llm)
    per_item_cost = res.cost_usd / len(to_llm)
    for i, l in enumerate(to_llm):
        it = by_idx.get(i)
        if it is None:
            queue.fail(l, service, "LLM returned no triage item for this listing")
            continue
        pr = max(0, min(100, int(it.priority)))
        if it.category == "other":
            pr = 0
        if l.original_price and l.asking_price is not None and l.asking_price < l.original_price and pr:
            pr = min(100, pr + PRICE_DROP_BONUS)
        l.priority = pr
        l.priority_reason = it.reason[:500]
        l.category = it.category
        l.identification = {"triage": it.model_dump()}
        to_stage = Stage.QUEUED if pr >= settings.priority_threshold and it.category != "other" else Stage.SKIPPED
        queue.advance(l, to_stage, service,
                      fields=["priority", "priority_reason", "category", "identification"],
                      detail={"priority": pr, "category": it.category, "model": res.served_model or res.model},
                      tokens=per_item_tokens, cost_usd=per_item_cost,
                      duration_ms=res.duration_ms // len(to_llm))
        counts["queued" if to_stage == Stage.QUEUED else "skipped"] += 1
    counts["tokens"], counts["cost_usd"] = res.tokens, res.cost_usd
    return counts


class PrioritizerService(ServiceLoop):
    name = "prioritizer"
    enabled_field = "prioritizer_enabled"
    idle_sleep_s = 10.0

    def __init__(self, stop_event, llm=None):
        super().__init__(stop_event)
        self.llm = llm

    def setup(self):
        if self.llm is None:
            from .llm import GeminiLLM
            self.llm = GeminiLLM()

    def tick(self, settings: PipelineSettings) -> bool:
        batch = queue.claim(Stage.RAW, self.name, limit=BATCH_SIZE)
        if not batch:
            self.set_state("idle", "no raw listings")
            return False
        self.set_state("scoring", f"{len(batch)} listings")
        self.heartbeat(force=True)
        try:
            counts = prioritize_batch(batch, self.llm, settings, self.name)
        except LLMUnavailable as e:
            queue.release(batch)
            return self.provider_down(e)
        except Exception as e:
            self.log.warning(f"batch failed: {e}")
            for l in batch:
                l.refresh_from_db()
                if l.claimed_by == self.name:
                    queue.fail(l, self.name, f"triage batch error: {e}")
            raise
        self.processed_total += len(batch)
        self.log.info(f"scored {len(batch)}: {counts}")
        return True
