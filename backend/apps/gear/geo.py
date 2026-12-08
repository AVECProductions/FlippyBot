"""
Where a listing is relative to home, using a static Colorado city table (no API calls).

Zones (from the active rider profile's home city):
    home       within home_radius_mi driving miles of home: easy pickup
    denver     rest of the Front Range north of ~Larkspur: grab it on a Denver trip
    mountains  west of the foothills (Summit, Vail, Salida…): grab it on a ski day
    other      everything else we can place (Pueblo, Cañon City, Fort Morgan…)
    ship       shipping-only listings
    ""         city unknown

Pickup cost is zone-aware: home/other = round trip from home; denver = only the extra
miles off the home→Denver drive; mountains = round trip from the nearest ski town.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Optional

# Approximate city centers. Add towns as they show up in listings.
CITY_COORDS = {
    # Denver metro + north Front Range
    "denver": (39.739, -104.990), "aurora": (39.729, -104.832), "lakewood": (39.705, -105.081),
    "arvada": (39.803, -105.087), "westminster": (39.837, -105.037), "thornton": (39.868, -104.972),
    "northglenn": (39.886, -104.987), "broomfield": (39.921, -105.087), "commerce city": (39.808, -104.934),
    "brighton": (39.985, -104.820), "englewood": (39.648, -104.988), "littleton": (39.613, -105.017),
    "centennial": (39.579, -104.877), "highlands ranch": (39.554, -104.969), "parker": (39.519, -104.761),
    "castle rock": (39.372, -104.856), "lone tree": (39.537, -104.897), "greenwood village": (39.617, -104.951),
    "wheat ridge": (39.766, -105.077), "golden": (39.756, -105.221), "evergreen": (39.633, -105.317),
    "conifer": (39.522, -105.305), "morrison": (39.654, -105.191), "erie": (40.050, -105.050),
    "lafayette": (39.994, -105.090), "louisville": (39.978, -105.132), "superior": (39.953, -105.169),
    "boulder": (40.015, -105.270), "longmont": (40.167, -105.102), "niwot": (40.104, -105.171),
    "lyons": (40.225, -105.271), "berthoud": (40.308, -105.081),
    "loveland": (40.398, -105.075), "fort collins": (40.585, -105.084), "windsor": (40.478, -104.901),
    "greeley": (40.423, -104.709), "johnstown": (40.337, -104.912), "edgewater": (39.753, -105.064),
    "wellington": (40.704, -105.009), "dacono": (40.085, -104.940), "firestone": (40.113, -104.937),
    "frederick": (40.099, -104.937), "ault": (40.583, -104.732), "eaton": (40.530, -104.711),
    "franktown": (39.390, -104.751), "foxfield": (39.588, -104.787), "mead": (40.233, -104.999),
    "fort lupton": (40.085, -104.813), "timnath": (40.529, -104.985), "castle pines": (39.458, -104.896),
    "elizabeth": (39.360, -104.597), "larkspur": (39.229, -104.886), "pine": (39.447, -105.329),
    # Colorado Springs area + south
    "colorado springs": (38.834, -104.821), "monument": (39.092, -104.873), "fountain": (38.682, -104.701),
    "manitou springs": (38.860, -104.917), "woodland park": (38.994, -105.057), "palmer lake": (39.122, -104.917),
    "united states air force academy": (38.998, -104.861), "security-widefield": (38.746, -104.714),
    "peyton": (38.949, -104.483), "falcon": (38.933, -104.608), "black forest": (39.013, -104.700),
    "cascade": (38.896, -104.973), "divide": (38.943, -105.161), "elbert": (39.219, -104.538),
    "pueblo": (38.254, -104.609), "canon city": (38.441, -105.242), "florence": (38.390, -105.119),
    "trinidad": (37.170, -104.501), "fort morgan": (40.250, -103.800),
    # Mountains
    "nederland": (39.961, -105.511), "estes park": (40.377, -105.521), "idaho springs": (39.742, -105.514),
    "georgetown": (39.706, -105.697), "winter park": (39.892, -105.763), "fraser": (39.945, -105.817),
    "tabernash": (39.991, -105.849), "granby": (40.086, -105.940), "grand lake": (40.252, -105.823),
    "hot sulphur springs": (40.073, -106.103), "kremmling": (40.059, -106.389), "bailey": (39.406, -105.474),
    "silverthorne": (39.632, -106.071), "dillon": (39.630, -106.044), "frisco": (39.574, -106.097),
    "breckenridge": (39.482, -106.038), "keystone": (39.605, -105.954), "copper mountain": (39.502, -106.151),
    "fairplay": (39.224, -105.999), "leadville": (39.251, -106.292), "vail": (39.640, -106.374),
    "minturn": (39.586, -106.431), "avon": (39.631, -106.522), "edwards": (39.645, -106.594),
    "eagle": (39.655, -106.829), "glenwood springs": (39.551, -107.325), "carbondale": (39.402, -107.211),
    "aspen": (39.191, -106.818), "steamboat springs": (40.485, -106.832), "buena vista": (38.842, -106.131),
    "salida": (38.535, -105.999), "poncha springs": (38.513, -106.077), "cotopaxi": (38.374, -105.692),
    "crested butte": (38.870, -106.988), "gunnison": (38.545, -106.925), "telluride": (37.938, -107.812),
    "durango": (37.275, -107.880), "alamosa": (37.470, -105.870),
}
ALIASES = {"cañon city": "canon city", "usaf academy": "united states air force academy",
           "steamboat": "steamboat springs", "crested butte south": "crested butte"}

# Where you'd already be on a ski day; mountain pickups are costed from the nearest one.
SKI_HUBS = ["frisco", "breckenridge", "vail", "winter park", "steamboat springs", "aspen",
            "buena vista", "crested butte", "telluride", "idaho springs"]

ROAD_FACTOR = 1.3            # straight-line → driving distance
DEFAULT_HOME_RADIUS_MI = 35
MOUNTAIN_LON = -105.45       # west of this = mountains
DENVER_MIN_LAT = 39.2        # north of this (and east of the mountains) = Denver-trip territory
TRIP_MIN_MI = 10.0           # even "on the way" pickups mean some driving around town

ZONES = ("home", "denver", "mountains", "other", "ship")
ZONE_LABELS = {"home": "Home", "denver": "Denver trip", "mountains": "Mountains",
               "other": "Further out", "ship": "Ships", "": "Unknown"}
DEFAULT_ZONE_FLOORS = {"home": 75, "denver": 150, "mountains": 200}


def _haversine_mi(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def _drive(a, b) -> float:
    return _haversine_mi(a, b) * ROAD_FACTOR


def city_key(city_text: str) -> str:
    """'Fort Collins, CO' → 'fort collins'"""
    c = re.sub(r"\s+", " ", (city_text or "").split(",")[0].strip().lower())
    return ALIASES.get(c, c)


def coords_for(city_text: str) -> Optional[tuple]:
    return CITY_COORDS.get(city_key(city_text))


def is_shipping_only(city_text: str) -> bool:
    return "ships to you" in (city_text or "").lower()


def driving_miles(city_text: str, home: tuple) -> Optional[float]:
    """Approximate one-way driving miles, or None if the city is unknown."""
    coords = coords_for(city_text)
    if not coords:
        return None
    return round(_drive(home, coords), 1)


@dataclass(frozen=True)
class Home:
    coords: tuple
    radius_mi: float = DEFAULT_HOME_RADIUS_MI
    city: str = ""


def home_base() -> Home:
    """Home from the first active rider profile with a known home city, else PipelineSettings."""
    from .models import PipelineSettings, RiderProfile
    for p in RiderProfile.objects.filter(is_active=True).exclude(home_city="").order_by("id"):
        c = coords_for(p.home_city)
        if c:
            return Home(c, float(p.home_radius_mi or DEFAULT_HOME_RADIUS_MI), p.home_city)
    s = PipelineSettings.get()
    return Home((s.home_lat, s.home_lon), DEFAULT_HOME_RADIUS_MI, "")


def zone_for(city_text: str, home: Home) -> str:
    if is_shipping_only(city_text):
        return "ship"
    c = coords_for(city_text)
    if not c:
        return ""
    if _drive(home.coords, c) <= home.radius_mi:
        return "home"
    if c[1] < MOUNTAIN_LON:
        return "mountains"
    if c[0] >= DENVER_MIN_LAT:
        return "denver"
    return "other"


def pickup_miles(city_text: str, zone: str, home: Home) -> Optional[float]:
    """One-way-equivalent miles to charge for pickup (profit math doubles it)."""
    c = coords_for(city_text)
    if zone == "ship":
        return 0.0
    if not c:
        return None
    if zone == "denver":
        denver = CITY_COORDS["denver"]
        detour = _drive(home.coords, c) + _drive(c, denver) - _drive(home.coords, denver)
        return round(max(detour / 2, TRIP_MIN_MI), 1)
    if zone == "mountains":
        return round(max(min(_drive(c, CITY_COORDS[h]) for h in SKI_HUBS), TRIP_MIN_MI), 1)
    return round(_drive(home.coords, c), 1)


PICKUP_NOTES = {"home": "from home", "denver": "extra on a Denver trip",
                "mountains": "from the nearest ski town", "other": "from home"}


def locate(listing, home: Optional[Home] = None) -> Optional[float]:
    """Set listing.distance_mi (from home) and listing.zone. Returns pickup miles for profit math."""
    home = home or home_base()
    zone = zone_for(listing.city_text, home)
    listing.zone = zone
    listing.distance_mi = None if zone == "ship" else driving_miles(listing.city_text, home.coords)
    return pickup_miles(listing.city_text, zone, home)


def reprice(listing, pickup_mi: Optional[float], cost_per_mile: float) -> bool:
    """Recompute profit for a judged listing after its pickup distance changed. No LLM calls."""
    v = dict(listing.valuation or {})
    resale, asking = v.get("resale"), v.get("asking")
    if resale is None or asking is None:
        return False
    miles = pickup_mi if pickup_mi is not None else 30.0
    cost = 0.0 if listing.zone == "ship" else miles * 2 * cost_per_mile
    profit = round(resale - asking - cost - (v.get("sell_friction") or 0), 2)
    v.update(pickup_miles=miles, pickup_cost=round(cost, 2), pickup_note=PICKUP_NOTES.get(listing.zone, ""))
    listing.valuation = v
    listing.est_profit = Decimal(str(profit))
    listing.deal_score = round(profit * (listing.confidence or 0) / 100, 2)
    return True


def rezone_all(listings: Optional[Iterable] = None) -> dict:
    """Recompute zone/distance (and profit for judged listings) after home changes."""
    from .models import GearListing, PipelineSettings
    home = home_base()
    cpm = float(PipelineSettings.get().pickup_cost_per_mile)
    rows = list(listings if listings is not None else GearListing.objects.all())
    repriced = 0
    for l in rows:
        miles = locate(l, home)
        if l.est_profit is not None and reprice(l, miles, cpm):
            repriced += 1
    GearListing.objects.bulk_update(
        rows, ["zone", "distance_mi", "est_profit", "deal_score", "valuation"], batch_size=500)
    return {"listings": len(rows), "repriced": repriced, "home": home.city or "settings"}
