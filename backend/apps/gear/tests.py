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


# ─── Phase B: AI pipeline (stub LLM, no API calls) ────────────────────────────

from gear.browser import ListingUnavailable, parse_detail, parse_listed_ago  # noqa: E402
from gear.geo import driving_miles  # noqa: E402
from gear.llm import LLMResult  # noqa: E402
from gear import prompts as P  # noqa: E402
from gear.scoring import DealInputs, comps_stats, compute_deal, tier0_reject_reason  # noqa: E402

from .models import CatalogItem, PipelineSettings  # noqa: E402


class StubLLM:
    """Returns canned structured outputs keyed by schema; records calls."""

    def __init__(self, triage=None, ident=None, value=None):
        self.triage, self.ident, self.value = triage, ident, value
        self.calls = []

    def generate(self, *, model, schema, prompt, system="", images=(), **kw):
        self.calls.append(schema.__name__)
        parsed = {P.TriageBatch: self.triage, P.Identification: self.ident, P.Valuation: self.value}[schema]
        return LLMResult(parsed=parsed, model=model, tokens_in=1000, tokens_out=200, images_sent=len(images))


def make_ident(**over):
    base = dict(category="ski", is_kids=False, is_multi_item=False, brand="volkl", model="Mantra M6",
                model_year_min=2021, model_year_max=2023, size_cm=177, boot_mondo=None, size_text="177cm",
                gender="mens", includes=P.Includes(bindings=True, bindings_model="Marker Griffon", boots=False,
                                                   poles=False, other=""),
                condition_grade="B", condition_notes="light base scratches", red_flags=[],
                catalog_match_id=None, retail_price_new_usd=850, id_confidence=90)
    base.update(over)
    return P.Identification(**base)


def fake_images(urls):
    return [b"img"] * len(urls)


class DetailParseTests(SimpleTestCase):
    def test_price_drop_seller_brand(self):
        text = ("Atomic Bent 110\n$1,100$1,200\nSporting Goods\nListed a week ago in Denver, CO\nDetails\n"
                "Condition\nUsed - like new\nBrand\nAtomic\nLightly used\nSeller information\nSeller details\n"
                "Anthony\n(74)\nHighly rated on Marketplace\nJoined Facebook in 2008")
        d = parse_detail({"page_text": text, "photos": ["x"], "title": "Atomic Bent 110"})
        self.assertEqual(d["price"], Decimal("1100"))
        self.assertEqual(d["condition"], "Used - like new")
        self.assertEqual(d["listed"], {"minutes_ago": 10080, "city": "Denver, CO"})
        self.assertEqual(d["seller"], {"name": "Anthony", "review_count": 74, "joined_year": 2008,
                                       "highly_rated": True})
        self.assertEqual(d["brand_field"], "Atomic")

    def test_listed_ago(self):
        self.assertEqual(parse_listed_ago("Listed 3 hours ago in Boulder, CO")["minutes_ago"], 180)
        self.assertEqual(parse_listed_ago("Listed about an hour ago")["minutes_ago"], 60)

    def test_description_ignores_related_listings(self):
        """The longest span on the page is often a 'Today's picks' title, not the seller's text."""
        text = ("Lange Lx130 ski boots\n$100$150\nListed a week ago in Denver, CO\nDetails\nCondition\nNew\n"
                "Lange Lx130 ski boots new in box\nDenver, CO · Location is approximate\nSeller information\n"
                "Seller details\nVictor\n(29)\nRelated searches\nski boots\nToday's picks\n$65\n"
                "New Balance Men's 442 V2 Team Tf - Soccer Turf Shoes - Size 9\nSan Francisco, CA")
        d = parse_detail({"page_text": text, "photos": ["x"],
                          "description": "New Balance Men's 442 V2 Team Tf - Soccer Turf Shoes - Size 9"})
        self.assertEqual(d["description"], "Lange Lx130 ski boots new in box")
        self.assertNotIn("Soccer", d["page_text"])
        self.assertEqual(d["seller"]["name"], "Victor")

    def test_description_multiline_with_attributes(self):
        text = ("X\n$1\nDetails\nCondition\nUsed - Good\nBrand\nJones\nColor\nBlack\nLine one\n\nLine two\n"
                "Seller information\n")
        self.assertEqual(parse_detail({"page_text": text, "photos": ["x"]})["description"], "Line one\n\nLine two")

    def test_unavailable(self):
        with self.assertRaises(ListingUnavailable):
            parse_detail({"page_text": "This listing is no longer available", "photos": []})


