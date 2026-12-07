"""
Seed the starter list of ~50 tracked products (idempotent; edits in the UI win).

    python manage.py seed_tracked
"""
from django.core.management.base import BaseCommand

from apps.gear.models import TrackedItem

# (category, brand, name, keywords, exclude_keywords)
STARTER = [
    # ── Skis ──
    ("ski", "Blizzard", "Blizzard Rustler 9", ["rustler 9"], []),
    ("ski", "Blizzard", "Blizzard Rustler 10", ["rustler 10"], []),
    ("ski", "Blizzard", "Blizzard Rustler 11", ["rustler 11"], []),
    ("ski", "Blizzard", "Blizzard Sheeva 10", ["sheeva 10"], []),
    ("ski", "Blizzard", "Blizzard Brahma", ["brahma"], []),
    ("ski", "Blizzard", "Blizzard Bonafide", ["bonafide"], []),
    ("ski", "Nordica", "Nordica Enforcer 94/99", ["enforcer 94", "enforcer 99"], []),
    ("ski", "Nordica", "Nordica Enforcer 100", ["enforcer 100"], []),
    ("ski", "Nordica", "Nordica Enforcer 104", ["enforcer 104"], []),
    ("ski", "Nordica", "Nordica Santa Ana", ["santa ana"], []),
    ("ski", "Salomon", "Salomon QST 98/99", ["qst 98", "qst 99"], ["lux", "stella"]),
    ("ski", "Salomon", "Salomon QST 106", ["qst 106"], []),
    ("ski", "Volkl", "Volkl Mantra", ["mantra"], []),
    ("ski", "Volkl", "Volkl Kendo", ["kendo"], []),
    ("ski", "Volkl", "Volkl Revolt", ["revolt"], []),
    ("ski", "Volkl", "Volkl Kenja", ["kenja"], []),
    ("ski", "Volkl", "Volkl Secret", ["secret"], []),
    ("ski", "Atomic", "Atomic Bent / Bent Chetler", ["bent"], []),
    ("ski", "Atomic", "Atomic Maverick / Maven", ["maverick", "maven"], []),
    ("ski", "Black Crows", "Black Crows Atris", ["atris"], []),
    ("ski", "Black Crows", "Black Crows Camox", ["camox"], []),
    ("ski", "Armada", "Armada ARV", ["arv"], []),
    ("ski", "K2", "K2 Mindbender", ["mindbender"], []),
    ("ski", "Line", "Line Sick Day", ["sick day"], []),
    ("ski", "Head", "Head Kore", ["kore"], []),
    ("ski", "Elan", "Elan Ripstick", ["ripstick"], []),
    ("ski", "Rossignol", "Rossignol Sender / Black Ops", ["sender", "black ops"], []),
    ("ski", "Icelantic", "Icelantic Nomad", ["nomad"], []),
    ("ski", "Atomic", "Atomic Backland (ski)", ["backland"], []),
    # ── Ski boots ──
    ("ski_boot", "Atomic", "Atomic Hawx Ultra", ["hawx ultra"], []),
    ("ski_boot", "Atomic", "Atomic Hawx Prime", ["hawx prime"], []),
    ("ski_boot", "Atomic", "Atomic Hawx Magna", ["hawx magna"], []),
    ("ski_boot", "Salomon", "Salomon S/Pro", ["s pro"], []),
    ("ski_boot", "Salomon", "Salomon Shift Pro", ["shift pro"], []),
    ("ski_boot", "Salomon", "Salomon S/Lab (MTN / Shift)", ["s lab"], []),
    ("ski_boot", "Tecnica", "Tecnica Mach1", ["mach1", "mach 1"], []),
    ("ski_boot", "Tecnica", "Tecnica Cochise", ["cochise"], []),
    ("ski_boot", "Lange", "Lange RX", ["rx"], []),
    ("ski_boot", "Lange", "Lange XT / XT3", ["xt"], []),
    ("ski_boot", "Nordica", "Nordica Speedmachine", ["speedmachine", "speed machine"], []),
    ("ski_boot", "Dalbello", "Dalbello Panterra", ["panterra"], []),
    ("ski_boot", "Scarpa", "Scarpa Maestrale", ["maestrale"], []),
    # ── Snowboards ──
    ("snowboard", "Burton", "Burton Custom", ["custom"], []),
    ("snowboard", "Burton", "Burton Hometown Hero", ["hometown hero"], []),
    ("snowboard", "Burton", "Burton Flight Attendant", ["flight attendant"], []),
    ("snowboard", "Never Summer", "Never Summer Proto", ["proto"], []),
    ("snowboard", "Lib Tech", "Lib Tech T.Rice Pro", ["t rice pro", "trice pro"], []),
    ("snowboard", "Lib Tech", "Lib Tech Skunk Ape", ["skunk ape"], []),
    ("snowboard", "Jones", "Jones Mountain Twin", ["mountain twin"], []),
    ("snowboard", "Jones", "Jones Flagship", ["flagship"], []),
]


class Command(BaseCommand):
    help = "Seed the starter tracked-items list"

    def handle(self, *args, **opts):
        created = 0
        for sort, (cat, brand, name, kws, excl) in enumerate(STARTER):
            _, was_created = TrackedItem.objects.get_or_create(
                category=cat, name=name,
                defaults={"brand": brand, "keywords": kws, "exclude_keywords": excl, "sort": sort},
            )
            created += was_created
        self.stdout.write(self.style.SUCCESS(f"{created} tracked items created ({len(STARTER)} in starter list)"))
