"""
Postgres-as-queue helpers.

Claiming is a short transaction (SELECT … FOR UPDATE SKIP LOCKED, then mark
claimed_by/claimed_at) so no transaction is held open during slow work like
page fetches or LLM calls. Claims older than `stale_after` are considered
abandoned (crashed worker) and can be re-claimed.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from datetime import timedelta
from typing import Iterable, List

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.gear.models import GearListing, PipelineEvent, Stage

from .db import retry_on_locked

DEFAULT_STALE_AFTER = timedelta(minutes=10)
MAX_ERRORS = 3


@retry_on_locked
def claim(stage: str, service: str, limit: int = 1,
          stale_after: timedelta = DEFAULT_STALE_AFTER) -> List[GearListing]:
    now = timezone.now()
    with transaction.atomic():
        qs = (
            GearListing.objects.select_for_update(skip_locked=True)
            .filter(stage=stage)
            .filter(Q(claimed_at__isnull=True) | Q(claimed_at__lt=now - stale_after))
            .order_by("-priority", "first_seen_at")[:limit]
        )
        rows = list(qs)
        if rows:
            GearListing.objects.filter(pk__in=[r.pk for r in rows]).update(
                claimed_by=service, claimed_at=now,
            )
    for r in rows:
        r.claimed_by, r.claimed_at = service, now
    return rows


@retry_on_locked
def advance(listing: GearListing, to_stage: str, service: str, *,
            fields: Iterable[str] = (), detail: dict | None = None,
            tokens: int = 0, cost_usd=0, duration_ms: int = 0) -> None:
    """Move a claimed listing to its next stage, saving `fields` plus queue state."""
    from_stage = listing.stage
    listing.stage = to_stage
    listing.stage_changed_at = timezone.now()
    listing.claimed_by = ""
    listing.claimed_at = None
    listing.save(update_fields=list(fields) + ["stage", "stage_changed_at", "claimed_by", "claimed_at"])
    PipelineEvent.objects.create(
        listing=listing, service=service, event="advance",
        stage_from=from_stage, stage_to=to_stage, detail=detail or {},
        tokens=tokens, cost_usd=cost_usd, duration_ms=duration_ms,
    )




@retry_on_locked
def release(listings: Iterable[GearListing]) -> None:
    """Give claims back without counting an error (e.g. the LLM provider is down)."""
    ids = [l.pk for l in listings]
    GearListing.objects.filter(pk__in=ids).update(claimed_by="", claimed_at=None)
    for l in listings:
        l.claimed_by, l.claimed_at = "", None


def fail(listing: GearListing, service: str, error: str, max_errors: int = MAX_ERRORS) -> None:
    """Release a claim after an error; mark FAILED once it has failed too many times."""
    from_stage = listing.stage
    listing.error_count += 1
    listing.last_error = error[:2000]
    listing.claimed_by = ""
    listing.claimed_at = None
    if listing.error_count >= max_errors:
        listing.stage = Stage.FAILED
        listing.stage_changed_at = timezone.now()
    _save_failure(listing, service, from_stage, error)


@retry_on_locked
def _save_failure(listing: GearListing, service: str, from_stage: str, error: str) -> None:
    with transaction.atomic():
        listing.save(update_fields=["error_count", "last_error", "claimed_by", "claimed_at",
                                    "stage", "stage_changed_at"])
        PipelineEvent.objects.create(
            listing=listing, service=service, event="error",
            stage_from=from_stage, stage_to=listing.stage, error=error[:2000],
        )


@contextmanager
def timed():
    """with timed() as t: ...; t.ms"""
    class _T:
        ms = 0
    t = _T()
    start = time.perf_counter()
    try:
        yield t
    finally:
        t.ms = int((time.perf_counter() - start) * 1000)
