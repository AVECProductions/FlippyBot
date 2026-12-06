"""
Seed v2 market locations, search definitions, and a default alert rule.

Idempotent: safe to run repeatedly. Existing rows are left as-is
(use --reset-schedule to make every target due immediately).

    python manage.py seed_gear
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.gear.models import (
    AlertRule, Category, MarketLocation, PipelineSettings, SearchDefinition, SearchTarget,
)

# A single Marketplace search already covers most of the Front Range (live test
# 2026-12-06: Denver results spanned Loveland → Colorado Springs → Frisco), so we
# spend the request budget on more queries, not more cities.
# Mountain towns often use numeric slugs — verify in a browser, then add in admin.
LOCATIONS = {
    "denver": ("Denver", 39.7392, -104.9903),
    "coloradosprings": ("Colorado Springs", 38.8339, -104.8214),
}
CORE = ["denver", "coloradosprings"]
DENVER = ["denver"]

# (name, query, category, min_price, max_price, interval_minutes, locations)
SEARCHES = [
    # Core category sweeps — frequent
    ("Skis", "skis", Category.SKI, 40, 1500, 6, CORE),
    ("Ski boots", "ski boots", Category.SKI_BOOT, 30, 800, 8, CORE),
    ("Snowboard", "snowboard", Category.SNOWBOARD, 40, 1200, 8, CORE),
    ("Splitboard", "splitboard", Category.SNOWBOARD, 100, 1500, 30, DENVER),
    ("Touring skis", "touring skis", Category.SKI, 100, 1500, 30, DENVER),
    # Brand sweeps — catch listings with vague titles; less frequent
    ("Volkl", "volkl skis", Category.SKI, 60, 1500, 30, DENVER),
    ("Atomic", "atomic skis", Category.SKI, 60, 1500, 30, DENVER),
    ("Salomon skis", "salomon skis", Category.SKI, 60, 1500, 30, DENVER),
    ("Nordica", "nordica skis", Category.SKI, 60, 1500, 30, DENVER),
    ("Black Crows", "black crows skis", Category.SKI, 100, 1500, 45, DENVER),
    ("DPS", "dps skis", Category.SKI, 100, 1500, 45, DENVER),
    ("Blizzard", "blizzard skis", Category.SKI, 60, 1500, 45, DENVER),
    ("Tecnica boots", "tecnica ski boots", Category.SKI_BOOT, 50, 800, 45, DENVER),
    ("Lange boots", "lange ski boots", Category.SKI_BOOT, 50, 800, 45, DENVER),
    ("Burton", "burton snowboard", Category.SNOWBOARD, 60, 1200, 30, DENVER),
    ("Lib Tech", "lib tech snowboard", Category.SNOWBOARD, 80, 1200, 45, DENVER),
    ("Never Summer", "never summer snowboard", Category.SNOWBOARD, 80, 1200, 45, DENVER),
    ("Jones", "jones snowboard", Category.SNOWBOARD, 80, 1200, 45, DENVER),
]


class Command(BaseCommand):
    help = "Seed FLIPPY v2 locations, searches, and default alert rule"

    def add_arguments(self, parser):
        parser.add_argument("--reset-schedule", action="store_true",
                            help="Make every search target due now")

    def handle(self, *args, **opts):
        PipelineSettings.get()

        locs = {}
        for slug, (name, lat, lon) in LOCATIONS.items():
            loc, created = MarketLocation.objects.get_or_create(
                fb_slug=slug, defaults={"name": name, "lat": lat, "lon": lon},
            )
            locs[slug] = loc
            self.stdout.write(f"{'+' if created else '='} location {name}")

        for name, query, category, lo, hi, interval, slugs in SEARCHES:
            search, created = SearchDefinition.objects.get_or_create(
                query=query, category=category,
                defaults={"name": name, "min_price": lo, "max_price": hi, "interval_minutes": interval},
            )
            self.stdout.write(f"{'+' if created else '='} search {name}")
            for slug in slugs:
                SearchTarget.objects.get_or_create(search=search, location=locs[slug])

        if opts["reset_schedule"]:
            n = SearchTarget.objects.update(next_run_at=timezone.now())
            self.stdout.write(f"reset schedule on {n} targets")

        AlertRule.objects.get_or_create(
            name="Default", defaults={"min_profit": 150, "min_confidence": 60, "channels": ["push", "email"]},
        )
        self.stdout.write(self.style.SUCCESS(
            f"Done: {MarketLocation.objects.count()} locations, "
            f"{SearchDefinition.objects.count()} searches, {SearchTarget.objects.count()} targets"
        ))
