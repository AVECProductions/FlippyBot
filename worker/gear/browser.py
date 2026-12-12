"""
Facebook Marketplace browser access (Playwright, sync API).

- FacebookBrowser: one long-lived Chromium per service thread (Playwright's sync
  API is bound to the thread that started it). Used by the scraper (search pages)
  and the enricher (detail pages).
- FacebookRateLimiter: process-wide cap on page loads, shared across services so
  adding the enricher doesn't double our footprint on Facebook.
"""
from __future__ import annotations

import random
import re
import threading
import time
from typing import List, Optional

from .card_parser import Card, parse_card, parse_price

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0",
]

ITEM_LINK_SELECTOR = 'a[href*="/marketplace/item/"]'
RECYCLE_CONTEXT_EVERY = 40

COLLECT_CARDS_JS = """
() => Array.from(document.querySelectorAll('a[href*="/marketplace/item/"]')).map(a => {
    const img = a.querySelector('img');
    return { href: a.getAttribute('href') || '', text: a.innerText || '', img: img ? img.src : '' };
})
"""

# Detail page: grab everything useful in one round trip. The raw main-pane text is
# kept too, so the identifier LLM still has the facts if FB reshuffles its DOM.
COLLECT_DETAIL_JS = r"""
() => {
  const out = {};
  const h1 = document.querySelector('h1');
  out.title = h1 ? h1.innerText.trim() : '';

  // Photos: ONLY this listing's images. FB labels them ("Product photo of …" alt,
  // "View photo N" buttons). Everything inside a link to another /marketplace/item/
  // is a related/suggested listing and must never be included.
  const notOtherListing = i => !i.closest('a[href*="/marketplace/item/"]');
  const fileId = src => (src.split('?')[0].split('/').pop() || src);
  const seen = new Set();
  const imgs = [];
  const add = i => {
    const id = fileId(i.src);
    if (!seen.has(id)) { seen.add(id); imgs.push(i.src); }
  };
  const labelled = [...document.querySelectorAll(
    'img[alt^="Product photo of"][src*="fbcdn.net"], [aria-label^="View photo"] img[src*="fbcdn.net"], [aria-label^="Thumbnail"] img[src*="fbcdn.net"]'
  )].filter(notOtherListing);
  // Main (big) image first, then the rest in carousel order.
  const heroImg = [...document.querySelectorAll('img[src*="fbcdn.net"]')].filter(notOtherListing)
    .find(i => (i.getBoundingClientRect().width || 0) > 300);
  if (heroImg) add(heroImg);
  labelled.forEach(add);
  if (imgs.length <= 1 && labelled.length === 0) {
    // Unlabelled layout: big images near the top that aren't other listings.
    document.querySelectorAll('img[src*="fbcdn.net"]').forEach(i => {
      const r = i.getBoundingClientRect();
      const big = (i.naturalWidth || i.width) > 250;
      if (big && notOtherListing(i) && r.top + window.scrollY < 900 && !i.src.includes('emoji')) add(i);
    });
  }
  out.photos = imgs.slice(0, 12);

  // Description: longest auto-dir span inside a visible block, skipping chrome text.
  const junk = /^(details|condition|location|description|message|send|save|share|see more|log in|sign up)/i;
  let best = '';
  document.querySelectorAll('div[aria-hidden="false"] span[dir="auto"], div.xz9dl7a span[dir="auto"]').forEach(s => {
    const t = (s.innerText || '').trim();
    if (t.length > best.length && t.length >= 20 && !junk.test(t) && !/log in|create new account/i.test(t)) best = t;
  });
  out.description = best;

  const main = document.querySelector('[role="main"]') || document.body;
  out.page_text = (main.innerText || '').slice(0, 6000);
  out.url = location.href;
  return out;
}
"""

UNAVAILABLE_PATTERNS = re.compile(
    r"(this listing (is|isn't|is no longer) (no longer )?available|listing (has been )?(removed|sold)|"
    r"this content isn't available|page isn't available)", re.IGNORECASE)
CONDITION_RE = re.compile(r"Condition\s*\n\s*([^\n]{2,40})", re.IGNORECASE)
LISTED_RE = re.compile(r"Listed\s+(?:about\s+)?(an?|\d+)\s+(minute|hour|day|week)s?\s+ago(?:\s+in\s+([^\n]{2,60}))?",
                       re.IGNORECASE)
# First amount at the start of a line; handles price drops rendered as "$1,100$1,200".
PRICE_LINE_RE = re.compile(r"^(?:US)?(\$[\d,]+)(?:\.\d{2})?(?:\$[\d,]+(?:\.\d{2})?)?$|^(Free)$", re.IGNORECASE)
SELLER_RE = re.compile(r"Seller details\s*\n\s*([^\n]{1,60})\s*\n\s*\((\d+)\)")
JOINED_RE = re.compile(r"Joined Facebook in (\d{4})")
BRAND_RE = re.compile(r"\nBrand\s*\n\s*([^\n]{1,40})")

# Label/value pairs FB renders between "Details" and the seller's description.
DETAIL_ATTR_LABELS = {"condition", "brand", "color", "colour", "material", "band color", "size", "model"}
# Where this listing's own content ends and FB's feeds (other listings, reviews) begin.
OWN_TEXT_END_RE = re.compile(r"\n(?:Seller review|Related searches|Today's picks)\b")
DESCRIPTION_END = ("Seller information", "Seller details", "Related searches", "Today's picks")


def own_page_text(text: str) -> str:
    """Page text up to the related-listings / reviews feeds, which are other people's items."""
    m = OWN_TEXT_END_RE.search(text or "")
    return text[:m.start()] if m else (text or "")


