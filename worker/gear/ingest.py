"""Write scraped cards into GearListing (dedupe on FB item ID, track price changes)."""
from __future__ import annotations

from typing import Iterable

from django.db import transaction
from django.utils import timezone

from apps.gear.models import GearListing, MarketLocation, PriceObservation, SearchDefinition, Stage

from .card_parser import Card
from .db import retry_on_locked


@retry_on_locked
def ingest_cards(cards: Iterable[Card], search: SearchDefinition | None,
                 location: MarketLocation | None) -> dict:
    cards = list({c.fb_item_id: c for c in cards}.values())  # dedupe within page
    if not cards:
        return {"cards": 0, "new": 0, "seen": 0, "price_changes": 0}

    now = timezone.now()
    existing = {
        l.fb_item_id: l
        for l in GearListing.objects.filter(fb_item_id__in=[c.fb_item_id for c in cards])
    }
    new = seen = price_changes = 0

    with transaction.atomic():
        for c in cards:
            listing = existing.get(c.fb_item_id)
            if listing is None:
                listing = GearListing.objects.create(
                    fb_item_id=c.fb_item_id,
                    url=c.url,
                    title=c.title[:1000],
                    asking_price=c.price,
                    original_price=c.original_price,
                    city_text=c.city[:120],
                    thumb_url=c.thumb_url,
                    market_location=location,
                    search=search,
                    search_category=search.category if search else "",
                    stage=Stage.RAW,
                    first_seen_at=now,
                    last_seen_at=now,
                )
                PriceObservation.objects.create(listing=listing, price=c.price, observed_at=now)
                new += 1
                continue

            seen += 1
            update = ["last_seen_at", "is_live"]
            listing.last_seen_at = now
            listing.is_live = True
            if c.price is not None and listing.asking_price != c.price:
                PriceObservation.objects.create(listing=listing, price=c.price, observed_at=now)
                listing.asking_price = c.price
                update.append("asking_price")
                price_changes += 1
                # Already valued? Re-value at the new price (identification is still good).
                if listing.stage == Stage.JUDGED and not listing.claimed_by:
                    listing.stage = Stage.IDENTIFIED
                    listing.stage_changed_at = now
                    update += ["stage", "stage_changed_at"]
            if c.thumb_url and not listing.thumb_url:
                listing.thumb_url = c.thumb_url
                update.append("thumb_url")
            listing.save(update_fields=update)

    return {"cards": len(cards), "new": new, "seen": seen, "price_changes": price_changes}