class ScoringTests(SimpleTestCase):
    def test_tier0(self):
        self.assertEqual(tier0_reject_reason("ISO Volkl skis 177", Decimal(100)), "wanted/ISO post")
        self.assertEqual(tier0_reject_reason("Skis", None), "no price")
        self.assertIsNone(tier0_reject_reason("Volkl Mantra", Decimal(0)))

    def test_comps_stats_trims_outliers(self):
        s = comps_stats([100, 300, 310, 320, 330, 340, 2000])
        self.assertEqual(s["n"], 5)
        self.assertEqual(s["median"], 320)

    def test_compute_deal(self):
        d = compute_deal(DealInputs(asking=200, llm_resale=500, llm_confidence=80, local={"n": 0},
                                    id_confidence=90, distance_mi=20, cost_per_mile=0.35,
                                    condition_grade="B"))
        # 500 - 200 - pickup(20*2*0.35=14) - 5% friction(25) = 261
        self.assertEqual(d.profit, 261.0)
        self.assertEqual(d.confidence, 85)
        self.assertAlmostEqual(d.deal_score, 261 * 0.85, places=2)

    def test_penalties(self):
        d = compute_deal(DealInputs(asking=100, llm_resale=300, llm_confidence=80, local={"n": 0},
                                    id_confidence=80, distance_mi=None, cost_per_mile=0.35,
                                    shipping_only=True, multi_item=True, red_flags=["a", "b"],
                                    condition_grade="?"))
        self.assertEqual(d.confidence, 80 - 15 - 10 - 10 - 10)
        self.assertEqual(d.breakdown["pickup_cost"], 0.0)

    def test_blend_with_local(self):
        d = compute_deal(DealInputs(asking=100, llm_resale=400, llm_confidence=70,
                                    local={"n": 10, "median": 500, "min": 400, "max": 600},
                                    id_confidence=90, distance_mi=0, cost_per_mile=0.35, condition_grade="A"))
        # local sale 500*0.88=440, local weight 0.8 → 0.8*440 + 0.2*400 = 432
        self.assertAlmostEqual(d.resale, 432.0)

    def test_geo(self):
        self.assertIsNone(driving_miles("Nowhereville, CO", (39.739, -104.990)))
        self.assertGreater(driving_miles("Boulder, CO", (39.739, -104.990)), 20)


class PipelineStageTests(TestCase):
    def setUp(self):
        self.settings = PipelineSettings.get()

    def _listing(self, item, title, price, stage=Stage.RAW, **kw):
        return GearListing.objects.create(fb_item_id=item, url=f"https://x/{item}", title=title,
                                          asking_price=Decimal(price) if price is not None else None,
                                          stage=stage, city_text="Denver, CO", **kw)

    def test_prioritizer(self):
        from gear.prioritizer import prioritize_batch
        a = self._listing("a", "Volkl Mantra 177 w/ Griffons", 150)
        b = self._listing("b", "Kids snow pants", 10)
        c = self._listing("c", "ISO Black Crows Atris", 300)
        triage = P.TriageBatch(items=[
            P.TriageItem(idx=0, category="ski", brand="Volkl", model_guess="Mantra", is_kids=False,
                         priority=85, reason="cheap Mantras"),
            P.TriageItem(idx=1, category="other", brand="", model_guess="", is_kids=True,
                         priority=40, reason="clothing"),
        ])
        llm = StubLLM(triage=triage)
        counts = prioritize_batch(queue.claim(Stage.RAW, "prioritizer", limit=10), llm, self.settings)
        self.assertEqual(counts["rule_skipped"], 1)
        for obj in (a, b, c):
            obj.refresh_from_db()
        self.assertEqual((a.stage, a.priority, a.category), (Stage.QUEUED, 85, "ski"))
        self.assertEqual((b.stage, b.priority), (Stage.SKIPPED, 0))   # "other" forced to 0
        self.assertEqual(c.stage, Stage.SKIPPED)                      # ISO rule, no LLM
        self.assertEqual(llm.calls, ["TriageBatch"])

    def test_identify_creates_then_matches_catalog(self):
        from gear.identifier import identify_listing
        l1 = self._listing("i1", "Volkl Mantra 177", 200, stage=Stage.ENRICHED, photos=["u1", "u2"])
        l2 = self._listing("i2", "Mantra M6 skis", 250, stage=Stage.ENRICHED)
        llm = StubLLM(ident=make_ident())
        identify_listing(queue.claim(Stage.ENRICHED, "identifier")[0], llm, self.settings, fetch_images=fake_images)
        identify_listing(queue.claim(Stage.ENRICHED, "identifier")[0], llm, self.settings, fetch_images=fake_images)
        l1.refresh_from_db()
        l2.refresh_from_db()
        self.assertEqual(CatalogItem.objects.count(), 1)
        ci = CatalogItem.objects.get()
        self.assertEqual((ci.brand, ci.model, ci.year_min, ci.year_max), ("Volkl", "Mantra M6", 2021, 2023))
        self.assertEqual(l1.catalog_item, ci)
        self.assertEqual(l2.catalog_item, ci)
        self.assertEqual((l1.stage, l1.size_cm, l1.condition_grade, l1.id_confidence),
                         (Stage.IDENTIFIED, 177, "B", 90))
        self.assertEqual(l1.identification["images_sent"], 2)

    def test_identify_out_of_scope(self):
        from gear.identifier import identify_listing
        l = self._listing("o", "Thule ski rack", 100, stage=Stage.ENRICHED)
        identify_listing(queue.claim(Stage.ENRICHED, "identifier")[0],
                         StubLLM(ident=make_ident(category="other")), self.settings, fetch_images=fake_images)
        l.refresh_from_db()
        self.assertEqual(l.stage, Stage.SKIPPED)
        self.assertEqual(CatalogItem.objects.count(), 0)

    def _identified(self, item, price, ci, size=177):
        return self._listing(item, "Volkl Mantra", price, stage=Stage.IDENTIFIED, catalog_item=ci, category="ski",
                             size_cm=size, id_confidence=90, condition_grade="B", distance_mi=10,
                             identification={"identify": make_ident().model_dump()})

    def test_valuator_with_llm(self):
        from gear.valuator import value_listing
        ci = CatalogItem.objects.create(category="ski", brand="Volkl", model="Mantra M6")
        l = self._identified("v1", 200, ci)
        val = P.Valuation(resale_value_usd=450, quick_sale_usd=380, sell_days_estimate=10, demand="high",
                          confidence=80, reasoning="popular ski")
        llm = StubLLM(value=val)
        value_listing(queue.claim(Stage.IDENTIFIED, "valuator")[0], llm, self.settings)
        l.refresh_from_db()
        self.assertEqual(l.stage, Stage.JUDGED)
        # Denver listing, default home = Denver → "home" zone, 0 mi pickup:
        # 450 - 200 - pickup(0) - friction(22.5) = 227.5
        self.assertEqual(float(l.est_profit), 227.5)
        self.assertEqual(l.zone, "home")
        self.assertEqual(llm.calls, ["Valuation"])
        self.assertEqual(l.valuation["resale_source"], "llm")

    def test_valuator_uses_local_comps_only(self):
        from gear.valuator import value_listing
        ci = CatalogItem.objects.create(category="ski", brand="Volkl", model="Mantra M6")
        for i, p in enumerate([400, 420, 450, 460, 480]):
            self._listing(f"comp{i}", "Mantra", p, stage=Stage.JUDGED, catalog_item=ci, category="ski", size_cm=178)
        self._listing("farsize", "Mantra", 100, stage=Stage.JUDGED, catalog_item=ci, category="ski", size_cm=150)
        self._identified("v2", 200, ci)
        llm = StubLLM()
        deal = value_listing(queue.claim(Stage.IDENTIFIED, "valuator")[0], llm, self.settings)
        self.assertEqual(llm.calls, [])                              # no LLM needed
        self.assertEqual(deal.breakdown["local_comps"]["n"], 5)      # 150cm excluded by size window
        self.assertAlmostEqual(deal.resale, 450 * 0.88)

    def test_valuator_uses_item_price_for_separately_priced_listing(self):
        """'K2 boards' card says $123 but the identified Alchemist is listed at $350 in the description."""
        from gear.valuator import value_listing
        ci = CatalogItem.objects.create(category="snowboard", brand="K2", model="Alchemist")
        ident = make_ident(category="snowboard", priced_separately=True, item_asking_usd=350)
        l = self._listing("ms", "K2/Bataleon Snowboards", 123, stage=Stage.IDENTIFIED, catalog_item=ci,
                          category="snowboard", size_cm=163, id_confidence=90, condition_grade="B",
                          identification={"identify": ident.model_dump()})
        val = P.Valuation(resale_value_usd=400, quick_sale_usd=330, sell_days_estimate=10, demand="high",
                          confidence=80, reasoning="")
        deal = value_listing(queue.claim(Stage.IDENTIFIED, "valuator")[0], StubLLM(value=val), self.settings)
        self.assertEqual(deal.breakdown["asking"], 350.0)               # not the $123 card price
        self.assertEqual(deal.profit, 30.0)                              # 400 - 350 - 0 - 20
        self.assertEqual(deal.breakdown["confidence_adjustments"]["priced_separately"], -10)
        l.refresh_from_db()
        self.assertEqual(l.valuation["asking_source"], "item_price_in_description")

    def test_price_drop_requeues_judged(self):
        loc = MarketLocation.objects.create(name="Denver", fb_slug="denver")
        s = SearchDefinition.objects.create(name="Skis", query="skis", category=Category.SKI)
        ingest_cards([parse_card("/marketplace/item/777/", "$300\nVolkl Mantra\nDenver, CO")], s, loc)
        GearListing.objects.filter(fb_item_id="777").update(stage=Stage.JUDGED)
        ingest_cards([parse_card("/marketplace/item/777/", "$220\n$300\nVolkl Mantra\nDenver, CO")], s, loc)
        self.assertEqual(GearListing.objects.get(fb_item_id="777").stage, Stage.IDENTIFIED)


