"""
Tracked items: which catalog products (and therefore listings) belong to each
TrackedItem, plus price stats split by "item only" vs "with bindings / bundle".
"""
from __future__ import annotations

import re
import statistics
from collections import defaultdict
from typing import Dict, Iterable, List, Optional

from .models import CatalogItem, GearListing, Stage, TrackedItem

LISTING_STAGES = [Stage.IDENTIFIED, Stage.JUDGED]
ALWAYS_EXCLUDE = ["jr", "junior", "kids", "youth", "team"]  # kids' versions are different products


def _spaced(s: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip() + " "


def _squashed(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def brand_matches(a: str, b: str) -> bool:
    """'Black Crows' == 'black crow', 'Lib Tech' == 'LibTech'."""
    x, y = _squashed(a).rstrip("s"), _squashed(b).rstrip("s")
    return bool(x and y) and (x == y or x.startswith(y) or y.startswith(x))


def keyword_matches(keyword: str, text: str) -> bool:
    """Whole-word match ('enforcer 100' in 'Enforcer 100 Free'), also tolerant of
    spacing ('speed machine' ~ 'Speedmachine') but not of trailing digits
    ('rustler 10' must not match 'Rustler 105')."""
    kw = _spaced(keyword)
    if kw.strip() and kw in _spaced(text):
        return True
    k, t = _squashed(keyword), _squashed(text)
    if not k:
        return False
    for m in re.finditer(re.escape(k), t):
        nxt = t[m.end():m.end() + 1]
        if not (k[-1].isdigit() and nxt.isdigit()):
            return True
    return False


def catalog_matches(item: TrackedItem, catalog: CatalogItem) -> bool:
    if catalog.category != item.category or not brand_matches(catalog.brand, item.brand):
        return False
    text = " ".join([catalog.model] + list(catalog.aliases or []))
    if any(keyword_matches(k, text) for k in list(item.exclude_keywords or []) + ALWAYS_EXCLUDE):
        return False
    return any(keyword_matches(k, text) for k in (item.keywords or [item.name]))


def catalog_ids_by_item(items: Iterable[TrackedItem],
                        catalog: Optional[List[CatalogItem]] = None) -> Dict[int, List[int]]:
    items = list(items)
    catalog = catalog if catalog is not None else list(CatalogItem.objects.all())
    out: Dict[int, List[int]] = {i.id: [] for i in items}
    for c in catalog:
        for i in items:
            if catalog_matches(i, c):
                out[i.id].append(c.id)
    return out


def is_bundle(listing: GearListing) -> bool:
    """Priced as more than the bare item: a bundle, or skis/boards sold with bindings."""
    inc = listing.includes or {}
    return listing.category == "bundle" or bool(inc.get("bindings") or inc.get("boots") or inc.get("poles"))


def price_stats(prices: List[float]) -> Optional[dict]:
    prices = sorted(p for p in prices if p is not None and p > 0)
    if not prices:
        return None
    return {"n": len(prices), "median": statistics.median(prices), "min": prices[0], "max": prices[-1]}


def summarize(listings: List[GearListing]) -> dict:
    bare = [float(l.asking_price) for l in listings if l.asking_price is not None and not is_bundle(l)]
    bundled = [float(l.asking_price) for l in listings if l.asking_price is not None and is_bundle(l)]
    return {
        "listings": len(listings),
        "live": sum(1 for l in listings if l.is_live),
        "item_only": price_stats(bare),
        "with_extras": price_stats(bundled),
        "last_seen": max((l.first_seen_at for l in listings), default=None),
    }


def listings_for(catalog_ids: List[int]):
    return (GearListing.objects.filter(catalog_item_id__in=catalog_ids, stage__in=LISTING_STAGES)
            .select_related("catalog_item").order_by("-first_seen_at"))


def tracked_overview(items: List[TrackedItem]) -> List[dict]:
    ids = catalog_ids_by_item(items)
    all_ids = {c for v in ids.values() for c in v}
    by_catalog = defaultdict(list)
    for l in listings_for(list(all_ids)):
        by_catalog[l.catalog_item_id].append(l)
    rows = []
    for i in items:
        ls = sorted((l for c in ids[i.id] for l in by_catalog[c]), key=lambda l: l.first_seen_at, reverse=True)
        photo = next(((l.photos or [None])[0] or l.thumb_url for l in ls if (l.photos or l.thumb_url)), None)
        rows.append({"item": i, "catalog_ids": ids[i.id], "photo": photo, **summarize(ls)})
    return rows


def untracked_suggestions(items: List[TrackedItem], limit: int = 20) -> List[dict]:
    """Catalog products we've seen 2+ times that no tracked item covers yet."""
    from django.db.models import Count
    covered = {c for v in catalog_ids_by_item(items).values() for c in v}
    qs = (CatalogItem.objects.annotate(n=Count("listings")).filter(n__gte=2)
          .exclude(id__in=covered).order_by("-n", "brand", "model")[:limit])
    return [{"catalog_id": c.id, "category": c.category, "brand": c.brand, "model": c.model,
             "label": str(c), "listings": c.n} for c in qs]
