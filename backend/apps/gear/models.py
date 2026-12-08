"""
FLIPPY v2 — snow gear deal engine models.

The pipeline is driven by GearListing.stage + GearListing.priority:
Postgres is the queue. Each worker service claims rows in its input stage
(see worker/gear/queue.py), does its work, and advances the stage.

    raw → queued → enriched → identified → judged
       ↘ skipped (kept for price history, never enriched)
    any stage → failed (after too many errors)
"""
import datetime

from django.conf import settings
from django.db import models
from django.utils import timezone


class Category(models.TextChoices):
    SKI = "ski", "Skis"
    SKI_BOOT = "ski_boot", "Ski boots"
    SNOWBOARD = "snowboard", "Snowboard"
    BUNDLE = "bundle", "Bundle / mixed"
    OTHER = "other", "Other / not gear"


class Stage(models.TextChoices):
    RAW = "raw", "Raw (scraped card)"
    QUEUED = "queued", "Queued for enrichment"
    SKIPPED = "skipped", "Skipped (low priority)"
    ENRICHED = "enriched", "Enriched (detail page fetched)"
    IDENTIFIED = "identified", "Identified (catalog matched)"
    JUDGED = "judged", "Judged (valued)"
    FAILED = "failed", "Failed"


# ─── Configuration ────────────────────────────────────────────────────────────

class PipelineSettings(models.Model):
    """Singleton control panel for the v2 worker (edit in Django admin)."""
    scraper_enabled = models.BooleanField(default=True)
    prioritizer_enabled = models.BooleanField(default=True)
    enricher_enabled = models.BooleanField(default=True)
    identifier_enabled = models.BooleanField(default=True)
    valuator_enabled = models.BooleanField(default=True)

    # Global rate cap: minimum seconds between any two Facebook page loads.
    # Actual gap is randomized between min_request_gap_s and 1.6× that.
    min_request_gap_s = models.PositiveIntegerField(default=15)

    # Scan window (local time). Outside it the scraper sleeps.
    schedule_enabled = models.BooleanField(default=True)
    schedule_start = models.TimeField(default=datetime.time(6, 0))
    schedule_end = models.TimeField(default=datetime.time(23, 30))
    schedule_timezone = models.CharField(max_length=64, default="America/Denver")

    # Prioritizer: listings scoring at/above this go to enrichment; below → skipped.
    priority_threshold = models.PositiveSmallIntegerField(default=35)
    # Gemini models. Identify/value use llm_model; the high-volume prioritizer uses
    # triage_model. On overload/timeouts each call falls back through llm_fallback_models.
    llm_model = models.CharField(max_length=60, default="gemini-3.6-flash")
    triage_model = models.CharField(max_length=60, default="gemini-3.5-flash-lite")
    llm_fallback_models = models.CharField(
        max_length=300, default="gemini-3.5-flash-lite,gemini-3-flash-preview",
        help_text="Comma-separated, tried in order when the primary model is overloaded",
    )
    # Pickup cost per round-trip mile (gas + time), used in profit math.
    pickup_cost_per_mile = models.DecimalField(max_digits=5, decimal_places=2, default=0.35)

    # Home base for pickup-distance math (defaults: Denver)
    home_lat = models.FloatField(default=39.7392)
    home_lon = models.FloatField(default=-104.9903)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Pipeline settings"
        verbose_name_plural = "Pipeline settings"

    def __str__(self):
        return "Pipeline settings"

    def fallbacks(self) -> list:
        return [m.strip() for m in self.llm_fallback_models.split(",") if m.strip()]

    @classmethod
    def get(cls) -> "PipelineSettings":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class MarketLocation(models.Model):
    """A Facebook Marketplace city to search in."""
    name = models.CharField(max_length=100)
    fb_slug = models.CharField(
        max_length=100, unique=True,
        help_text="Marketplace URL slug, e.g. 'denver' in facebook.com/marketplace/denver/",
    )
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    enabled = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class SearchDefinition(models.Model):
    """A marketplace query run across a set of locations on its own interval."""
    name = models.CharField(max_length=100)
    query = models.CharField(max_length=200)
    category = models.CharField(max_length=20, choices=Category.choices)
    locations = models.ManyToManyField(MarketLocation, through="SearchTarget", related_name="searches")
    min_price = models.PositiveIntegerField(null=True, blank=True)
    max_price = models.PositiveIntegerField(null=True, blank=True)
    days_since_listed = models.PositiveSmallIntegerField(default=1)
    interval_minutes = models.PositiveIntegerField(default=5)
    jitter_pct = models.PositiveSmallIntegerField(
        default=30, help_text="± randomization applied to the interval, in percent",
    )
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["category", "name"]

    def __str__(self):
        return f"{self.name} ({self.query})"