class ProviderOutageTests(TestCase):
    """A billing/quota outage must not burn listings' error budget."""

    def test_prioritizer_releases_on_llm_unavailable(self):
        import threading
        from gear.llm import LLMUnavailable
        from gear.prioritizer import PrioritizerService

        class DownLLM:
            def generate(self, **kw):
                raise LLMUnavailable("402 RESOURCE_EXHAUSTED: prepayment credits are depleted")

        for i in range(3):
            GearListing.objects.create(fb_item_id=f"d{i}", url=f"https://x/{i}", title="Volkl skis",
                                       asking_price=Decimal(100), stage=Stage.RAW)
        stop = threading.Event()
        stop.set()  # makes the provider backoff sleep return immediately
        svc = PrioritizerService(stop, llm=DownLLM())
        self.assertFalse(svc.tick(PipelineSettings.get()))
        self.assertEqual(svc.state, "llm_unavailable")
        for l in GearListing.objects.all():
            self.assertEqual((l.stage, l.claimed_by, l.error_count), (Stage.RAW, "", 0))


class FallbackTests(SimpleTestCase):
    def _llm(self, behaviors):
        from gear.llm import GeminiLLM, LLMResult
        llm = GeminiLLM.__new__(GeminiLLM)  # skip API client setup
        llm._exhausted_until = {}
        tried = []

        def once(model, *a):
            tried.append(model)
            b = behaviors[model]
            if isinstance(b, Exception):
                raise b
            return LLMResult(parsed=b, model=model)
        llm._generate_once = once
        return llm, tried

    def test_falls_back_on_overload(self):
        llm, tried = self._llm({"a": Exception("503 UNAVAILABLE high demand"), "b": "ok"})
        res = llm.generate(model="a", schema=None, prompt="", fallbacks=["b"])
        self.assertEqual((res.model, tried), ("b", ["a", "b"]))

    def test_quota_error_stops_immediately(self):
        from gear.llm import LLMUnavailable
        llm, tried = self._llm({"a": Exception("402 RESOURCE_EXHAUSTED credits depleted"), "b": "ok"})
        with self.assertRaises(LLMUnavailable):
            llm.generate(model="a", schema=None, prompt="", fallbacks=["b"])
        self.assertEqual(tried, ["a"])

    def test_quota_429_parks_model_and_falls_back(self):
        err = Exception("429 RESOURCE_EXHAUSTED. {'quotaId': 'PerDay-FreeTier', 'retryDelay': '42592s'}")
        llm, tried = self._llm({"a": err, "b": "ok"})
        self.assertEqual(llm.generate(model="a", schema=None, prompt="", fallbacks=["b"]).model, "b")
        self.assertEqual(llm.generate(model="a", schema=None, prompt="", fallbacks=["b"]).model, "b")
        self.assertEqual(tried, ["a", "b", "b"])  # 'a' parked after first 429

    def test_all_overloaded(self):
        from gear.llm import LLMUnavailable
        llm, tried = self._llm({"a": Exception("504 DEADLINE_EXCEEDED"), "b": Exception("503 UNAVAILABLE")})
        with self.assertRaises(LLMUnavailable):
            llm.generate(model="a", schema=None, prompt="", fallbacks=["b"])
        self.assertEqual(tried, ["a", "b"])


class GearApiTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from rest_framework.test import APIClient
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))

        def deal(item, profit, score, category="ski", **kw):
            return GearListing.objects.create(
                fb_item_id=item, url=f"https://x/{item}", title=f"deal {item}", stage=Stage.JUDGED,
                asking_price=Decimal(100), est_profit=Decimal(profit), deal_score=score, confidence=80,
                category=category, photos=[f"https://img/{item}.jpg"], **kw)
        self.best = deal("best", 300, 240)
        self.mid = deal("mid", 100, 80, category="snowboard")
        self.bad = deal("bad", -50, -40)
        self.gone = deal("gone", 500, 400, is_live=False)
        self.dismissed = deal("dis", 400, 320, user_action="dismissed")
        GearListing.objects.create(fb_item_id="raw", url="https://x/raw", title="raw", stage=Stage.RAW)

    def test_requires_auth(self):
        from rest_framework.test import APIClient
        self.assertEqual(APIClient().get("/api/gear/deals/").status_code, 401)

    def test_deals_ranked_and_filtered(self):
        r = self.client.get("/api/gear/deals/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual([d["fb_item_id"] for d in r.data], ["best", "mid", "bad"])  # no gone/dismissed/raw
        self.assertEqual(r.data[0]["photo"], "https://img/best.jpg")
        r = self.client.get("/api/gear/deals/?min_profit=0&category=snowboard")
        self.assertEqual([d["fb_item_id"] for d in r.data], ["mid"])
        r = self.client.get("/api/gear/deals/?show=dismissed")
        self.assertEqual([d["fb_item_id"] for d in r.data], ["dis"])

    def test_action(self):
        r = self.client.post(f"/api/gear/listings/{self.best.id}/action/", {"action": "contacted"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.best.refresh_from_db()
        self.assertEqual(self.best.user_action, "contacted")
        r = self.client.post(f"/api/gear/listings/{self.best.id}/action/", {"action": "bogus"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_detail_and_stats(self):
        r = self.client.get(f"/api/gear/listings/{self.best.id}/")
        self.assertEqual((r.status_code, r.data["title"]), (200, "deal best"))
        r = self.client.get("/api/gear/stats/")
        self.assertEqual(r.data["stages"]["judged"], 5)
        self.assertEqual(r.data["deals_hot"], 1)  # best only (gone/dismissed excluded, mid < 150)


class AlertTests(TestCase):
    class FakeSender:
        configured = True

        def __init__(self):
            self.sent = []

        def send(self, msg):
            self.sent.append(msg)

    def setUp(self):
        from .models import AlertRule
        self.rule = AlertRule.objects.create(name="hot", min_profit=150, min_confidence=60, channels=["ntfy"])
        self.ci = CatalogItem.objects.create(category="ski_boot", brand="Salomon", model="S/Lab MTN")

    def _deal(self, profit=200, conf=90, **kw):
        defaults = dict(fb_item_id="a1", url="https://www.facebook.com/marketplace/item/a1/", title="Salomon boots",
                        stage=Stage.JUDGED, asking_price=Decimal(150), est_resale_value=Decimal(380),
                        est_profit=Decimal(profit), confidence=conf, category="ski_boot", catalog_item=self.ci,
                        boot_mondo=Decimal("26.5"), condition_grade="B", city_text="Arvada, CO", distance_mi=8.8,
                        photos=["https://img/1.jpg"], valuation={"llm": {"reasoning": "Popular touring boot."}})
        defaults.update(kw)
        return GearListing.objects.create(**defaults)

    def test_alerts_once_then_realerts_on_profit_jump(self):
        from gear.alerts import maybe_alert
        sender = self.FakeSender()
        l = self._deal()
        self.assertTrue(maybe_alert(l, sender=sender))
        self.assertFalse(maybe_alert(l, sender=sender))          # no duplicate
        l.est_profit = Decimal(230)                              # +30: not enough
        self.assertFalse(maybe_alert(l, sender=sender))
        l.est_profit = Decimal(260)                              # +60 since alert: price drop alert
        self.assertTrue(maybe_alert(l, sender=sender))
        self.assertEqual(len(sender.sent), 2)
        self.assertTrue(sender.sent[1]["title"].startswith("Price drop!"))
        l.refresh_from_db()
        self.assertEqual(l.alerted_profit, Decimal(260))
        self.assertEqual(PipelineEvent.objects.filter(event="alert").count(), 2)

    def test_thresholds_and_exclusions(self):
        from gear.alerts import maybe_alert
        sender = self.FakeSender()
        self.assertFalse(maybe_alert(self._deal(profit=100, fb_item_id="lo"), sender=sender))
        self.assertFalse(maybe_alert(self._deal(conf=40, fb_item_id="lc"), sender=sender))
        self.assertFalse(maybe_alert(self._deal(fb_item_id="gone", is_live=False), sender=sender))
        self.assertFalse(maybe_alert(self._deal(fb_item_id="dis", user_action="dismissed"), sender=sender))
        self.rule.max_distance_mi = 5
        self.rule.save()
        self.assertFalse(maybe_alert(self._deal(fb_item_id="far"), sender=sender))
        self.assertEqual(sender.sent, [])

    def test_message_format(self):
        from gear.alerts import build_message
        m = build_message(self._deal())
        self.assertEqual(m["title"], "+$200 · Salomon S/Lab MTN mondo 26.5")
        self.assertIn("$150 asking → ~$380 resale", m["message"])
        self.assertIn("Arvada, CO (9 mi)", m["message"])
        self.assertEqual(m["click"], "https://www.facebook.com/marketplace/item/a1/")
        self.assertEqual(m["attach"], "https://img/1.jpg")
        self.assertEqual(m["priority"], 4)
        self.assertEqual(build_message(self._deal(profit=350, fb_item_id="big"))["priority"], 5)

    def test_sender_failure_never_raises(self):
        from gear.alerts import maybe_alert

        class Boom(self.FakeSender):
            def send(self, msg):
                raise RuntimeError("network down")
        l = self._deal()
        self.assertFalse(maybe_alert(l, sender=Boom()))
        l.refresh_from_db()
        self.assertIsNone(l.alerted_at)  # will retry on next valuation


class FitTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from .models import CatalogItem, RiderProfile
        self.user = User.objects.create_user("rider", password="p")
        self.p = RiderProfile.objects.create(user=self.user, name="Me", height_cm=180, weight_kg=77,
                                             boot_mondo=Decimal("27.5"), ability="advanced",
                                             wants=["ski", "ski_boot"], wishlist=["Bent Chetler"],
                                             gear_gender="mens")
        self.ci = CatalogItem.objects.create(category="ski", brand="Atomic", model="Bent 100")
        self.n = 0

    def _l(self, **kw):
        self.n += 1
        d = dict(fb_item_id=f"f{self.n}", url="https://x", title="skis", stage=Stage.JUDGED,
                 asking_price=Decimal(200), est_profit=Decimal(20), confidence=80, category="ski",
                 identification={"identify": {"gender": "mens"}})
        d.update(kw)
        return GearListing.objects.create(**d)

    def test_ski_ranges(self):
        from .fit import fit_for_profile, ski_range
        self.assertEqual(ski_range(self.p), (170, 183))
        self.assertEqual(fit_for_profile(self._l(size_cm=177), self.p)["status"], "fit")
        self.assertEqual(fit_for_profile(self._l(size_cm=187), self.p)["status"], "close")
        self.assertEqual(fit_for_profile(self._l(size_cm=150), self.p)["status"], "no")
        self.assertEqual(fit_for_profile(self._l(size_cm=None), self.p)["status"], "unknown")

    def test_boots_by_shell(self):
        from .fit import fit_for_profile
        self.assertEqual(fit_for_profile(self._l(category="ski_boot", boot_mondo=Decimal("27.0")), self.p)["status"], "fit")
        self.assertEqual(fit_for_profile(self._l(category="ski_boot", boot_mondo=Decimal("28.5")), self.p)["status"], "close")
        self.assertEqual(fit_for_profile(self._l(category="ski_boot", boot_mondo=Decimal("25.5")), self.p)["status"], "no")

    def test_unwanted_category_kids_gender_budget_wishlist(self):
        from .fit import fit_for_profile
        self.assertIsNone(fit_for_profile(self._l(category="snowboard", size_cm=158), self.p))
        self.assertEqual(fit_for_profile(self._l(size_cm=177, identification={"identify": {"gender": "kids"}}), self.p)["status"], "no")
        r = fit_for_profile(self._l(size_cm=177, identification={"identify": {"gender": "womens"}}), self.p)
        self.assertEqual(r["status"], "close")
        self.p.max_budget = Decimal(150)
        self.assertTrue(fit_for_profile(self._l(size_cm=177), self.p)["over_budget"])
        r = fit_for_profile(self._l(category="snowboard", title="Atomic Bent Chetler 100"), self.p)
        self.assertEqual(r["wishlist_hits"], ["Bent Chetler"])

    def test_board_range(self):
        from .fit import board_range
        self.p.ability = "intermediate"
        self.assertEqual(board_range(self.p), (151, 162))

    def test_fit_alert_lower_threshold(self):
        from gear.alerts import maybe_alert

        class Sender:
            configured = True
            sent = []

            def send(self, msg):
                self.sent.append(msg)
        s = Sender()
        # +$20 wouldn't hit a $150 rule, but it fits → alert
        l = self._l(size_cm=177, url="https://www.facebook.com/marketplace/item/9/")
        self.assertTrue(maybe_alert(l, sender=s, rules=[]))
        self.assertTrue(s.sent[0]["title"].startswith("Fits Me! +$20"))
        self.assertFalse(maybe_alert(self._l(size_cm=150), sender=s, rules=[]))            # doesn't fit
        self.assertFalse(maybe_alert(self._l(size_cm=177, est_profit=Decimal(-40)), sender=s, rules=[]))  # below floor
        self.p.alert_on_fit = False
        self.p.save()
        self.assertFalse(maybe_alert(self._l(size_cm=177), sender=s, rules=[]))


class ProfileAndChatApiTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from rest_framework.test import APIClient
        self.user = User.objects.create_user("u2", password="p")
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.listing = GearListing.objects.create(
            fb_item_id="c1", url="https://x", title="Salomon QST 106 181", stage=Stage.JUDGED,
            asking_price=Decimal(250), est_profit=Decimal(40), confidence=80, category="ski", size_cm=181,
            deal_score=10)

    def test_profile_crud_and_fit_on_deals(self):
        r = self.client.post("/api/gear/profiles/", {"name": "Me", "height_cm": 183, "ability": "advanced",
                                                     "wants": ["ski"], "styles": ["powder"]}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        pid = r.data["id"]
        self.assertEqual(r.data["ski_range"], [173, 191])
        deals = self.client.get("/api/gear/deals/").data
        self.assertEqual(deals[0]["fit"]["status"], "fit")
        self.assertEqual(len(self.client.get("/api/gear/deals/?fits=fit").data), 1)
        self.client.patch(f"/api/gear/profiles/{pid}/", {"height_cm": 160}, format="json")
        self.assertEqual(len(self.client.get("/api/gear/deals/?fits=fit").data), 0)
        bad = self.client.post("/api/gear/profiles/", {"wants": ["kayak"]}, format="json")
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.client.delete(f"/api/gear/profiles/{pid}/").status_code, 204)

    def test_profiles_are_per_user(self):
        from django.contrib.auth.models import User
        from .models import RiderProfile
        other = RiderProfile.objects.create(user=User.objects.create_user("x"), name="Other")
        self.assertEqual(self.client.get(f"/api/gear/profiles/{other.id}/").status_code, 404)
        self.assertEqual(self.client.get("/api/gear/profiles/").data, [])

    def test_chat_roundtrip(self):
        from unittest import mock
        from .models import ListingChatMessage

        def fake_reply(listing, user, message):
            ListingChatMessage.objects.create(listing=listing, user=user, role="user", content=message)
            return ListingChatMessage.objects.create(listing=listing, user=user, role="assistant",
                                                     content="It's a 106mm waist freeride ski.")
        with mock.patch("apps.gear.chat.reply", side_effect=fake_reply):
            r = self.client.post(f"/api/gear/listings/{self.listing.id}/chat/", {"message": "waist width?"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertIn("106mm", r.data["content"])
        hist = self.client.get(f"/api/gear/listings/{self.listing.id}/chat/").data
        self.assertEqual([m["role"] for m in hist], ["user", "assistant"])
        self.assertEqual(self.client.post(f"/api/gear/listings/{self.listing.id}/chat/", {"message": " "}, format="json").status_code, 400)
        self.client.delete(f"/api/gear/listings/{self.listing.id}/chat/")
        self.assertEqual(self.client.get(f"/api/gear/listings/{self.listing.id}/chat/").data, [])

    def test_dossier_includes_profile_and_fit(self):
        from .chat import dossier
        from .models import RiderProfile
        p = RiderProfile.objects.create(user=self.user, name="Me", height_cm=183, ability="advanced", notes="mostly tree skiing")
        d = dossier(self.listing, [p])
        self.assertIn("Salomon QST 106 181", d)
        self.assertIn("mostly tree skiing", d)
        self.assertIn("Automatic fit check: FIT", d)


class BootShapeTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from .models import RiderProfile
        self.p = RiderProfile.objects.create(user=User.objects.create_user("b"), name="Me", boot_mondo=Decimal("25.5"),
                                             boot_last_mm=98, boot_flex_min=110, boot_flex_max=130)
        self.n = 0

    def _boot(self, brand, model, mondo="25.5"):
        from .models import CatalogItem
        self.n += 1
        ci = CatalogItem.objects.create(category="ski_boot", brand=brand, model=model)
        return GearListing.objects.create(fb_item_id=f"b{self.n}", url="https://x", title=f"{brand} {model}",
                                          category="ski_boot", boot_mondo=Decimal(mondo), catalog_item=ci)

    def test_last_and_flex_lookup(self):
        from .fit import boot_flex, boot_last
        self.assertEqual(boot_last(self._boot("Atomic", "Hawx Ultra 120 S")), 98)
        self.assertEqual(boot_last(self._boot("Atomic", "Hawx Magna 110")), 102)
        self.assertEqual(boot_last(self._boot("Tecnica", "Mach1 LV 120")), 98)
        self.assertEqual(boot_last(self._boot("Lange", "RX 120")), 100)
        self.assertEqual(boot_flex(self._boot("Atomic", "Hawx Ultra 120 S")), 120)
        self.assertEqual(boot_flex(self._boot("Salomon", "S/Pro 100")), 100)
        self.assertIsNone(boot_last(self._boot("Brandless", "Mystery")))

    def test_fit_statuses(self):
        from .fit import fit_for_profile
        st = lambda b, m, mondo="25.5": fit_for_profile(self._boot(b, m, mondo), self.p)["status"]
        self.assertEqual(st("Atomic", "Hawx Ultra 120 S"), "fit")
        self.assertEqual(st("Lange", "RX 120"), "close")              # 100mm: roomier
        self.assertEqual(st("Atomic", "Hawx Ultra 90"), "close")      # flex outside 110–130
        self.assertEqual(st("Atomic", "Hawx Ultra 120", "28.5"), "no")


    def test_magna_is_no(self):
        from .fit import fit_for_profile
        r = fit_for_profile(self._boot("Atomic", "Hawx Magna 120"), self.p)
        self.assertEqual(r["status"], "no")
        self.assertIn("swim", " ".join(r["reasons"]))


class ImageMimeTests(SimpleTestCase):
    """A listing video's MP4 sent as image/jpeg made Gemini 400 and failed the listing."""

    def test_sniffs_images_and_rejects_video(self):
        from .media import image_mime
        self.assertEqual(image_mime(b"\xff\xd8\xff\xe0\x00\x10JFIF"), "image/jpeg")
        self.assertEqual(image_mime(b"\x89PNG\r\n\x1a\n...."), "image/png")
        self.assertEqual(image_mime(b"RIFF\x00\x00\x00\x00WEBPVP8 "), "image/webp")
        self.assertIsNone(image_mime(b"\x00\x00\x00 ftypisom"))       # MP4
        self.assertIsNone(image_mime(b"URL signature expired"))
        self.assertIsNone(image_mime(b""))


class PricingTests(SimpleTestCase):
    def test_prices_aliases_and_increase(self):
        import datetime
        from .pricing import cost_usd, price_for
        dec, jan = datetime.date(2026, 12, 6), datetime.date(2027, 1, 2)
        self.assertEqual(price_for("gemini-3.5-flash", dec), (0.75, 3.75))       # alias → 3.6-flash
        self.assertEqual(price_for("gemini-3.6-flash", jan), (1.50, 7.50))
        self.assertEqual(price_for("gemini-3.5-flash-lite", jan), (0.30, 2.50))
        self.assertEqual(cost_usd("gemini-3.5-flash-lite", 1_000_000, 100_000, dec), 0.55)


class PipelineApiTests(TestCase):
    def test_pipeline_endpoint(self):
        from django.contrib.auth.models import User
        from rest_framework.test import APIClient
        c = APIClient()
        c.force_authenticate(User.objects.create_user("pp"))
        GearListing.objects.create(fb_item_id="q1", url="https://x", title="Volkl Mantra", stage=Stage.QUEUED, priority=80)
        GearListing.objects.create(fb_item_id="q2", url="https://x", title="Old skis", stage=Stage.QUEUED, priority=40)
        GearListing.objects.create(fb_item_id="s1", url="https://x", title="Kids sled", stage=Stage.SKIPPED)
        r = c.get("/api/gear/pipeline/?stage=queued")
        self.assertEqual(r.status_code, 200)
        self.assertEqual([i["title"] for i in r.data["items"]], ["Volkl Mantra", "Old skis"])   # claim order
        st = {s["stage"]: s for s in r.data["stages"]}
        self.assertEqual(st["queued"]["count"], 2)
        self.assertEqual(st["queued"]["service"], "enricher")
        self.assertEqual(r.data["backlog"], 2)
        self.assertEqual(c.get("/api/gear/pipeline/?stage=skipped").data["items"][0]["title"], "Kids sled")


class TrackingTests(TestCase):
    def setUp(self):
        from .models import CatalogItem, TrackedItem
        mk = lambda cat, b, m: CatalogItem.objects.create(category=cat, brand=b, model=m)
        self.r10 = mk("ski", "Blizzard", "Rustler 10")
        self.r105 = mk("ski", "Blizzard", "Rustler 105")
        self.r10w = mk("ski", "Blizzard", "Rustler 10 Jr")
        self.bc = mk("ski", "Black Crow", "Atris")
        self.sm = mk("ski_boot", "Nordica", "Speed Machine 3 120")
        self.t_r10 = TrackedItem.objects.create(name="Blizzard Rustler 10", category="ski", brand="Blizzard", keywords=["rustler 10"])
        self.t_atris = TrackedItem.objects.create(name="Black Crows Atris", category="ski", brand="Black Crows", keywords=["atris"])
        self.t_sm = TrackedItem.objects.create(name="Nordica Speedmachine", category="ski_boot", brand="Nordica", keywords=["speedmachine"])

    def test_matching(self):
        from .tracking import catalog_ids_by_item
        ids = catalog_ids_by_item([self.t_r10, self.t_atris, self.t_sm])
        self.assertEqual(ids[self.t_r10.id], [self.r10.id])          # not 105, not Jr
        self.assertEqual(ids[self.t_atris.id], [self.bc.id])         # brand plural tolerant
        self.assertEqual(ids[self.t_sm.id], [self.sm.id])            # spacing tolerant

    def test_api_overview_and_detail(self):
        from django.contrib.auth.models import User
        from rest_framework.test import APIClient
        c = APIClient()
        c.force_authenticate(User.objects.create_user("tr"))
        mk = lambda fid, price, **kw: GearListing.objects.create(
            fb_item_id=fid, url="https://x", title="Rustler 10", stage=Stage.JUDGED, catalog_item=self.r10,
            category="ski", asking_price=Decimal(price), **kw)
        mk("a", 300)
        mk("b", 400)
        mk("c", 500, includes={"bindings": True})
        GearListing.objects.create(fb_item_id="e", url="https://x", title="x", stage=Stage.QUEUED, catalog_item=self.r10)
        d = c.get("/api/gear/tracked/").data
        row = next(r for r in d["items"] if r["name"] == "Blizzard Rustler 10")
        self.assertEqual(row["listings"], 3)                                  # queued one excluded
        self.assertEqual(row["item_only"]["median"], 350)
        self.assertEqual(row["with_extras"]["n"], 1)
        det = c.get(f"/api/gear/tracked/{self.t_r10.id}/").data
        self.assertEqual(len(det["listings"]), 3)
        self.assertEqual(det["variants"][0]["label"], "Blizzard Rustler 10")
        self.assertTrue(any(l["bundle"] for l in det["listings"]))
        r = c.patch(f"/api/gear/tracked/{self.t_r10.id}/", {"keywords": ["rustler 10", "rustler 105"]}, format="json")
        self.assertEqual(len(r.data["variants"]), 2)
        r = c.post("/api/gear/tracked/", {"name": "Volkl Mantra", "category": "ski", "brand": "Volkl",
                                          "keywords": ["mantra"]}, format="json")
        self.assertEqual(r.status_code, 201)


class SlidingConfidenceTests(TestCase):
    def test_required_confidence_slides_with_profit(self):
        from .fit import required_confidence
        self.assertEqual(required_confidence(150, 60), 60)
        self.assertEqual(required_confidence(299.99, 60), 60)
        self.assertEqual(required_confidence(300, 60), 45)
        self.assertEqual(required_confidence(557.6, 60), 35)
        self.assertEqual(required_confidence(None, 60), 60)
        # never stricter than the configured base
        self.assertEqual(required_confidence(600, 30), 30)


from .models import AlertRule, RiderProfile  # noqa: E402


class ZoneTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        self.user = User.objects.create_user("zoner", password="p")
        self.profile = RiderProfile.objects.create(
            user=self.user, name="Me", home_city="Colorado Springs",
            zone_alert_floors={"home": 75, "denver": 150, "mountains": 200})

    def test_zones_from_springs(self):
        from . import geo
        home = geo.home_base()
        self.assertEqual(home.city, "Colorado Springs")
        cases = {"Monument, CO": "home", "Woodland Park, CO": "home", "Castle Rock, CO": "denver",
                 "Boulder, CO": "denver", "Frisco, CO": "mountains", "Salida, CO": "mountains",
                 "Pueblo, CO": "other", "Ships to you": "ship", "Atlantis, CO": ""}
        for city, zone in cases.items():
            self.assertEqual(geo.zone_for(city, home), zone, city)

    def test_pickup_miles_by_zone(self):
        from . import geo
        home = geo.home_base()
        self.assertEqual(geo.pickup_miles("Denver, CO", "denver", home), geo.TRIP_MIN_MI)   # on the way
        self.assertGreater(geo.pickup_miles("Boulder, CO", "denver", home), 20)             # real detour
        self.assertEqual(geo.pickup_miles("Frisco, CO", "mountains", home), geo.TRIP_MIN_MI)
        self.assertAlmostEqual(geo.pickup_miles("Monument, CO", "home", home),
                               geo.driving_miles("Monument, CO", home.coords))

    def test_rezone_reprices_judged_listing(self):
        from . import geo
        l = GearListing.objects.create(
            fb_item_id="z1", title="Skis", city_text="Denver, CO", stage=Stage.JUDGED, confidence=80,
            est_profit=Decimal("0"), valuation={"resale": 400, "asking": 200, "sell_friction": 20})
        geo.rezone_all()
        l.refresh_from_db()
        self.assertEqual(l.zone, "denver")
        self.assertGreater(l.distance_mi, 70)
        self.assertEqual(float(l.est_profit), 400 - 200 - 20 - geo.TRIP_MIN_MI * 2 * 0.35)
        self.assertEqual(l.valuation["pickup_note"], "extra on a Denver trip")

    def test_zone_floor_and_fit_floor(self):
        from .fit import zone_floor
        self.assertEqual(zone_floor({"home": 75}, "home", 150), Decimal("75"))
        self.assertEqual(zone_floor({"home": 75}, "denver", 150), Decimal("150"))
        self.assertEqual(zone_floor(None, "home", 150), Decimal("150"))

    def test_alert_rules_use_zone_floors(self):
        from gear.alerts import matching_rules
        rule = AlertRule(name="Default", min_profit=Decimal("150"), min_confidence=60, enabled=True, channels=["ntfy"])
        l = GearListing(fb_item_id="z2", title="x", est_profit=Decimal("90"), confidence=80, is_live=True, zone="home")
        floors = self.profile.zone_alert_floors
        self.assertEqual(len(matching_rules(l, [rule], floors)), 1)     # $90 clears the $75 home bar
        l.zone = "denver"
        self.assertEqual(matching_rules(l, [rule], floors), [])         # but not the $150 Denver bar
        l.zone, l.est_profit = "mountains", Decimal("180")
        self.assertEqual(matching_rules(l, [rule], floors), [])         # nor $200 in the mountains

    def test_near_me_api_and_home_validation(self):
        from rest_framework.test import APIClient
        c = APIClient()
        c.force_authenticate(self.user)
        GearListing.objects.create(fb_item_id="n1", title="Home deal", city_text="Monument, CO", zone="home",
                                   stage=Stage.JUDGED, is_live=True, est_profit=Decimal("100"), deal_score=80)
        GearListing.objects.create(fb_item_id="n2", title="Passed", city_text="Monument, CO", zone="home",
                                   stage=Stage.JUDGED, is_live=True, est_profit=Decimal("300"), user_action="passed")
        r = c.get("/api/gear/near-me/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["home_city"], "Colorado Springs")
        zones = {z["zone"]: z for z in r.data["zones"]}
        self.assertEqual([d["title"] for d in zones["home"]["deals"]], ["Home deal"])
        self.assertEqual(c.get("/api/gear/deals/?zone=home").data[0]["zone"], "home")
        bad = c.patch(f"/api/gear/profiles/{self.profile.id}/", {"home_city": "Atlantis"}, format="json")
        self.assertEqual(bad.status_code, 400)
