"""
Scraper service — gets search-result cards into the DB as fast as is safe.

- One long-lived Chromium browser per process (recycled every N pages or on error).
- Schedules each SearchTarget (search × location) on its own jittered interval.
- Global rate cap between page loads (PipelineSettings.min_request_gap_s).
- Cards only; detail pages are the Enricher's job.
- Backs off per target on failures, and globally if Facebook shows a login wall.
"""
from __future__ import annotations

import random
import time
from datetime import timedelta
from typing import List, Optional

from django.utils import timezone

from apps.gear.models import PipelineEvent, PipelineSettings, SearchTarget

from .card_parser import Card, build_search_url, parse_card
from .db import retry_on_locked
from .ingest import ingest_cards
from .relevance import is_snow_gear_title
from .service import ServiceLoop

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0",
]

# Collect every item link + its text + first image in one round trip.
COLLECT_CARDS_JS = """
() => Array.from(document.querySelectorAll('a[href*="/marketplace/item/"]')).map(a => {
    const img = a.querySelector('img');
    return { href: a.getAttribute('href') || '', text: a.innerText || '', img: img ? img.src : '' };
})
"""

ITEM_LINK_SELECTOR = 'a[href*="/marketplace/item/"]'
RECYCLE_CONTEXT_EVERY = 40
LOGIN_WALL_COOLDOWN = (15 * 60, 30 * 60)
MAX_TARGET_BACKOFF = timedelta(minutes=60)


class LoginWall(Exception):
    pass


def _within_window(settings: PipelineSettings) -> bool:
    if not settings.schedule_enabled:
        return True
    from zoneinfo import ZoneInfo
    from datetime import datetime
    now = datetime.now(ZoneInfo(settings.schedule_timezone)).time()
    start, end = settings.schedule_start, settings.schedule_end
    if start <= end:
        return start <= now <= end
    return now >= start or now <= end  # overnight window


class FacebookBrowser:
    """Thin wrapper over a persistent Playwright browser. Must be used from one thread."""

    def __init__(self, headless: bool = True):
        self.headless = headless
        self._pw = None
        self._browser = None
        self._context = None
        self._pages_in_context = 0

    def start(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            headless=self.headless,
            args=["--disable-blink-features=AutomationControlled", "--window-size=1920,1080"],
        )
        self._new_context()

    def _new_context(self):
        if self._context:
            try:
                self._context.close()
            except Exception:
                pass
        self._context = self._browser.new_context(
            viewport={"width": random.choice([1920, 1680, 1536]), "height": random.choice([1080, 1050, 864])},
            user_agent=random.choice(USER_AGENTS),
            locale="en-US",
            timezone_id="America/Denver",
        )
        self._context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        self._pages_in_context = 0

    def recycle(self):
        self._new_context()

    def stop(self):
        for closer in (lambda: self._context and self._context.close(),
                       lambda: self._browser and self._browser.close(),
                       lambda: self._pw and self._pw.stop()):
            try:
                closer()
            except Exception:
                pass

    def fetch_cards(self, url: str, scrolls: int = 2) -> List[Card]:
        if self._pages_in_context >= RECYCLE_CONTEXT_EVERY:
            self._new_context()
        self._pages_in_context += 1

        page = self._context.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                page.wait_for_selector(ITEM_LINK_SELECTOR, timeout=15000)
            except Exception:
                # No item links after 15s: either a login wall or a genuinely empty search.
                on_login_url = "login" in page.url
                has_login_form = page.query_selector('form[action*="login"]') is not None
                if on_login_url or has_login_form:
                    raise LoginWall(page.url)
                return []

            time.sleep(random.uniform(1.0, 2.5))
            # Dismiss the anonymous-user login dialog if present (cards are still in the DOM).
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            for _ in range(scrolls):
                page.mouse.wheel(0, random.randint(1800, 3200))
                time.sleep(random.uniform(1.2, 2.5))

            raw = page.evaluate(COLLECT_CARDS_JS)
        finally:
            try:
                page.close()
            except Exception:
                pass

        cards = []
        for r in raw:
            card = parse_card(r.get("href", ""), r.get("text", ""), r.get("img", ""))
            if card:
                cards.append(card)
        return cards


class ScraperService(ServiceLoop):
    name = "scraper"
    enabled_field = "scraper_enabled"
    idle_sleep_s = 5.0

    def __init__(self, stop_event, headless: bool = True):
        super().__init__(stop_event)
        self.headless = headless
        self.browser: Optional[FacebookBrowser] = None
        self._last_request = 0.0
        self._cooldown_until = 0.0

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

    def _wait_for_rate_cap(self, settings: PipelineSettings) -> bool:
        gap = random.uniform(settings.min_request_gap_s, settings.min_request_gap_s * 1.6)
        wait = self._last_request + gap - time.monotonic()
        if wait > 0:
            self.set_state("rate_limited", f"next page load in {wait:.0f}s")
            self.heartbeat()
            return self.sleep(wait)
        return True

    def tick(self, settings: PipelineSettings) -> bool:
        if time.monotonic() < self._cooldown_until:
            mins = (self._cooldown_until - time.monotonic()) / 60
            self.set_state("cooldown", f"login wall cooldown, {mins:.0f} min left")
            return False

        if not _within_window(settings):
            self.set_state("outside_window", f"{settings.schedule_start}–{settings.schedule_end}")
            return False

        target = self._next_due_target()
        if not target:
            nxt = SearchTarget.objects.filter(search__enabled=True, location__enabled=True) \
                .order_by("next_run_at").values_list("next_run_at", flat=True).first()
            secs = int((nxt - timezone.now()).total_seconds()) if nxt else None
            self.set_state("idle", f"next target in {secs}s" if secs is not None else "no targets")
            return False

        if not self._wait_for_rate_cap(settings):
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
        self._last_request = time.monotonic()
        now = timezone.now()
        result, error = {}, ""
        try:
            cards = self.browser.fetch_cards(url)
            relevant = [c for c in cards if is_snow_gear_title(c.title)]
            result = ingest_cards(relevant, search, location)
            result["dropped_irrelevant"] = len(cards) - len(relevant)
            target.consecutive_failures = 0
            target.last_error = ""
            target.last_card_count = result["cards"]
            target.last_new_count = result["new"]
            jitter = random.uniform(-search.jitter_pct, search.jitter_pct) / 100
            target.next_run_at = now + timedelta(minutes=search.interval_minutes * (1 + jitter))
            self.processed_total += result["new"]
            self.log.info(f"{target}: {result['cards']} cards, {result['new']} new, "
                          f"{result['price_changes']} price changes, {result['dropped_irrelevant']} irrelevant dropped")
        except LoginWall as e:
            error = f"login wall: {e}"
            cooldown = random.uniform(*LOGIN_WALL_COOLDOWN)
            self._cooldown_until = time.monotonic() + cooldown
            self.browser.recycle()
            target.consecutive_failures += 1
            target.next_run_at = now + timedelta(seconds=cooldown)
            self.log.warning(f"{target}: {error} — cooling down {cooldown / 60:.0f} min")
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
