"""
Tests for the v2 gear pipeline (models + worker/gear helpers).

    cd backend
    USE_LOCAL_DB=true python manage.py test apps.gear
"""
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.test import SimpleTestCase, TestCase
from django.utils import timezone

WORKER_DIR = Path(__file__).resolve().parents[3] / "worker"
if str(WORKER_DIR) not in sys.path:
    sys.path.insert(0, str(WORKER_DIR))

from gear.card_parser import build_search_url, parse_card, parse_price  # noqa: E402
from gear.ingest import ingest_cards  # noqa: E402
from gear import queue  # noqa: E402

from .models import (  # noqa: E402
    Category, GearListing, MarketLocation, PipelineEvent, PriceObservation, SearchDefinition, Stage,
)

HREF = "/marketplace/item/1234567890123456/?ref=search&referral_code=null"


class CardParserTests(SimpleTestCase):
    def test_parse_price(self):
        self.assertEqual(parse_price("$1,250"), Decimal("1250"))
        self.assertEqual(parse_price("$40"), Decimal("40"))
        self.assertEqual(parse_price("Free"), Decimal("0"))
        self.assertIsNone(parse_price("Just listed"))
        self.assertIsNone(parse_price("Denver, CO"))

    def test_basic_card(self):
        c = parse_card(HREF, "$250\nVolkl Mantra 177\nDenver, CO", "https://img/x.jpg")
        self.assertEqual(c.fb_item_id, "1234567890123456")
        self.assertEqual(c.url, "https://www.facebook.com/marketplace/item/1234567890123456/")
        self.assertEqual(c.price, Decimal("250"))
        self.assertIsNone(c.original_price)
        self.assertEqual(c.title, "Volkl Mantra 177")
        self.assertEqual(c.city, "Denver, CO")
        self.assertEqual(c.thumb_url, "https://img/x.jpg")

    def test_price_drop_card(self):
        c = parse_card(HREF, "$250\n$300\nVolkl Mantra 177\nDenver, CO")
        self.assertEqual(c.price, Decimal("250"))
        self.assertEqual(c.original_price, Decimal("300"))
        self.assertEqual(c.title, "Volkl Mantra 177")

    def test_label_prefix(self):
        c = parse_card(HREF, "Just listed\n$90\nSalomon boots 27.5\nBoulder, CO")
        self.assertEqual(c.price, Decimal("90"))
        self.assertEqual(c.title, "Salomon boots 27.5")

    def test_free_and_missing_city(self):
        c = parse_card(HREF, "Free\nOld skis")
        self.assertEqual(c.price, Decimal("0"))
        self.assertEqual(c.city, "")

    def test_rejects(self):
        self.assertIsNone(parse_card("/marketplace/category/skis", "$10\nX\nY"))
        self.assertIsNone(parse_card(HREF, "no price here\njust text"))
        self.assertIsNone(parse_card(HREF, "$10"))  # no title

    def test_search_url(self):
        url = build_search_url("denver", "ski boots", min_price=30, max_price=800)
        self.assertIn("facebook.com/marketplace/denver/search?", url)
        self.assertIn("query=ski+boots", url)
        self.assertIn("minPrice=30", url)
        self.assertIn("sortBy=creation_time_descend", url)


class IngestTests(TestCase):
    def setUp(self):
        self.loc = MarketLocation.objects.create(name="Denver", fb_slug="denver")
        self.search = SearchDefinition.objects.create(name="Skis", query="skis", category=Category.SKI)

    def _card(self, text, item="111"):
        return parse_card(f"/marketplace/item/{item}/", text)

    def test_new_then_seen_then_price_drop(self):
        r = ingest_cards([self._card("$300\nK2 Mindbender\nDenver, CO")], self.search, self.loc)
        self.assertEqual(r["new"], 1)
        l = GearListing.objects.get(fb_item_id="111")
        self.assertEqual(l.stage, Stage.RAW)
        self.assertEqual(l.search_category, Category.SKI)
        self.assertEqual(l.asking_price, Decimal("300"))

        r = ingest_cards([self._card("$300\nK2 Mindbender\nDenver, CO")], self.search, self.loc)
        self.assertEqual((r["new"], r["seen"], r["price_changes"]), (0, 1, 0))

        r = ingest_cards([self._card("$240\n$300\nK2 Mindbender\nDenver, CO")], self.search, self.loc)
        self.assertEqual(r["price_changes"], 1)
        l.refresh_from_db()
        self.assertEqual(l.asking_price, Decimal("240"))
        self.assertEqual(PriceObservation.objects.filter(listing=l).count(), 2)
        self.assertEqual(GearListing.objects.count(), 1)

    def test_dedupes_within_page(self):
        c = self._card("$100\nSkis\nDenver, CO", item="222")
        r = ingest_cards([c, c], self.search, self.loc)
        self.assertEqual(r["new"], 1)


