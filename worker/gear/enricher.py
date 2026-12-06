"""
Enricher — fetches the full detail page for the highest-priority queued listings.

queued → enriched | skipped (listing gone)
Shares the Facebook rate limiter with the scraper and yields to it when search
targets are due (fresh listings beat deeper detail).
"""
from __future__ import annotations

import random
from datetime import timedelta
from typing import Optional

from django.db import transaction
from django.utils import timezone

from apps.gear.models import GearListing, PipelineEvent, PipelineSettings, PriceObservation, SearchTarget, Stage

from . import queue
from .browser import FacebookBrowser, FacebookRateLimiter, ListingUnavailable, LoginWall
from .db import retry_on_locked
from .geo import driving_miles, is_shipping_only
from .scraper import within_window
from .service import ServiceLoop


def apply_detail(listing: GearListing, detail: dict, settings: PipelineSettings) -> list:
    """Copy parsed detail fields onto the listing. Returns the list of changed fields."""
    now = timezone.now()
    fields = ["description", "photos", "seller", "raw_attributes", "last_checked_at", "distance_mi"]
    listing.description = detail.get("description", "")[:10000]
    listing.photos = detail.get("photos", [])
    listing.seller = detail.get("seller", {})
    listing.raw_attributes = {
        "condition": detail.get("condition", ""),
        "brand_field": detail.get("brand_field", ""),
        "listed": detail.get("listed"),
        "page_text": detail.get("page_text", "")[:6000],
    }
    listing.last_checked_at = now

    listed = detail.get("listed") or {}
    if listed.get("minutes_ago") is not None and not listing.posted_at:
        listing.posted_at = now - timedelta(minutes=listed["minutes_ago"])
        fields.append("posted_at")
    if listed.get("city") and not listing.city_text:
        listing.city_text = listed["city"][:120]
        fields.append("city_text")

    price = detail.get("price")
    if price is not None and price != listing.asking_price:
        PriceObservation.objects.create(listing=listing, price=price, observed_at=now)
        listing.asking_price = price
        fields.append("asking_price")

    listing.distance_mi = None if is_shipping_only(listing.city_text) else \
        driving_miles(listing.city_text, (settings.home_lat, settings.home_lon))
    return fields


class EnricherService(ServiceLoop):
    name = "enricher"
    enabled_field = "enricher_enabled"
    idle_sleep_s = 5.0

    def __init__(self, stop_event, headless: bool = True):
        super().__init__(stop_event)
        self.headless = headless
        self.browser: Optional[FacebookBrowser] = None

    def setup(self):
        self.browser = FacebookBrowser(headless=self.headless)
        self.browser.start()

    def teardown(self):
        if self.browser:
            self.browser.stop()

    def tick(self, settings: PipelineSettings) -> bool:
        if FacebookRateLimiter.cooldown_remaining():
            self.set_state("cooldown", "Facebook cooldown")
            return False
        if not within_window(settings):
            self.set_state("outside_window")
            return False
        # Fresh listings beat deeper detail: let the scraper go first when it has work due.
        if SearchTarget.objects.filter(next_run_at__lte=timezone.now(), search__enabled=True,
                                       location__enabled=True).exists():
            self.set_state("yielding", "scraper has targets due")
            return False

        if not GearListing.objects.filter(stage=Stage.QUEUED).exists():
            self.set_state("idle", "queue empty")
            return False
        self.set_state("rate_limited", "waiting for page-load slot")
        self.heartbeat()
        if not FacebookRateLimiter.acquire(settings.min_request_gap_s, self.stop_event):
            return False

        claimed = queue.claim(Stage.QUEUED, self.name, limit=1)
        if not claimed:
            return False
        listing = claimed[0]
        self.set_state("fetching", f"p{listing.priority} {listing.title[:60]}")
        self.heartbeat(force=True)
        self.enrich(listing, settings)
        return True

    def enrich(self, listing: GearListing, settings: PipelineSettings) -> None:
        try:
            detail = self.browser.fetch_detail(listing.url)
        except ListingUnavailable:
            self._mark_gone(listing)
            return
        except LoginWall as e:
            cooldown = random.uniform(15 * 60, 30 * 60)
            FacebookRateLimiter.cooldown(cooldown)
            self.browser.recycle()
            queue.fail(listing, self.name, f"login wall: {e}", max_errors=10)
            self.log.warning(f"login wall on detail page — Facebook cooldown {cooldown / 60:.0f} min")
            return
        except Exception as e:
            self.browser.recycle()
            queue.fail(listing, self.name, f"{type(e).__name__}: {e}")
            self.log.warning(f"detail fetch failed for {listing.fb_item_id}: {e}")
            return

        self._save(listing, detail, settings)
        self.processed_total += 1
        self.log.info(f"enriched p{listing.priority} {listing}: {len(listing.photos)} photos, "
                      f"cond={listing.raw_attributes.get('condition')!r}, {listing.distance_mi} mi")

    @retry_on_locked
    def _save(self, listing, detail, settings):
        with transaction.atomic():
            fields = apply_detail(listing, detail, settings)
            queue.advance(listing, Stage.ENRICHED, self.name, fields=fields,
                          detail={"photos": len(listing.photos), "has_description": bool(listing.description)})

    @retry_on_locked
    def _mark_gone(self, listing):
        listing.is_live = False
        listing.removed_at = timezone.now()
        with transaction.atomic():
            queue.advance(listing, Stage.SKIPPED, self.name, fields=["is_live", "removed_at"],
                          detail={"reason": "listing unavailable"})
            PipelineEvent.objects.create(listing=listing, service=self.name, event="removed")
        self.log.info(f"gone: {listing}")
