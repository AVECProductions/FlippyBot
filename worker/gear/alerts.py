"""
Phone alerts for hot deals via ntfy (https://ntfy.sh) — free, no account.

Config (worker/.env):
    NTFY_TOPIC=flippy-<long random>     # acts as the password; keep it secret
    NTFY_SERVER=https://ntfy.sh         # optional (self-hosted server)

A listing alerts once when it first matches an enabled AlertRule OR fits an active
RiderProfile (with alert_on_fit) at that profile's profit floor, and again only if
its estimated profit later rises by REALERT_PROFIT_GAIN (e.g. after a price drop).
"""
from __future__ import annotations

import logging
import os
from decimal import Decimal
from typing import Callable, List, Optional

import httpx
from django.utils import timezone

from apps.gear.fit import is_alertable_fit, required_confidence, zone_floor
from apps.gear.geo import ZONE_LABELS
from apps.gear.models import AlertRule, GearListing, PipelineEvent, RiderProfile

from .db import retry_on_locked

log = logging.getLogger("flippy.alerts")

REALERT_PROFIT_GAIN = Decimal("50")
URGENT_PROFIT = Decimal("300")
CATEGORY_TAGS = {"ski": "ski", "ski_boot": "boot", "snowboard": "snowboarder", "bundle": "package"}


def matching_rules(listing: GearListing, rules: List[AlertRule],
                   zone_floors: Optional[dict] = None) -> List[AlertRule]:
    """zone_floors (from the home profile) override a rule's min_profit for that listing's zone."""
    if listing.est_profit is None or listing.confidence is None or not listing.is_live:
        return []
    if listing.user_action in ("dismissed", "passed", "bought"):
        return []
    out = []
    for r in rules:
        if not r.enabled:
            continue
        if r.category and r.category != listing.category:
            continue
        floor = zone_floor(zone_floors, listing.zone, r.min_profit)
        if (listing.est_profit < floor
                or listing.confidence < required_confidence(listing.est_profit, r.min_confidence)):
            continue
        if r.max_distance_mi and listing.distance_mi is not None and listing.distance_mi > r.max_distance_mi:
            continue
        out.append(r)
    return out


def should_alert(listing: GearListing) -> bool:
    """First alert, or profit rose meaningfully since the last one."""
    if listing.alerted_at is None:
        return True
    return (listing.alerted_profit is not None and listing.est_profit is not None
            and listing.est_profit - listing.alerted_profit >= REALERT_PROFIT_GAIN)


def _money(v) -> str:
    return "?" if v is None else f"${Decimal(v):,.0f}"


def matching_fits(listing: GearListing, profiles: List[RiderProfile]) -> List[dict]:
    if not listing.is_live or listing.user_action in ("dismissed", "passed", "bought"):
        return []
    return [f for f in (is_alertable_fit(listing, p) for p in profiles) if f]


def _signed(v) -> str:
    if v is None:
        return "?"
    v = Decimal(v)
    return f"{'+' if v >= 0 else '−'}${abs(v):,.0f}"


def build_message(listing: GearListing, realert: bool = False, fit: Optional[dict] = None) -> dict:
    product = str(listing.catalog_item) if listing.catalog_item_id else listing.title
    size = f"{listing.size_cm}cm" if listing.size_cm else (f"mondo {listing.boot_mondo:g}" if listing.boot_mondo else "")
    prefix = ("Price drop! " if realert else "") + (f"Fits {fit['profile']}! " if fit else "")
    title = f"{prefix}{_signed(listing.est_profit)} · {product} {size}".strip()

    reasoning = ((listing.valuation or {}).get("llm") or {}).get("reasoning", "")
    where = listing.city_text or "?"
    if listing.zone in ("home", "denver", "mountains"):
        where = f"{ZONE_LABELS[listing.zone]} · {where}"
    if listing.distance_mi is not None:
        where += f" ({listing.distance_mi:.0f} mi)"
    lines = [
        f"{_money(listing.asking_price)} asking → ~{_money(listing.est_resale_value)} resale",
        f"{listing.confidence}% conf · cond {listing.condition_grade or '?'} · {where}",
    ]
    if fit:
        lines.append("✓ " + "; ".join(fit["reasons"][:2]))
    if reasoning:
        lines.append(reasoning[:280])

    photo = (listing.photos or [None])[0] or listing.thumb_url or None
    msg = {
        "title": title[:250],
        "message": "\n".join(lines),
        "click": listing.url,
        "priority": 5 if (listing.est_profit or 0) >= URGENT_PROFIT else 4,
        "tags": [CATEGORY_TAGS.get(listing.category, "moneybag"), "dart" if fit else "moneybag"],
        "actions": [{"action": "view", "label": "Open listing", "url": listing.url, "clear": True}],
    }
    if photo:
        msg["attach"] = photo
        msg["filename"] = "listing.jpg"
    return msg


class NtfySender:
    def __init__(self, topic: Optional[str] = None, server: Optional[str] = None, timeout: float = 15.0):
        self.topic = topic or os.getenv("NTFY_TOPIC", "")
        self.server = (server or os.getenv("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.topic)

    def send(self, msg: dict) -> None:
        r = httpx.post(self.server, json={"topic": self.topic, **msg}, timeout=self.timeout)
        r.raise_for_status()


def maybe_alert(listing: GearListing, sender: Optional[NtfySender] = None,
                rules: Optional[List[AlertRule]] = None,
                profiles: Optional[List[RiderProfile]] = None) -> bool:
    """Send an alert for this (just-judged) listing if it qualifies. Never raises."""
    try:
        sender = sender or NtfySender()
        if not sender.configured:
            return False
        rules = rules if rules is not None else list(AlertRule.objects.filter(enabled=True))
        if profiles is None:
            profiles = list(RiderProfile.objects.filter(is_active=True))
        home = next((p for p in profiles if p.home_city), None)
        floors = home.zone_alert_floors if home else None
        matched = [r for r in matching_rules(listing, rules, floors) if "ntfy" in (r.channels or [])]
        fits = matching_fits(listing, profiles)
        if not (matched or fits) or not should_alert(listing):
            return False

        realert = listing.alerted_at is not None
        msg = build_message(listing, realert=realert, fit=fits[0] if fits else None)
        sender.send(msg)
        _record_alert(listing, msg, [r.name for r in matched] + [f"fit:{f['profile']}" for f in fits])
        log.info(f"ALERT sent: {msg['title']}")
        return True
    except Exception as e:
        log.warning(f"alert failed for {listing.fb_item_id}: {e}")
        try:
            PipelineEvent.objects.create(listing=listing, service="alerts", event="alert_error", error=str(e)[:2000])
        except Exception:
            pass
        return False


@retry_on_locked
def _record_alert(listing: GearListing, msg: dict, rule_names: List[str]) -> None:
    listing.alerted_at = timezone.now()
    listing.alerted_profit = listing.est_profit
    listing.save(update_fields=["alerted_at", "alerted_profit"])
    PipelineEvent.objects.create(listing=listing, service="alerts", event="alert",
                                 detail={"title": msg["title"], "rules": rule_names, "channel": "ntfy"})
