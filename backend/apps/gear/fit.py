"""
Does this listing fit a rider? Deterministic, cheap, explainable.

Rules of thumb (standard shop sizing):
- Skis: length relative to height, shifted by ability; touring/powder allow longer, park shorter.
- Snowboards: ~84–90% of height, nudged by build (weight) and ability/style.
- Boots: same mondo shell (26.0/26.5 share a shell) = fit; next shell = close.

Returns a dict the API and alerts both use:
    {"status": "fit"|"close"|"no"|"unknown", "profile": "Me", "profile_id": 1,
     "reasons": [...], "range": "172–182cm", "wishlist_hits": [...], "over_budget": bool}
"""
from __future__ import annotations

import math
from decimal import Decimal
from typing import Iterable, List, Optional, Tuple

RANK = {"fit": 3, "close": 2, "unknown": 1, "no": 0}

# (min offset, max offset) from height in cm
SKI_OFFSETS = {
    "beginner": (-20, -10),
    "intermediate": (-15, -3),
    "advanced": (-10, 3),
    "expert": (-5, 8),
}
BOARD_ABILITY_SHIFT = {"beginner": -3, "intermediate": 0, "advanced": 1, "expert": 2}
CLOSE_MARGIN_CM = 5


def ski_range(p) -> Optional[Tuple[int, int]]:
    if p.ski_length_min and p.ski_length_max:
        return p.ski_length_min, p.ski_length_max
    if not p.height_cm:
        return None
    lo, hi = SKI_OFFSETS.get(p.ability, SKI_OFFSETS["intermediate"])
    styles = set(p.styles or [])
    if styles & {"powder", "touring", "big-mountain", "freeride"}:
        hi += 5
    if "park" in styles:
        lo -= 5
    return p.ski_length_min or p.height_cm + lo, p.ski_length_max or p.height_cm + hi


def board_range(p) -> Optional[Tuple[int, int]]:
    if p.board_length_min and p.board_length_max:
        return p.board_length_min, p.board_length_max
    if not p.height_cm:
        return None
    lo, hi = p.height_cm * 0.84, p.height_cm * 0.90
    shift = BOARD_ABILITY_SHIFT.get(p.ability, 0)
    if p.weight_kg:
        bmi = p.weight_kg / ((p.height_cm / 100) ** 2)
        shift += 3 if bmi >= 27 else (-2 if bmi < 20 else 0)
    styles = set(p.styles or [])
    if styles & {"powder", "freeride", "splitboard", "touring"}:
        hi += 3
    if "park" in styles:
        lo -= 3
    return (p.board_length_min or math.floor(lo + shift), p.board_length_max or math.ceil(hi + shift))


def _shell(mondo: Decimal) -> int:
    """26.0 and 26.5 share a shell → both map to 26."""
    return int(math.floor(float(mondo)))


def _length_status(length: int, rng: Tuple[int, int]) -> str:
    lo, hi = rng
    if lo <= length <= hi:
        return "fit"
    if lo - CLOSE_MARGIN_CM <= length <= hi + CLOSE_MARGIN_CM:
        return "close"
    return "no"


def _kind(listing) -> str:
    """Which sizing rule applies. Bundles use whatever the title says."""
    if listing.category in ("ski", "ski_boot", "snowboard"):
        return listing.category
    if listing.category == "bundle":
        t = (listing.title or "").lower()
        if "board" in t:
            return "snowboard"
        if "ski" in t:
            return "ski"
    return ""


def _gender(listing) -> str:
    return (((listing.identification or {}).get("identify") or {}).get("gender") or "unknown")


def wishlist_hits(listing, p) -> List[str]:
    if not p.wishlist:
        return []
    hay = " ".join([
        listing.title or "", str(listing.catalog_item) if listing.catalog_item_id else "",
        (listing.description or "")[:3000],
    ]).lower()
    return [w for w in p.wishlist if w and w.lower() in hay]


