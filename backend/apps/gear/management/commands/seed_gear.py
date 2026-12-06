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

# Front Range + I-70 corridor. FB slugs for the big metros are stable words;
# smaller mountain towns often use numeric IDs — verify in a browser and add
# them via Django admin (MarketLocation) once confirmed.
LOCATIONS = [
    ("Denver", "denver", 39.7392, -104.9903),
    ("Boulder", "boulder", 40.0150, -105.2705),
    ("Fort Collins", "fortcollins", 40.5853, -105.0844),
    ("Colorado Springs", "coloradosprings", 38.8339, -104.8214),
]

# (name, query, category, min_price, max_price, interval_minutes)
SEARCHES = [
    ("Skis", "skis", Category.SKI, 40, 1500, 4),
    ("Ski boots", "ski boots", Category.SKI_BOOT, 30, 800, 6),
    ("Snowboard", "snowboard", Category.SNOWBOARD, 40, 1200, 6),
]


class Command(BaseCommand):
    help = "Seed FLIPPY v2 locations, searches, and default alert rule"

    def add_arguments(self, parser):
        parser.add_argument("--reset-schedule", action="store_true",
                            help="Make every search target due now")

    def handle(self, *args, **opts):
        PipelineSettings.get()

        locations = []
        for name, slug, lat, lon in LOCATIONS:
            loc, created = MarketLocation.objects.get_or_create(
                fb_slug=slug, defaults={"name": name, "lat": lat, "lon": lon},
            )
            locations.append(loc)
            self.stdout.write(f"{'+' if created else '='} location {name}")

        for name, query, category, lo, hi, interval in SEARCHES:
            search, created = SearchDefinition.objects.get_or_create(
                query=query, category=category,
                defaults={"name": name, "min_price": lo, "max_price": hi, "interval_minutes": interval},
            )
            self.stdout.write(f"{'+' if created else '='} search {name}")
            for loc in locations:
                SearchTarget.objects.get_or_create(search=search, location=loc)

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