class QueueTests(TestCase):
    def _listing(self, item, priority=0, stage=Stage.QUEUED):
        return GearListing.objects.create(
            fb_item_id=item, url=f"https://x/{item}", title=item, stage=stage, priority=priority,
        )

    def test_claim_orders_by_priority_and_marks(self):
        self._listing("a", priority=10)
        self._listing("b", priority=90)
        self._listing("c", priority=50, stage=Stage.RAW)
        rows = queue.claim(Stage.QUEUED, "enricher", limit=1)
        self.assertEqual([r.fb_item_id for r in rows], ["b"])
        self.assertEqual(GearListing.objects.get(fb_item_id="b").claimed_by, "enricher")
        # b is claimed, so the next claim gets a
        self.assertEqual([r.fb_item_id for r in queue.claim(Stage.QUEUED, "enricher")], ["a"])
        self.assertEqual(queue.claim(Stage.QUEUED, "enricher"), [])

    def test_stale_claim_is_reclaimable(self):
        l = self._listing("a")
        GearListing.objects.filter(pk=l.pk).update(
            claimed_by="dead", claimed_at=timezone.now() - timedelta(minutes=30))
        self.assertEqual(len(queue.claim(Stage.QUEUED, "enricher")), 1)

    def test_advance_and_fail(self):
        self._listing("a")
        l = queue.claim(Stage.QUEUED, "enricher")[0]
        l.description = "nice skis"
        queue.advance(l, Stage.ENRICHED, "enricher", fields=["description"])
        l.refresh_from_db()
        self.assertEqual((l.stage, l.claimed_by, l.description), (Stage.ENRICHED, "", "nice skis"))
        self.assertTrue(PipelineEvent.objects.filter(listing=l, event="advance").exists())

        for _ in range(queue.MAX_ERRORS):
            queue.fail(l, "identifier", "boom")
        l.refresh_from_db()
        self.assertEqual(l.stage, Stage.FAILED)
        self.assertEqual(l.error_count, queue.MAX_ERRORS)


class RelevanceTests(SimpleTestCase):
    """Titles taken from a live Denver 'skis' scrape on 2026-12-06."""

    KEEP = [
        "143cm Never Summer Onyx Snowboard + Salomon Bindings",
        "Vans Aura Pro Snowboard Boots size 10",
        "Salomon NFX Twin Tip Skis!! 130 CM. EUC.",
        "Dynastar Ski combo 178",
        "Solomon Skis",
        "Ride Anthem Boa M 9.5",
        "Burton Flight Attendant Snowboard 162cm",
        "Nordica Santa Ana 95 with Marker Frame Bindings",
        "Dalbello Rampage Ski Boots 25.5",
        "Lange RSJ Junior Ski Boots – Size 21.5",
        "K2 Potion 76 Skis 149cm with Marker Bindings",
    ]
    DROP = [
        "Peloton bike shoes - size 40",
        "Casper Queen Mattress - Cooling Select",
        "Kiddieland Sesame Street My First Activity Ride-On (Elmo)",
        "Car Keys Key Replacement Auto LockSmith",
        "Dining Table and Chair Set",
        "TaylorMade RBZ 4 Hybrid 22°",
        "Toyota Land Cruiser Roof Rails 2024+",
    ]

    def test_keep(self):
        from gear.relevance import is_snow_gear_title
        for t in self.KEEP:
            self.assertTrue(is_snow_gear_title(t), t)

    def test_drop(self):
        from gear.relevance import is_snow_gear_title
        for t in self.DROP:
            self.assertFalse(is_snow_gear_title(t), t)
