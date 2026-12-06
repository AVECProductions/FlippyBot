"""Approximate pickup distance from home base, using a static Colorado city table (no API calls)."""
from __future__ import annotations

import math
import re
from typing import Optional

# Approximate city centers. Add towns as they show up in listings.
CITY_COORDS = {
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
    "lyons": (40.225, -105.271), "nederland": (39.961, -105.511), "berthoud": (40.308, -105.081),
    "loveland": (40.398, -105.075), "fort collins": (40.585, -105.084), "windsor": (40.478, -104.901),
    "greeley": (40.423, -104.709), "johnstown": (40.337, -104.912), "estes park": (40.377, -105.521),
    "colorado springs": (38.834, -104.821), "monument": (39.092, -104.873), "fountain": (38.682, -104.701),
    "manitou springs": (38.860, -104.917), "woodland park": (38.994, -105.057), "pueblo": (38.254, -104.609),
    "elizabeth": (39.360, -104.597), "idaho springs": (39.742, -105.514), "georgetown": (39.706, -105.697),
    "winter park": (39.892, -105.763), "fraser": (39.945, -105.817), "granby": (40.086, -105.940),
    "silverthorne": (39.632, -106.071), "dillon": (39.630, -106.044), "frisco": (39.574, -106.097),
    "breckenridge": (39.482, -106.038), "keystone": (39.605, -105.954), "copper mountain": (39.502, -106.151),
    "leadville": (39.251, -106.292), "vail": (39.640, -106.374), "avon": (39.631, -106.522),
    "edwards": (39.645, -106.594), "eagle": (39.655, -106.829), "glenwood springs": (39.551, -107.325),
    "carbondale": (39.402, -107.211), "aspen": (39.191, -106.818), "steamboat springs": (40.485, -106.832),
    "buena vista": (38.842, -106.131), "salida": (38.535, -105.999), "kremmling": (40.059, -106.389),
}

DEFAULT_UNKNOWN_MI = 30.0
ROAD_FACTOR = 1.3  # straight-line → driving distance


def _haversine_mi(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def city_key(city_text: str) -> str:
    """'Fort Collins, CO' → 'fort collins'"""
    c = (city_text or "").split(",")[0].strip().lower()
    return re.sub(r"\s+", " ", c)


def is_shipping_only(city_text: str) -> bool:
    return "ships to you" in (city_text or "").lower()


def driving_miles(city_text: str, home: tuple) -> Optional[float]:
    """Approximate one-way driving miles, or None if the city is unknown."""
    coords = CITY_COORDS.get(city_key(city_text))
    if not coords:
        return None
    return round(_haversine_mi(home, coords) * ROAD_FACTOR, 1)