class SearchTarget(models.Model):
    """One (search × location) pair — the unit the scraper schedules."""
    search = models.ForeignKey(SearchDefinition, on_delete=models.CASCADE, related_name="targets")
    location = models.ForeignKey(MarketLocation, on_delete=models.CASCADE, related_name="targets")
    next_run_at = models.DateTimeField(default=timezone.now, db_index=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_card_count = models.IntegerField(null=True, blank=True)
    last_new_count = models.IntegerField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")
    consecutive_failures = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("search", "location")]

    def __str__(self):
        return f"{self.search.name} @ {self.location.name}"


# ─── Catalog ──────────────────────────────────────────────────────────────────

class CatalogItem(models.Model):
    """A specific product: e.g. 'Volkl Mantra M6, 2021–2023'. Size lives on the listing."""
    category = models.CharField(max_length=20, choices=Category.choices)
    brand = models.CharField(max_length=80)
    model = models.CharField(max_length=160)
    year_min = models.PositiveSmallIntegerField(null=True, blank=True)
    year_max = models.PositiveSmallIntegerField(null=True, blank=True)
    msrp = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    aliases = models.JSONField(default=list, blank=True)
    attributes = models.JSONField(
        default=dict, blank=True,
        help_text="Category-specific facts: waist width, flex, profile, etc.",
    )
    needs_review = models.BooleanField(default=True)
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["category", "brand", "model"]
        indexes = [models.Index(fields=["category", "brand"])]

    def __str__(self):
        years = ""
        if self.year_min:
            years = f" {self.year_min}" + (f"–{self.year_max}" if self.year_max and self.year_max != self.year_min else "")
        return f"{self.brand} {self.model}{years}"


# ─── Listings ─────────────────────────────────────────────────────────────────

class GearListing(models.Model):
    # Identity (from search card)
    fb_item_id = models.CharField(max_length=32, unique=True)
    url = models.URLField(max_length=500)
    title = models.TextField()
    asking_price = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    original_price = models.DecimalField(
        max_digits=9, decimal_places=2, null=True, blank=True,
        help_text="Struck-through price shown on the card when the seller dropped it",
    )
    city_text = models.CharField(max_length=120, blank=True, default="")
    thumb_url = models.TextField(blank=True, default="")
    market_location = models.ForeignKey(MarketLocation, null=True, blank=True, on_delete=models.SET_NULL)
    search = models.ForeignKey(SearchDefinition, null=True, blank=True, on_delete=models.SET_NULL)
    search_category = models.CharField(max_length=20, choices=Category.choices, blank=True, default="")

    # Queue state
    stage = models.CharField(max_length=20, choices=Stage.choices, default=Stage.RAW)
    priority = models.SmallIntegerField(default=0)
    priority_reason = models.TextField(blank=True, default="")
    claimed_by = models.CharField(max_length=40, blank=True, default="")
    claimed_at = models.DateTimeField(null=True, blank=True)
    stage_changed_at = models.DateTimeField(default=timezone.now)
    error_count = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True, default="")

    # Lifecycle
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    posted_at = models.DateTimeField(null=True, blank=True)
    is_live = models.BooleanField(default=True)
    removed_at = models.DateTimeField(null=True, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)

    # Enrichment (detail page)
    description = models.TextField(blank=True, default="")
    photos = models.JSONField(default=list, blank=True)
    seller = models.JSONField(default=dict, blank=True)
    raw_attributes = models.JSONField(default=dict, blank=True)
    distance_mi = models.FloatField(null=True, blank=True)
    zone = models.CharField(max_length=12, blank=True, default="", db_index=True,
                            help_text="home / denver / mountains / other / ship (see geo.py)")

    # Identification
    category = models.CharField(max_length=20, choices=Category.choices, blank=True, default="")
    catalog_item = models.ForeignKey(CatalogItem, null=True, blank=True, on_delete=models.SET_NULL, related_name="listings")
    size_cm = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Ski/board length")
    boot_mondo = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    size_text = models.CharField(max_length=60, blank=True, default="")
    condition_grade = models.CharField(max_length=1, blank=True, default="", help_text="A (like new) … D (rough)")
    condition_notes = models.TextField(blank=True, default="")
    includes = models.JSONField(default=dict, blank=True, help_text="bindings, boots, poles…")
    id_confidence = models.PositiveSmallIntegerField(null=True, blank=True)
    identification = models.JSONField(default=dict, blank=True)

    # Valuation
    est_resale_value = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    est_profit = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    confidence = models.PositiveSmallIntegerField(null=True, blank=True)
    deal_score = models.FloatField(null=True, blank=True, db_index=True)
    valuation = models.JSONField(default=dict, blank=True)
    alerted_at = models.DateTimeField(null=True, blank=True)
    alerted_profit = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True,
                                         help_text="Profit at last alert; re-alert only if it rises meaningfully")

    # User feedback
    class UserAction(models.TextChoices):
        NONE = "", "—"
        DISMISSED = "dismissed", "Dismissed"
        CONTACTED = "contacted", "Contacted"
        BOUGHT = "bought", "Bought"
        PASSED = "passed", "Passed"

    user_action = models.CharField(max_length=20, choices=UserAction.choices, blank=True, default="")
    user_notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-first_seen_at"]
        indexes = [
            models.Index(fields=["stage", "-priority"], name="gear_queue_idx"),
            models.Index(fields=["is_live", "-deal_score"], name="gear_best_deals_idx"),
            models.Index(fields=["catalog_item", "size_cm"]),
            models.Index(fields=["-first_seen_at"]),
        ]

    def __str__(self):
        price = f"${self.asking_price:.0f}" if self.asking_price is not None else "?"
        return f"{price} {self.title[:60]}"


