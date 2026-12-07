"""
Identifier — what exactly is this listing?

enriched → identified | skipped (out of scope)
One Flash call per listing with text + up to 3 photos. Matches/creates a CatalogItem.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Callable, List, Optional, Sequence

from django.db import transaction

from apps.gear.models import CatalogItem, GearListing, PipelineSettings, Stage

from . import queue
from .db import retry_on_locked
from .llm import LLMUnavailable
from .llm import download_images
from .prompts import IDENTIFY_SYSTEM, Identification, identify_prompt
from .service import ServiceLoop

MAX_PHOTOS = 3

BRAND_ALIASES = {
    "solomon": "Salomon", "salamon": "Salomon", "rossi": "Rossignol", "völkl": "Volkl", "volkl": "Volkl",
    "black crow": "Black Crows", "blackcrows": "Black Crows", "libtech": "Lib Tech", "lib-tech": "Lib Tech",
    "never summer": "Never Summer", "neversummer": "Never Summer", "k2": "K2", "dps": "DPS", "gnu": "GNU",
    "4frnt": "4FRNT", "j skis": "J Skis",
}


def normalize_brand(brand: str) -> str:
    b = re.sub(r"\s+", " ", (brand or "").strip())
    if not b:
        return ""
    return BRAND_ALIASES.get(b.lower(), b if any(c.isupper() for c in b[1:]) else b.title())


def normalize_model(model: str) -> str:
    return re.sub(r"\s+", " ", (model or "").strip())


def catalog_candidates(category: str, brand: str, limit: int = 40) -> List[dict]:
    if not brand:
        return []
    qs = CatalogItem.objects.filter(brand__iexact=brand)
    if category in ("ski", "ski_boot", "snowboard"):
        qs = qs.filter(category=category)
    return [{"id": c.id, "label": str(c)} for c in qs.order_by("model")[:limit]]


def resolve_catalog_item(ident: Identification, category: str) -> Optional[CatalogItem]:
    brand, model = normalize_brand(ident.brand), normalize_model(ident.model)
    if ident.catalog_match_id:
        ci = CatalogItem.objects.filter(pk=ident.catalog_match_id, brand__iexact=brand).first()
        if ci:
            return ci
    if not brand or not model:
        return None
    ci = CatalogItem.objects.filter(category=category, brand__iexact=brand, model__iexact=model).first()
    if ci:
        changed = []
        if ident.model_year_min and (not ci.year_min or ident.model_year_min < ci.year_min):
            ci.year_min = ident.model_year_min
            changed.append("year_min")
        if ident.model_year_max and (not ci.year_max or ident.model_year_max > ci.year_max):
            ci.year_max = ident.model_year_max
            changed.append("year_max")
        if changed:
            ci.save(update_fields=changed)
        return ci
    return CatalogItem.objects.create(
        category=category, brand=brand, model=model,
        year_min=ident.model_year_min, year_max=ident.model_year_max,
        msrp=Decimal(ident.retail_price_new_usd) if ident.retail_price_new_usd else None,
        needs_review=True,
    )


def identify_listing(listing: GearListing, llm, settings: PipelineSettings,
                     fetch_images: Callable[[Sequence[str]], List[bytes]] = download_images,
                     service: str = "identifier") -> Identification:
    raw = listing.raw_attributes or {}
    triage = (listing.identification or {}).get("triage", {})
    brand_hint = normalize_brand(raw.get("brand_field") or triage.get("brand", ""))
    candidates = catalog_candidates(listing.category or triage.get("category", ""), brand_hint)

    prompt = identify_prompt(
        title=listing.title,
        price=f"${listing.asking_price:.0f}" if listing.asking_price is not None else "?",
        city=listing.city_text, condition=raw.get("condition", ""), description=listing.description,
        page_text=raw.get("page_text", ""), brand_field=raw.get("brand_field", ""), catalog=candidates,
    )
    images = fetch_images(listing.photos[:MAX_PHOTOS + 2]) if listing.photos else []
    res = llm.generate(model=settings.llm_model, schema=Identification, prompt=prompt,
                       system=IDENTIFY_SYSTEM, images=images[:MAX_PHOTOS], fallbacks=settings.fallbacks())
    ident: Identification = res.parsed
    _save_identification(listing, ident, res, service)
    return ident


@retry_on_locked
def _save_identification(listing: GearListing, ident: Identification, res, service: str) -> None:
    with transaction.atomic():
        category = ident.category
        if category == "other":
            listing.category = "other"
            listing.identification = {**(listing.identification or {}), "identify": ident.model_dump()}
            queue.advance(listing, Stage.SKIPPED, service, fields=["category", "identification"],
                          detail={"reason": "out of scope"}, tokens=res.tokens, cost_usd=res.cost_usd,
                          duration_ms=res.duration_ms)
            return

        catalog_category = category if category != "bundle" else _bundle_primary_category(ident)
        listing.catalog_item = resolve_catalog_item(ident, catalog_category)
        listing.category = category
        listing.size_cm = ident.size_cm if ident.size_cm and 60 <= ident.size_cm <= 230 else None
        listing.boot_mondo = Decimal(str(ident.boot_mondo)) if ident.boot_mondo and 15 <= ident.boot_mondo <= 35 else None
        listing.size_text = (ident.size_text or "")[:60]
        listing.condition_grade = ident.condition_grade if ident.condition_grade != "?" else ""
        listing.condition_notes = ident.condition_notes[:2000]
        listing.includes = ident.includes.model_dump()
        listing.id_confidence = max(0, min(100, ident.id_confidence))
        listing.identification = {**(listing.identification or {}), "identify": ident.model_dump(),
                                  "images_sent": res.images_sent}
        queue.advance(
            listing, Stage.IDENTIFIED, service,
            fields=["catalog_item", "category", "size_cm", "boot_mondo", "size_text", "condition_grade",
                    "condition_notes", "includes", "id_confidence", "identification"],
            detail={"catalog_item": str(listing.catalog_item) if listing.catalog_item else None,
                    "id_confidence": listing.id_confidence, "images": res.images_sent, "model": res.served_model or res.model},
            tokens=res.tokens, cost_usd=res.cost_usd, duration_ms=res.duration_ms,
        )


def _bundle_primary_category(ident: Identification) -> str:
    if ident.size_cm and ident.size_cm >= 130 and "board" in (ident.model + ident.size_text).lower():
        return "snowboard"
    if ident.boot_mondo and not ident.size_cm:
        return "ski_boot"
    return "ski"


class IdentifierService(ServiceLoop):
    name = "identifier"
    enabled_field = "identifier_enabled"
    idle_sleep_s = 5.0

    def __init__(self, stop_event, llm=None):
        super().__init__(stop_event)
        self.llm = llm

    def setup(self):
        if self.llm is None:
            from .llm import GeminiLLM
            self.llm = GeminiLLM()

    def tick(self, settings: PipelineSettings) -> bool:
        claimed = queue.claim(Stage.ENRICHED, self.name, limit=1)
        if not claimed:
            self.set_state("idle", "nothing to identify")
            return False
        listing = claimed[0]
        self.set_state("identifying", listing.title[:80])
        self.heartbeat(force=True)
        try:
            ident = identify_listing(listing, self.llm, settings, service=self.name)
        except LLMUnavailable as e:
            queue.release([listing])
            return self.provider_down(e)
        except Exception as e:
            queue.fail(listing, self.name, f"{type(e).__name__}: {e}")
            self.log.warning(f"identify failed for {listing.fb_item_id}: {e}")
            return True
        self.processed_total += 1
        self.log.info(f"identified {listing}: {ident.brand} {ident.model} {ident.size_cm or ident.boot_mondo or ''} "
                      f"[{ident.category}, cond {ident.condition_grade}, conf {ident.id_confidence}]")
        return True