def fit_for_profile(listing, p) -> Optional[dict]:
    """None = this profile doesn't want this kind of gear at all."""
    kind = _kind(listing)
    wants = set(p.wants or [])
    hits = wishlist_hits(listing, p)
    if wants and kind not in wants and listing.category not in wants and not hits:
        return None

    out = {"status": "unknown", "profile": p.name, "profile_id": p.id, "reasons": [], "range": "",
           "wishlist_hits": hits, "over_budget": False}
    reasons = out["reasons"]

    gender = _gender(listing)
    if gender == "kids":
        out["status"] = "no"
        reasons.append("Kids' gear")
        return out

    if kind in ("ski", "snowboard"):
        rng = ski_range(p) if kind == "ski" else board_range(p)
        if rng:
            out["range"] = f"{rng[0]}–{rng[1]}cm"
        if not rng:
            reasons.append("Add your height to check length")
        elif not listing.size_cm:
            reasons.append(f"Length unknown (you want {out['range']})")
        else:
            out["status"] = _length_status(listing.size_cm, rng)
            reasons.append({
                "fit": f"{listing.size_cm}cm is in your range ({out['range']})",
                "close": f"{listing.size_cm}cm is just outside your range ({out['range']})",
                "no": f"{listing.size_cm}cm is outside your range ({out['range']})",
            }[out["status"]])
    elif kind == "ski_boot":
        if not p.boot_mondo:
            reasons.append("Add your mondo size to check boots")
        elif not listing.boot_mondo:
            reasons.append(f"Boot size unknown (you're mondo {p.boot_mondo:g})")
        else:
            out["range"] = f"mondo {p.boot_mondo:g}"
            diff = abs(_shell(listing.boot_mondo) - _shell(p.boot_mondo))
            out["status"] = "fit" if diff == 0 else ("close" if diff == 1 else "no")
            reasons.append({
                "fit": f"Mondo {listing.boot_mondo:g} is your shell size",
                "close": f"Mondo {listing.boot_mondo:g} is one shell off your {p.boot_mondo:g}",
                "no": f"Mondo {listing.boot_mondo:g} won't fit your {p.boot_mondo:g}",
            }[out["status"]])
    else:
        reasons.append("Can't size this listing automatically")

    # Gender-specific models: a soft downgrade, not a hard no (plenty of crossover).
    if p.gear_gender == "mens" and gender == "womens" and out["status"] == "fit":
        out["status"] = "close"
        reasons.append("Women's-specific model")
    elif p.gear_gender == "womens" and gender == "mens" and out["status"] == "fit":
        out["status"] = "close"
        reasons.append("Men's-specific model")

    if p.max_budget is not None and listing.asking_price is not None and listing.asking_price > p.max_budget:
        out["over_budget"] = True
        reasons.append(f"Over your ${p.max_budget:,.0f} budget")
    if hits:
        reasons.append("Matches your wishlist: " + ", ".join(hits))
    return out


def best_fit(listing, profiles: Iterable) -> Optional[dict]:
    """Best result across a user's active profiles (or None if none apply)."""
    best = None
    for p in profiles:
        r = fit_for_profile(listing, p)
        if r is None:
            continue
        key = (RANK[r["status"]], bool(r["wishlist_hits"]), not r["over_budget"])
        if best is None or key > best[0]:
            best = (key, r)
    return best[1] if best else None


def is_alertable_fit(listing, p, min_confidence: int = 60) -> Optional[dict]:
    """A profile alert fires for a good-confidence deal that fits, is in budget, and meets the profit floor."""
    if not p.is_active or not p.alert_on_fit:
        return None
    if listing.est_profit is None or listing.confidence is None or listing.confidence < min_confidence:
        return None
    r = fit_for_profile(listing, p)
    if not r or r["over_budget"]:
        return None
    if r["status"] != "fit" and not (r["wishlist_hits"] and r["status"] in ("close", "unknown")):
        return None
    if listing.est_profit < p.alert_min_profit:
        return None
    return r