class PriceObservation(models.Model):
    """Every price we've seen for a listing — feeds price-drop detection and comps."""
    listing = models.ForeignKey(GearListing, on_delete=models.CASCADE, related_name="price_history")
    price = models.DecimalField(max_digits=9, decimal_places=2, null=True)
    observed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["observed_at"]


class CompSnapshot(models.Model):
    """Cached comparable-price stats for a catalog item (optionally per size bucket)."""
    class Source(models.TextChoices):
        LOCAL = "local", "Local listings"
        EBAY = "ebay", "eBay sold"
        PRIOR = "prior", "Model estimate"

    catalog_item = models.ForeignKey(CatalogItem, on_delete=models.CASCADE, related_name="comps")
    size_bucket = models.CharField(max_length=20, blank=True, default="")
    source = models.CharField(max_length=10, choices=Source.choices)
    median = models.DecimalField(max_digits=9, decimal_places=2, null=True)
    p25 = models.DecimalField(max_digits=9, decimal_places=2, null=True)
    p75 = models.DecimalField(max_digits=9, decimal_places=2, null=True)
    n = models.PositiveIntegerField(default=0)
    avg_days_to_sell = models.FloatField(null=True, blank=True)
    computed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [models.Index(fields=["catalog_item", "size_bucket", "source"])]


# ─── Observability ────────────────────────────────────────────────────────────

class PipelineEvent(models.Model):
    """One row per meaningful pipeline action: stage moves, scrapes, LLM calls, errors."""
    listing = models.ForeignKey(GearListing, null=True, blank=True, on_delete=models.CASCADE, related_name="events")
    service = models.CharField(max_length=30)
    event = models.CharField(max_length=40)
    stage_from = models.CharField(max_length=20, blank=True, default="")
    stage_to = models.CharField(max_length=20, blank=True, default="")
    detail = models.JSONField(default=dict, blank=True)
    tokens = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0)
    duration_ms = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["service", "-created_at"])]


class ServiceHeartbeat(models.Model):
    """One row per worker service loop (scraper, prioritizer, …)."""
    service = models.CharField(max_length=30, unique=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    state = models.CharField(max_length=30, blank=True, default="")
    detail = models.CharField(max_length=300, blank=True, default="")
    processed_total = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.service}: {self.state}"


class AlertRule(models.Model):
    name = models.CharField(max_length=100)
    category = models.CharField(max_length=20, choices=Category.choices, blank=True, default="",
                                help_text="Blank = all categories")
    min_profit = models.DecimalField(max_digits=8, decimal_places=2, default=150)
    min_confidence = models.PositiveSmallIntegerField(default=60)
    max_distance_mi = models.PositiveIntegerField(null=True, blank=True)
    channels = models.JSONField(default=list, blank=True, help_text='e.g. ["ntfy"]')
    enabled = models.BooleanField(default=True)

    def __str__(self):
        return self.name


# ─── Rider profiles & listing chat ────────────────────────────────────────────

