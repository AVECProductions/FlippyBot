"""
Deterministic deal math: rule filters, comps stats, profit, confidence, deal score.
Kept free of Django/LLM calls so it's easy to test and tune.
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from decimal import Decimal
from typing import List, Optional

# ─── Tier 0 rules (prioritizer) ───────────────────────────────────────────────

# A low price is the deal itself, not a risk: don't let "too good to be true" flags
# dock confidence. Concrete scam signals (shipping only, stock photos…) still count.
CHEAP_PRICE_FLAG_RE = re.compile(r"too good|too cheap|suspiciously low|(low|cheap) price", re.IGNORECASE)

WANTED_RE = re.compile(r"\b(wanted|wtb|iso|in search of|looking for)\b", re.IGNORECASE)


def tier0_reject_reason(title: str, price: Optional[Decimal]) -> Optional[str]:
    """Return a reason to skip without spending an LLM call, or None to keep."""
    if WANTED_RE.search(title or ""):
        return "wanted/ISO post"
    if price is None:
        return "no price"
    return None


# ─── Comps ────────────────────────────────────────────────────────────────────

def comps_stats(prices: List[float]) -> dict:
    prices = sorted(p for p in prices if p and p > 0)
    if not prices:
        return {"n": 0}
    # Trim outliers once we have enough points.
    if len(prices) >= 6:
        k = max(1, len(prices) // 10)
        prices = prices[k:-k]
    return {"n": len(prices), "median": statistics.median(prices), "min": prices[0], "max": prices[-1]}


ASKING_TO_SALE = 0.88      # asking prices run ~12% above what things actually sell for
LOCAL_ONLY_MIN_COMPS = 5   # with this many comps, skip the LLM valuation


# ─── Profit / confidence ──────────────────────────────────────────────────────

SELL_FRICTION = 0.05       # risk/hassle/negotiation allowance on resale


@dataclass
class DealInputs:
    asking: Optional[float]
    llm_resale: Optional[float]
    llm_confidence: Optional[int]
    local: dict
    id_confidence: int
    distance_mi: Optional[float]
    cost_per_mile: float
    shipping_only: bool = False
    multi_item: bool = False
    priced_separately: bool = False   # several items, each with its own price
    red_flags: List[str] = field(default_factory=list)
    condition_grade: str = "?"


@dataclass
class DealResult:
    resale: Optional[float]
    profit: Optional[float]
    confidence: int
    deal_score: Optional[float]
    breakdown: dict


def blend_resale(llm_resale: Optional[float], local: dict) -> tuple[Optional[float], str]:
    """Blend the LLM estimate with local comps; more comps → more weight on local data."""
    n = local.get("n", 0)
    local_sale = local["median"] * ASKING_TO_SALE if n else None
    if local_sale is not None and llm_resale is None:
        return local_sale, "local"
    if local_sale is None:
        return llm_resale, "llm"
    w = min(n, 10) / 10 * 0.8  # local weight caps at 80%
    return local_sale * w + llm_resale * (1 - w), f"blend(local w={w:.2f})"


def compute_deal(d: DealInputs) -> DealResult:
    resale, source = blend_resale(d.llm_resale, d.local)

    pickup_miles = d.distance_mi if d.distance_mi is not None else 30.0
    pickup_cost = 0.0 if d.shipping_only else pickup_miles * 2 * d.cost_per_mile
    friction = (resale or 0) * SELL_FRICTION

    profit = None
    if resale is not None and d.asking is not None:
        profit = round(resale - d.asking - pickup_cost - friction, 2)

    # Confidence: average of identification and valuation confidence, then adjustments.
    val_conf = d.llm_confidence if d.llm_confidence is not None else 50
    if d.local.get("n", 0) >= LOCAL_ONLY_MIN_COMPS:
        val_conf = max(val_conf, 75)
    conf = 0.5 * d.id_confidence + 0.5 * val_conf
    adjustments = {}
    if d.shipping_only:
        adjustments["shipping_only"] = -15
    if d.multi_item:
        adjustments["multi_item"] = -10
    if d.priced_separately:
        adjustments["priced_separately"] = -10
    if d.distance_mi is None and not d.shipping_only:
        adjustments["unknown_distance"] = -5
    if d.condition_grade == "?":
        adjustments["unknown_condition"] = -10
    flags = [f for f in d.red_flags if not CHEAP_PRICE_FLAG_RE.search(f)]
    if flags:
        adjustments["red_flags"] = -5 * min(len(flags), 4)
    conf = int(max(0, min(100, conf + sum(adjustments.values()))))

    score = round(profit * conf / 100, 2) if profit is not None else None
    return DealResult(
        resale=round(resale, 2) if resale is not None else None,
        profit=profit, confidence=conf, deal_score=score,
        breakdown={
            "resale_source": source, "resale": resale, "asking": d.asking,
            "pickup_miles": pickup_miles, "pickup_cost": round(pickup_cost, 2),
            "sell_friction": round(friction, 2), "local_comps": d.local,
            "llm_resale": d.llm_resale, "llm_confidence": d.llm_confidence,
            "id_confidence": d.id_confidence, "confidence_adjustments": adjustments,
        },
    )


def size_window(category: str, size_cm: Optional[int], boot_mondo: Optional[float]) -> dict:
    """Django filter kwargs selecting comparable sizes."""
    if category in ("ski", "snowboard") and size_cm:
        return {"size_cm__gte": size_cm - 7, "size_cm__lte": size_cm + 7}
    if category == "ski_boot" and boot_mondo:
        return {"boot_mondo__gte": boot_mondo - 1.0, "boot_mondo__lte": boot_mondo + 1.0}
    return {}
