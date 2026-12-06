"""
Parse Facebook Marketplace search-result cards.

Pure functions, no Django / Playwright imports, so they're unit-testable.

A card's innerText is newline-separated, typically one of:
    "$250\\nVolkl Mantra 177\\nDenver, CO"
    "$250\\n$300\\nVolkl Mantra 177\\nDenver, CO"      (price drop: current, original)
    "Just listed\\n$250\\nVolkl Mantra 177\\nDenver, CO" (label prepended)
    "Free\\nOld skis\\nBoulder, CO"
"""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from decimal import Decimal
from typing import Optional

ITEM_ID_RE = re.compile(r"/marketplace/item/(\d+)")
PRICE_RE = re.compile(r"^(?:US)?\$\s?([0-9]{1,3}(?:,[0-9]{3})*|[0-9]+)(?:\.[0-9]{2})?$")
FREE_TOKENS = {"free"}


@dataclass
class Card:
    fb_item_id: str
    url: str
    title: str
    price: Optional[Decimal]
    original_price: Optional[Decimal]
    city: str
    thumb_url: str

    def to_dict(self) -> dict:
        d = asdict(self)
        d["price"] = str(self.price) if self.price is not None else None
        d["original_price"] = str(self.original_price) if self.original_price is not None else None
        return d


def parse_price(token: str) -> Optional[Decimal]:
    """'$1,250' → Decimal('1250'); 'Free' → Decimal('0'); anything else → None."""
    t = token.strip()
    if t.lower() in FREE_TOKENS:
        return Decimal("0")
    m = PRICE_RE.match(t)
    if not m:
        return None
    return Decimal(m.group(1).replace(",", ""))


def extract_item_id(href: str) -> Optional[str]:
    m = ITEM_ID_RE.search(href or "")
    return m.group(1) if m else None


def canonical_url(item_id: str) -> str:
    return f"https://www.facebook.com/marketplace/item/{item_id}/"


def parse_card(href: str, inner_text: str, img_src: str = "") -> Optional[Card]:
    item_id = extract_item_id(href)
    if not item_id:
        return None

    parts = [p.strip() for p in (inner_text or "").split("\n") if p.strip()]
    if not parts:
        return None

    # First price-like token (skips labels such as "Just listed").
    price_idx = next((i for i, p in enumerate(parts) if parse_price(p) is not None), None)
    if price_idx is None:
        return None

    price = parse_price(parts[price_idx])
    rest_idx = price_idx + 1

    # A second consecutive price is the struck-through original (price dropped).
    original = None
    if rest_idx < len(parts) and parse_price(parts[rest_idx]) is not None:
        original = parse_price(parts[rest_idx])
        rest_idx += 1

    if rest_idx >= len(parts):
        return None

    title = parts[rest_idx]
    city = parts[rest_idx + 1] if rest_idx + 1 < len(parts) else ""

    return Card(
        fb_item_id=item_id,
        url=canonical_url(item_id),
        title=title,
        price=price,
        original_price=original,
        city=city,
        thumb_url=img_src or "",
    )


def build_search_url(slug: str, query: str, *, min_price=None, max_price=None,
                     days_since_listed: int = 1) -> str:
    from urllib.parse import urlencode
    params = {"sortBy": "creation_time_descend", "exact": "true"}
    if days_since_listed:
        params["daysSinceListed"] = str(days_since_listed)
    if min_price is not None:
        params["minPrice"] = str(min_price)
    if max_price is not None:
        params["maxPrice"] = str(max_price)
    params["query"] = query
    return f"https://www.facebook.com/marketplace/{slug}/search?{urlencode(params)}"