class RiderProfile(models.Model):
    """Who the gear is for. Used to flag listings that fit and to personalize chat."""

    class Ability(models.TextChoices):
        BEGINNER = "beginner", "Beginner"
        INTERMEDIATE = "intermediate", "Intermediate"
        ADVANCED = "advanced", "Advanced"
        EXPERT = "expert", "Expert"

    class GearGender(models.TextChoices):
        ANY = "any", "Any"
        MENS = "mens", "Men's / unisex"
        WOMENS = "womens", "Women's / unisex"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="rider_profiles")
    name = models.CharField(max_length=80, default="Me")
    is_active = models.BooleanField(default=True, help_text="Inactive profiles are ignored for fit + alerts")

    height_cm = models.PositiveSmallIntegerField(null=True, blank=True)
    weight_kg = models.PositiveSmallIntegerField(null=True, blank=True)
    boot_mondo = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    boot_last_mm = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Preferred boot last width")
    boot_flex_min = models.PositiveSmallIntegerField(null=True, blank=True)
    boot_flex_max = models.PositiveSmallIntegerField(null=True, blank=True)
    current_boot = models.CharField(max_length=120, blank=True, default="",
                                    help_text="Boot that fits you best, e.g. 'Atomic Hawx Ultra 120 S'")
    ability = models.CharField(max_length=20, choices=Ability.choices, default=Ability.INTERMEDIATE)
    gear_gender = models.CharField(max_length=10, choices=GearGender.choices, default=GearGender.ANY)
    styles = models.JSONField(default=list, blank=True, help_text='e.g. ["all-mountain","powder","touring","park"]')
    wants = models.JSONField(default=list, blank=True, help_text='Categories wanted: ["ski","ski_boot","snowboard"]')

    # Optional overrides of the computed size ranges
    ski_length_min = models.PositiveSmallIntegerField(null=True, blank=True)
    ski_length_max = models.PositiveSmallIntegerField(null=True, blank=True)
    board_length_min = models.PositiveSmallIntegerField(null=True, blank=True)
    board_length_max = models.PositiveSmallIntegerField(null=True, blank=True)

    max_budget = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    wishlist = models.JSONField(default=list, blank=True,
                                help_text='Keywords to watch for, e.g. ["Shift binding","Bent Chetler","Hoji"]')
    notes = models.TextField(blank=True, default="", help_text="Anything else you're looking for (fed to chat)")

    alert_on_fit = models.BooleanField(default=True, help_text="Push alert when a good deal fits this profile")
    alert_min_profit = models.DecimalField(
        max_digits=8, decimal_places=2, default=0,
        help_text="Fit alerts fire at this profit or better (0 = priced at or below resale value)")

    # Home base: drives distance, pickup cost and the Home / Denver trip / Mountains zones.
    home_city = models.CharField(max_length=80, blank=True, default="", help_text="e.g. 'Colorado Springs'")
    home_radius_mi = models.PositiveSmallIntegerField(default=35, help_text="Driving miles that count as 'home'")
    zone_alert_floors = models.JSONField(
        default=dict, blank=True,
        help_text='Deal-alert profit floor per zone, e.g. {"home": 75, "denver": 150, "mountains": 200}')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return self.name


class ListingChatMessage(models.Model):
    class Role(models.TextChoices):
        USER = "user", "User"
        ASSISTANT = "assistant", "Assistant"

    listing = models.ForeignKey(GearListing, on_delete=models.CASCADE, related_name="chat_messages")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="gear_chats")
    role = models.CharField(max_length=10, choices=Role.choices)
    content = models.TextField()
    model = models.CharField(max_length=60, blank=True, default="")
    sources = models.JSONField(default=list, blank=True, help_text="Web sources used (search grounding)")
    tokens = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["listing", "user", "created_at"])]


# ─── Tracked items (the products we build price history around) ───────────────

class TrackedItem(models.Model):
    """
    A product family we deliberately track, e.g. "Nordica Enforcer 100".
    Membership is computed: every CatalogItem whose brand matches and whose model
    contains one of `keywords` (and none of `exclude_keywords`) belongs to it, so
    name variants, model years and duplicate catalog rows all roll up here.
    """
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=20, choices=Category.choices)
    brand = models.CharField(max_length=80)
    keywords = models.JSONField(default=list, blank=True,
                                help_text='Model name fragments, any of which match, e.g. ["enforcer 100"]')
    exclude_keywords = models.JSONField(default=list, blank=True, help_text='e.g. ["free", "w"]')
    msrp = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    notes = models.TextField(blank=True, default="")
    active = models.BooleanField(default=True)
    sort = models.PositiveSmallIntegerField(default=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["category", "sort", "brand", "name"]
        unique_together = [("category", "name")]

    def __str__(self):
        return self.name
