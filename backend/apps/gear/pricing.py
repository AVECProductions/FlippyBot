"""
Gemini paid-tier prices ($ per 1M tokens, standard tier) for cost tracking.

Source: https://aistudio.google.com/docs/pricing (checked 2026-12-06).
Note: aliases get silently re-routed by Google (e.g. "gemini-3.5-flash" is served
by gemini-3.6-flash), so always configure real model IDs and record the
response's model_version.
"""
from __future__ import annotations

import datetime
from typing import Optional, Tuple

PRICE_INCREASE_DATE = datetime.date(2027, 1, 1)

# model id prefix → ((input, output) now, (input, output) from PRICE_INCREASE_DATE or None)
PRICES = {
    "gemini-3.8-flash": ((0.75, 3.75), (1.50, 7.50)),
    "gemini-3.6-flash": ((0.75, 3.75), (1.50, 7.50)),
    "gemini-3.5-flash-lite": ((0.30, 2.50), None),
    "gemini-3.1-flash-lite": ((0.25, 1.50), None),
    "gemini-3-flash-preview": ((0.50, 3.00), None),
    "gemini-2.5-flash-lite": ((0.10, 0.40), None),
    "gemini-3.1-pro": ((2.00, 12.00), None),
}
# Known silent re-routes (requested → actually served)
ALIASES = {"gemini-3.5-flash": "gemini-3.6-flash", "gemini-2.5-flash": "gemini-3.5-flash-lite"}
DEFAULT = ((0.75, 3.75), (1.50, 7.50))  # assume Flash pricing when unknown


def price_for(model: str, today: Optional[datetime.date] = None) -> Tuple[float, float]:
    model = ALIASES.get(model, model)
    today = today or datetime.date.today()
    entry = DEFAULT
    for prefix in sorted(PRICES, key=len, reverse=True):
        if model.startswith(prefix):
            entry = PRICES[prefix]
            break
    now, later = entry
    return later if (later and today >= PRICE_INCREASE_DATE) else now


def cost_usd(model: str, tokens_in: int, tokens_out: int, today: Optional[datetime.date] = None) -> float:
    pin, pout = price_for(model, today)
    return round(tokens_in / 1e6 * pin + tokens_out / 1e6 * pout, 6)
