"""
Scraper service — gets search-result cards into the DB as fast as is safe.

- One long-lived Chromium browser (recycled every N pages or on error).
- Schedules each SearchTarget (search × location) on its own jittered interval.
- Shares the process-wide FacebookRateLimiter with the enricher.
- Cards only; detail pages are the Enricher's job.
- Backs off per target on failures, and globally if Facebook shows a login wall.
"""
from __future__ import annotations

import random
import time
from datetime import timedelta
from typing import Optional

from django.utils import timezone

from apps.gear.models import PipelineEvent, PipelineSettings, SearchTarget

from .browser import FacebookBrowser, FacebookRateLimiter, LoginWall
from .card_parser import build_search_url
from .db import retry_on_locked
from .ingest import ingest_cards
from .relevance import is_snow_gear_title
from .service import ServiceLoop

LOGIN_WALL_COOLDOWN = (15 * 60, 30 * 60)
MAX_TARGET_BACKOFF = timedelta(minutes=60)


def within_window(settings: PipelineSettings) -> bool:
    if not settings.schedule_enabled:
        return True
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo(settings.schedule_timezone)).time()
    start, end = settings.schedule_start, settings.schedule_end
    if start <= end:
        return start <= now <= end
    return now >= start or now <= end  # overnight window


class ScraperService(ServiceLoop):
    name = "scraper"
    enabled_field = "scraper_enabled"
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

    def _next_due_target(self) -> Optional[SearchTarget]:
        return (
            SearchTarget.objects.select_related("search", "location")
            .filter(next_run_at__lte=timezone.now(), search__enabled=True, location__enabled=True)
            .order_by("next_run_at")
            .first()
        )

    def tick(self, settings: PipelineSettings) -> bool:
        cooldown = FacebookRateLimiter.cooldown_remaining()
        if cooldown:
            self.set_state("cooldown", f"Facebook cooldown, {cooldown / 60:.0f} min left")
            return False

        if not within_window(settings):
            self.set_state("outside_window", f"{settings.schedule_start}–{settings.schedule_end}")
            return False

        target = self._next_due_target()
        if not target:
            nxt = SearchTarget.objects.filter(search__enabled=True, location__enabled=True) \
                .order_by("next_run_at").values_list("next_run_at", flat=True).first()
            secs = int((nxt - timezone.now()).total_seconds()) if nxt else None
            self.set_state("idle", f"next target in {secs}s" if secs is not None else "no targets")
            return False

        self.set_state("rate_limited", f"waiting for page-load slot: {target}")
        self.heartbeat()
        if not FacebookRateLimiter.acquire(settings.min_request_gap_s, self.stop_event):
            return False
        self.scrape_target(target)
        return True

    def scrape_target(self, target: SearchTarget) -> dict:
        search, location = target.search, target.location
        url = build_search_url(location.fb_slug, search.query, min_price=search.min_price,
                               max_price=search.max_price, days_since_listed=search.days_since_listed)
        self.set_state("scraping", str(target))
        self.heartbeat(force=True)

        started = time.perf_counter()
        now = timezone.now()
        result, error = {}, ""
        try:
            cards = self.browser.fetch_cards(url)
            relevant = [c for c in cards if is_snow_gear_title(c.title)]
            result = ingest_cards(relevant, search, location)
            result["dropped_irrelevant"] = len(cards) - len(relevant)
            target.consecutive_failures = 0
            target.last_card_count = result["cards"]
            target.last_new_count = result["new"]
            jitter = random.uniform(-search.jitter_pct, search.jitter_pct) / 100
            target.next_run_at = now + timedelta(minutes=search.interval_minutes * (1 + jitter))
            self.processed_total += result["new"]
            self.log.info(f"{target}: {result['cards']} cards, {result['new']} new, "
                          f"{result['price_changes']} price changes, "
                          f"{result['dropped_irrelevant']} irrelevant dropped")
        except LoginWall as e:
            error = f"login wall: {e}"
            cooldown = random.uniform(*LOGIN_WALL_COOLDOWN)
            FacebookRateLimiter.cooldown(cooldown)
            self.browser.recycle()
            target.consecutive_failures += 1
            target.next_run_at = now + timedelta(seconds=cooldown)
            self.log.warning(f"{target}: {error} — all Facebook traffic cooling down {cooldown / 60:.0f} min")
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
            target.consecutive_failures += 1
            backoff = min(timedelta(minutes=search.interval_minutes * 2 ** target.consecutive_failures),
                          MAX_TARGET_BACKOFF)
            target.next_run_at = now + backoff
            self.log.warning(f"{target}: {error} — retry in {backoff}")
            try:
                self.browser.recycle()
            except Exception:
                pass

        target.last_run_at = now
        target.last_error = error[:2000]
        self._record(target, url, result, error, int((time.perf_counter() - started) * 1000))
        return result

    @retry_on_locked
    def _record(self, target: SearchTarget, url: str, result: dict, error: str, duration_ms: int) -> None:
        target.save(update_fields=["next_run_at", "last_run_at", "last_card_count", "last_new_count",
                                   "last_error", "consecutive_failures"])
        PipelineEvent.objects.create(
            service=self.name, event="scrape" if not error else "scrape_error",
            detail={"target": str(target), "url": url, **result},
            duration_ms=duration_ms, error=error[:2000],
        )