def extract_description(text: str) -> str:
    """The seller's description: after the Details attributes, before the location/seller block."""
    i = (text or "").find("\nDetails\n")
    if i < 0:
        return ""
    lines = text[i + len("\nDetails\n"):].split("\n")
    k = 0
    while k + 1 < len(lines) and lines[k].strip().lower() in DETAIL_ATTR_LABELS:
        k += 2
    body = []
    for ln in lines[k:]:
        s = ln.strip()
        if "Location is approximate" in s or s in DESCRIPTION_END:
            break
        body.append(ln.rstrip())
    return "\n".join(body).strip()


class LoginWall(Exception):
    pass


class ListingUnavailable(Exception):
    pass


class FacebookRateLimiter:
    """Process-wide minimum gap between Facebook page loads (randomized 1×–1.6×)."""

    _lock = threading.Lock()
    _next_allowed = 0.0
    _cooldown_until = 0.0

    @classmethod
    def acquire(cls, min_gap_s: float, stop_event: Optional[threading.Event] = None) -> bool:
        """Block until a page load is allowed. Returns False if stop_event fires first."""
        while True:
            with cls._lock:
                now = time.monotonic()
                ready_at = max(cls._next_allowed, cls._cooldown_until)
                if now >= ready_at:
                    cls._next_allowed = now + random.uniform(min_gap_s, min_gap_s * 1.6)
                    return True
                wait = ready_at - now
            if stop_event is not None:
                if stop_event.wait(min(wait, 5.0)):
                    return False
            else:
                time.sleep(min(wait, 5.0))

    @classmethod
    def cooldown(cls, seconds: float) -> None:
        """Pause ALL Facebook traffic (e.g. after a login wall)."""
        with cls._lock:
            cls._cooldown_until = max(cls._cooldown_until, time.monotonic() + seconds)

    @classmethod
    def cooldown_remaining(cls) -> float:
        return max(0.0, cls._cooldown_until - time.monotonic())


def parse_listed_ago(text: str) -> Optional[dict]:
    """'Listed 3 hours ago in Denver, CO' → {'minutes_ago': 180, 'city': 'Denver, CO'}"""
    m = LISTED_RE.search(text or "")
    if not m:
        return None
    qty = 1 if m.group(1).lower() in ("a", "an") else int(m.group(1))
    unit = {"minute": 1, "hour": 60, "day": 1440, "week": 10080}[m.group(2).lower()]
    return {"minutes_ago": qty * unit, "city": (m.group(3) or "").strip()}


def parse_detail(raw: dict) -> dict:
    """Normalize the JS payload from COLLECT_DETAIL_JS into enrichment fields."""
    text = raw.get("page_text", "") or ""
    if UNAVAILABLE_PATTERNS.search(text) and not raw.get("photos"):
        raise ListingUnavailable(raw.get("url", ""))

    cond = CONDITION_RE.search(text)
    price = None
    for line in text.split("\n")[:40]:
        m = PRICE_LINE_RE.match(line.strip())
        if m:
            price = parse_price(m.group(1) or m.group(2))
            break

    seller = {}
    sm = SELLER_RE.search(text)
    if sm:
        seller = {"name": sm.group(1).strip(), "review_count": int(sm.group(2))}
    jm = JOINED_RE.search(text)
    if jm:
        seller["joined_year"] = int(jm.group(1))
    if "Highly rated on Marketplace" in text:
        seller["highly_rated"] = True
    bm = BRAND_RE.search(text)

    own = own_page_text(text)
    description = extract_description(own)
    if not description:
        # Unusual layout: trust the DOM pick only if it really is on this listing's part of the page
        # (the longest-span heuristic often lands on a "Today's picks" title).
        dom = (raw.get("description") or "").strip()
        description = dom if dom and dom[:80] in own else ""

    return {
        "title": raw.get("title", ""),
        "description": description,
        "photos": raw.get("photos", []) or [],
        "condition": cond.group(1).strip() if cond else "",
        "listed": parse_listed_ago(text),
        "price": price,
        "seller": seller,
        "brand_field": bm.group(1).strip() if bm else "",
        "page_text": own,
    }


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

    def _open(self, url: str):
        if self._pages_in_context >= RECYCLE_CONTEXT_EVERY:
            self._new_context()
        self._pages_in_context += 1
        page = self._context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        return page

    @staticmethod
    def _is_login_wall(page) -> bool:
        return "login" in page.url or page.query_selector('form[action*="login"]') is not None

    def fetch_cards(self, url: str, scrolls: int = 2) -> List[Card]:
        page = self._open(url)
        try:
            try:
                page.wait_for_selector(ITEM_LINK_SELECTOR, timeout=15000)
            except Exception:
                # No item links after 15s: either a login wall or a genuinely empty search.
                if self._is_login_wall(page):
                    raise LoginWall(page.url)
                return []

            time.sleep(random.uniform(1.0, 2.5))
            try:  # dismiss the anonymous-user login dialog (cards stay in the DOM)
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

    def fetch_detail(self, url: str) -> dict:
        page = self._open(url)
        try:
            try:
                page.wait_for_selector("h1, [role='main']", timeout=15000)
            except Exception:
                pass
            time.sleep(random.uniform(1.5, 3.0))
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            # Expand "See more" on long descriptions if present.
            try:
                more = page.get_by_text("See more", exact=True).first
                if more and more.is_visible():
                    more.click(timeout=2000)
                    time.sleep(0.5)
            except Exception:
                pass
            raw = page.evaluate(COLLECT_DETAIL_JS)
            if not raw.get("title") and not raw.get("photos") and self._is_login_wall(page):
                raise LoginWall(page.url)
        finally:
            try:
                page.close()
            except Exception:
                pass
        return parse_detail(raw)
