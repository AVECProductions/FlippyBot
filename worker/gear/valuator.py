"""
Valuator — is it a good deal?

identified → judged
Local comps first; Flash valuation only when we have < LOCAL_ONLY_MIN_COMPS comps.
Profit / confidence / deal score are computed deterministically in scoring.py.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.gear.models import GearListing, PipelineSettings, Stage

from . import queue
from .alerts import maybe_alert
from .db import retry_on_locked
from .llm import LLMUnavailable
from .geo import PICKUP_NOTES, is_shipping_only, locate
from .prompts import VALUE_SYSTEM, Valuation, value_prompt
from .scoring import LOCAL_ONLY_MIN_COMPS, DealInputs, comps_stats, compute_deal, size_window
from .service import ServiceLoop

COMPS_LOOKBACK = timedelta(days=150)


def local_comps(listing: GearListing) -> dict:
    if not listing.catalog_item_id:
        return {"n": 0}
    qs = (GearListing.objects
          .filter(catalog_item_id=listing.catalog_item_id, first_seen_at__gte=timezone.now() - COMPS_LOOKBACK,
                  asking_price__gt=0)
          .exclude(pk=listing.pk)
          .exclude(category="bundle")
          .filter(**size_window(listing.category, listing.size_cm,
                                float(listing.boot_mondo) if listing.boot_mondo else None)))
    # Multi-item listings' card price belongs to some other item: not a comp.
    return comps_stats([float(p) for p, ident in qs.values_list("asking_price", "identification")
                        if not ((ident or {}).get("identify") or {}).get("priced_separately")])


def item_asking_price(listing: GearListing, ident: dict) -> tuple:
    """What the identified item actually costs. In a multi-item listing with separate prices
    ("Excavator $300, Alchemist $350") the card price belongs to some other item, so use the
    seller's stated price for the item we identified."""
    card = float(listing.asking_price) if listing.asking_price is not None else None
    stated = ident.get("item_asking_usd")
    if ident.get("priced_separately") and stated and stated > 0:
        return float(stated), "item_price_in_description"
    return card, "listing_price"


def value_listing(listing: GearListing, llm, settings: PipelineSettings, service: str = "valuator"):
    ident = (listing.identification or {}).get("identify", {})
    local = local_comps(listing)
    asking, asking_source = item_asking_price(listing, ident)

    val, res = None, None
    if local.get("n", 0) < LOCAL_ONLY_MIN_COMPS:
        res = llm.generate(
            model=settings.llm_model, schema=Valuation, system=VALUE_SYSTEM, fallbacks=settings.fallbacks(),
            prompt=value_prompt(ident=ident, title=listing.title,
                                asking=f"${asking:.0f}" if asking is not None else "?", local_comps=local),
        )
        val = res.parsed

    pickup_mi = locate(listing)  # zone-aware: Denver = detour off the home→Denver drive, etc.
    deal = compute_deal(DealInputs(
        asking=asking,
        llm_resale=float(val.resale_value_usd) if val else None,
        llm_confidence=val.confidence if val else None,
        local=local,
        id_confidence=listing.id_confidence or 0,
        distance_mi=pickup_mi,
        cost_per_mile=float(settings.pickup_cost_per_mile),
        shipping_only=is_shipping_only(listing.city_text),
        multi_item=bool(ident.get("is_multi_item")) or listing.category == "bundle",
        priced_separately=bool(ident.get("priced_separately")),
        red_flags=ident.get("red_flags") or [],
        condition_grade=listing.condition_grade or "?",
    ))
    _save_valuation(listing, deal, val, res, service, asking_source)
    return deal


@retry_on_locked
def _save_valuation(listing, deal, val, res, service, asking_source="listing_price"):
    with transaction.atomic():
        listing.est_resale_value = Decimal(str(deal.resale)) if deal.resale is not None else None
        listing.est_profit = Decimal(str(deal.profit)) if deal.profit is not None else None
        listing.confidence = deal.confidence
        listing.deal_score = deal.deal_score
        listing.valuation = {
            **deal.breakdown,
            "llm": val.model_dump() if val else None,
            "pickup_note": PICKUP_NOTES.get(listing.zone, ""),
            "asking_source": asking_source,
            "valued_at": timezone.now().isoformat(),
        }
        queue.advance(
            listing, Stage.JUDGED, service,
            fields=["est_resale_value", "est_profit", "confidence", "deal_score", "valuation", "zone", "distance_mi"],
            detail={"profit": deal.profit, "confidence": deal.confidence, "score": deal.deal_score,
                    "source": deal.breakdown["resale_source"], "model": (res.served_model or res.model) if res else None},
            tokens=res.tokens if res else 0, cost_usd=res.cost_usd if res else 0,
            duration_ms=res.duration_ms if res else 0,
        )


class ValuatorService(ServiceLoop):
    name = "valuator"
    enabled_field = "valuator_enabled"
    idle_sleep_s = 5.0

    def __init__(self, stop_event, llm=None):
        super().__init__(stop_event)
        self.llm = llm

    def setup(self):
        if self.llm is None:
            from .llm import GeminiLLM
            self.llm = GeminiLLM()

    def tick(self, settings: PipelineSettings) -> bool:
        claimed = queue.claim(Stage.IDENTIFIED, self.name, limit=1)
        if not claimed:
            self.set_state("idle", "nothing to value")
            return False
        listing = claimed[0]
        self.set_state("valuing", listing.title[:80])
        self.heartbeat(force=True)
        try:
            deal = value_listing(listing, self.llm, settings, service=self.name)
        except LLMUnavailable as e:
            queue.release([listing])
            return self.provider_down(e)
        except Exception as e:
            queue.fail(listing, self.name, f"{type(e).__name__}: {e}")
            self.log.warning(f"valuation failed for {listing.fb_item_id}: {e}")
            return True
        self.processed_total += 1
        maybe_alert(listing)
        profit = f"${deal.profit:+.0f}" if deal.profit is not None else "n/a"
        self.log.info(f"judged {listing}: resale ${deal.resale or 0:.0f}, profit {profit}, "
                      f"conf {deal.confidence}, score {deal.deal_score}")
        return True
