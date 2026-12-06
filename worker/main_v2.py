"""
FLIPPY v2 Worker — snow gear pipeline.

Runs each pipeline service as its own thread. Services are toggled live via
PipelineSettings in Django admin; the queue lives in Postgres (GearListing.stage).

Usage:
    python main_v2.py                          # run all implemented services
    python main_v2.py --services scraper       # run a subset
    python main_v2.py --headed                 # show the browser (debugging)
    python main_v2.py --test-scrape skis --slug denver
                                               # fetch one search page, print parsed
                                               # cards, write nothing to the DB
"""
import argparse
import logging
import os
import signal
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

# ─── Bootstrap ────────────────────────────────────────────────────────────────
# Listing titles contain emoji; don't let a cp1252 Windows console crash us.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

WORKER_DIR = Path(__file__).resolve().parent
BACKEND_DIR = WORKER_DIR.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(WORKER_DIR))

from dotenv import load_dotenv  # noqa: E402

_env_file = WORKER_DIR / ".env"
if _env_file.exists():
    load_dotenv(_env_file)

# Both keys set makes google-genai warn on every call; prefer GEMINI_API_KEY.
if os.environ.get("GEMINI_API_KEY") and os.environ.get("GOOGLE_API_KEY"):
    os.environ.pop("GOOGLE_API_KEY")

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mysite.settings")

# Playwright's sync API keeps an asyncio loop attached to the scraper thread, which
# trips Django's async-safety check on every ORM call. Each service thread here is
# purely synchronous with its own DB connection, so the check is a false positive.
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")

# ─── Logging (rotating: 10 MB × 5) ────────────────────────────────────────────
LOG_DIR = WORKER_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
    handlers=[
        logging.StreamHandler(),
        RotatingFileHandler(LOG_DIR / "worker_v2.log", maxBytes=10_000_000, backupCount=5, encoding="utf-8"),
    ],
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("flippy.main")

import django  # noqa: E402

django.setup()

from apps.scanners.models import WorkerStatus  # noqa: E402
from gear.enricher import EnricherService  # noqa: E402
from gear.identifier import IdentifierService  # noqa: E402
from gear.prioritizer import PrioritizerService  # noqa: E402
from gear.scraper import ScraperService  # noqa: E402
from gear.valuator import ValuatorService  # noqa: E402

SERVICES = {
    "scraper": ScraperService,
    "prioritizer": PrioritizerService,
    "enricher": EnricherService,
    "identifier": IdentifierService,
    "valuator": ValuatorService,
}
BROWSER_SERVICES = {"scraper", "enricher"}


def test_scrape(query: str, slug: str, headed: bool) -> int:
    from gear.card_parser import build_search_url
    from gear.browser import FacebookBrowser

    url = build_search_url(slug, query)
    print(f"Fetching {url}")
    browser = FacebookBrowser(headless=not headed)
    browser.start()
    try:
        cards = browser.fetch_cards(url)
    finally:
        browser.stop()
    from gear.relevance import is_snow_gear_title
    for c in cards:
        mark = "+" if is_snow_gear_title(c.title) else "-"
        price = f"${c.price:.0f}" if c.price is not None else "?"
        drop = f" (was ${c.original_price:.0f})" if c.original_price is not None else ""
        print(f"{mark} {c.fb_item_id:>17}  {price:>7}{drop}  {c.title[:60]:<60}  {c.city}")
    print(f"{len(cards)} cards parsed, {sum(is_snow_gear_title(c.title) for c in cards)} relevant (+)")
    return 0 if cards else 1


def test_alert() -> int:
    """Send the current best deal (or a sample) to ntfy as a [TEST] alert. Doesn't mark anything alerted."""
    from apps.gear.models import GearListing, Stage
    from gear.alerts import NtfySender, build_message

    sender = NtfySender()
    if not sender.configured:
        print("NTFY_TOPIC is not set in worker/.env")
        return 1
    best = (GearListing.objects.filter(stage=Stage.JUDGED, is_live=True, est_profit__isnull=False)
            .order_by("-deal_score").first())
    if best:
        msg = build_message(best)
        msg["title"] = "[TEST] " + msg["title"]
    else:
        msg = {"title": "[TEST] FLIPPY alerts are working", "message": "No judged deals yet.", "tags": ["ski"]}
    sender.send(msg)
    print(f"Sent to {sender.server}/{sender.topic[:10]}…: {msg['title']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="FLIPPY v2 worker")
    parser.add_argument("--services", default=",".join(SERVICES), help="comma-separated service names")
    parser.add_argument("--headed", action="store_true", help="show the browser window")
    parser.add_argument("--test-scrape", metavar="QUERY", help="fetch one search page and print cards")
    parser.add_argument("--slug", default="denver", help="marketplace slug for --test-scrape")
    parser.add_argument("--test-alert", action="store_true", help="send a [TEST] deal alert to ntfy")
    args = parser.parse_args()

    if args.test_alert:
        return test_alert()

    if args.test_scrape:
        return test_scrape(args.test_scrape, args.slug, args.headed)

    names = [n.strip() for n in args.services.split(",") if n.strip()]
    unknown = [n for n in names if n not in SERVICES]
    if unknown:
        parser.error(f"unknown services: {unknown}; available: {list(SERVICES)}")

    stop = threading.Event()

    def _on_signal(sig, _frame):
        log.info(f"signal {sig} — stopping services…")
        stop.set()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    threads = []
    for n in names:
        cls = SERVICES[n]
        t = cls(stop, headless=not args.headed) if n in BROWSER_SERVICES else cls(stop)
        t.start()
        threads.append(t)
    log.info(f"v2 worker running: {', '.join(names)}")

    # Main thread keeps the legacy WorkerStatus heartbeat alive so the existing UI shows online.
    from django.db import close_old_connections
    while not stop.is_set():
        try:
            close_old_connections()
            states = ", ".join(f"{t.name}:{t.state}" for t in threads)
            WorkerStatus.ping(task=f"v2 {states}"[:200])
        except Exception as e:
            log.warning(f"legacy heartbeat failed: {e}")
        stop.wait(10)

    for t in threads:
        t.join(timeout=60)
    try:
        WorkerStatus.go_offline()
    except Exception:
        pass
    log.info("v2 worker stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
