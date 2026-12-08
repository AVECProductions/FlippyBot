"""v2 Gear API: ranked deals, listing detail, user actions, pipeline stats."""
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .fit import best_fit
from . import geo
from .models import (CatalogItem, GearListing, ListingChatMessage, PipelineEvent, RiderProfile, SearchTarget, TrackedItem,
                     ServiceHeartbeat, Stage)

HEARTBEAT_STALE = timedelta(seconds=45)


class DealSerializer(serializers.ModelSerializer):
    catalog_label = serializers.SerializerMethodField()
    reasoning = serializers.SerializerMethodField()
    red_flags = serializers.SerializerMethodField()
    photo = serializers.SerializerMethodField()
    fit = serializers.SerializerMethodField()

    class Meta:
        model = GearListing
        fields = [
            "id", "fb_item_id", "url", "title", "asking_price", "original_price", "city_text", "distance_mi",
            "category", "catalog_label", "size_cm", "boot_mondo", "size_text", "condition_grade",
            "condition_notes", "includes", "id_confidence", "est_resale_value", "est_profit", "confidence",
            "deal_score", "reasoning", "red_flags", "photo", "first_seen_at", "posted_at", "is_live",
            "user_action", "priority", "fit", "zone",
        ]

    def get_catalog_label(self, obj):
        return str(obj.catalog_item) if obj.catalog_item_id else ""

    def get_reasoning(self, obj):
        llm = (obj.valuation or {}).get("llm") or {}
        return llm.get("reasoning", "")

    def get_red_flags(self, obj):
        return ((obj.identification or {}).get("identify") or {}).get("red_flags", [])

    def get_photo(self, obj):
        return (obj.photos or [None])[0] or obj.thumb_url

    def get_fit(self, obj):
        profiles = self.context.get("profiles") or []
        return best_fit(obj, profiles) if profiles else None


class DealDetailSerializer(DealSerializer):
    class Meta(DealSerializer.Meta):
        fields = DealSerializer.Meta.fields + [
            "description", "photos", "seller", "valuation", "identification", "user_notes", "stage",
            "priority_reason", "price_history",
        ]

    price_history = serializers.SerializerMethodField()

    def get_price_history(self, obj):
        return [{"price": p.price, "at": p.observed_at} for p in obj.price_history.all()]


def _decimal(v):
    try:
        return Decimal(v)
    except (InvalidOperation, TypeError):
        return None


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def deals(request):
    """
    Ranked judged listings.
    ?category=ski|ski_boot|snowboard|bundle  ?min_profit=50  ?max_price=500  ?zone=home,denver
    ?sort=score|profit|newest  ?show=active|all|dismissed|contacted|bought
    ?include_gone=1  ?limit=100
    """
    qs = GearListing.objects.filter(stage=Stage.JUDGED).select_related("catalog_item")
    p = request.query_params

    if p.get("category"):
        qs = qs.filter(category=p["category"])
    if (mp := _decimal(p.get("min_profit"))) is not None:
        qs = qs.filter(est_profit__gte=mp)
    if (mx := _decimal(p.get("max_price"))) is not None:
        qs = qs.filter(asking_price__lte=mx)
    if p.get("include_gone") != "1":
        qs = qs.filter(is_live=True)
    if p.get("zone"):
        qs = qs.filter(zone__in=p["zone"].split(","))

    show = p.get("show", "active")
    if show == "active":
        qs = qs.exclude(user_action__in=["dismissed", "passed"])
    elif show in ("dismissed", "contacted", "bought", "passed"):
        qs = qs.filter(user_action=show)

    sort = {"profit": "-est_profit", "newest": "-first_seen_at"}.get(p.get("sort"), "-deal_score")
    qs = qs.order_by(sort, "-first_seen_at")

    limit = min(int(p.get("limit", 100) or 100), 500)
    ctx = {"profiles": _profiles(request)}
    if p.get("fits") in ("fit", "close"):
        # Fit is computed in Python; scan a bounded window of the ranked list.
        wanted = {"fit"} if p["fits"] == "fit" else {"fit", "close"}
        rows = []
        for listing in qs[:2000]:
            f = best_fit(listing, ctx["profiles"])
            if f and f["status"] in wanted:
                rows.append(listing)
                if len(rows) >= limit:
                    break
        return Response(DealSerializer(rows, many=True, context=ctx).data)
    return Response(DealSerializer(qs[:limit], many=True, context=ctx).data)


def _profiles(request):
    return list(RiderProfile.objects.filter(user=request.user, is_active=True))


NEAR_ME_ZONES = ("home", "denver", "mountains")


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def near_me(request):
    """Best live, profitable, un-passed deals per pickup zone. ?limit=12 per zone ?fits=1"""
    limit = min(int(request.query_params.get("limit", 12) or 12), 50)
    fits_only = request.query_params.get("fits") == "1"
    ctx = {"profiles": _profiles(request)}
    base = (GearListing.objects.filter(stage=Stage.JUDGED, is_live=True, est_profit__gt=0)
            .exclude(user_action__in=["dismissed", "passed", "bought"])
            .select_related("catalog_item").order_by("-deal_score", "-first_seen_at"))
    zones = []
    for z in NEAR_ME_ZONES:
        qs = base.filter(zone=z)
        if fits_only:
            rows = [l for l in qs[:1000] if (f := best_fit(l, ctx["profiles"])) and f["status"] in ("fit", "close")][:limit]
        else:
            rows = list(qs[:limit])
        zones.append({"zone": z, "label": geo.ZONE_LABELS[z], "total": qs.count(),
                      "deals": DealSerializer(rows, many=True, context=ctx).data})
    home = geo.home_base()
    return Response({"home_city": home.city, "home_radius_mi": home.radius_mi, "zones": zones})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def listing_detail(request, pk):
    listing = get_object_or_404(GearListing.objects.select_related("catalog_item"), pk=pk)
    return Response(DealDetailSerializer(listing, context={"profiles": _profiles(request)}).data)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def listing_action(request, pk):
    """{"action": "dismissed"|"contacted"|"bought"|"passed"|"", "notes": "..."}"""
    listing = get_object_or_404(GearListing, pk=pk)
    action = request.data.get("action", "")
    if action not in dict(GearListing.UserAction.choices):
        return Response({"error": f"invalid action {action!r}"}, status=status.HTTP_400_BAD_REQUEST)
    listing.user_action = action
    fields = ["user_action"]
    if "notes" in request.data:
        listing.user_notes = str(request.data["notes"])[:2000]
        fields.append("user_notes")
    listing.save(update_fields=fields)
    return Response({"id": listing.id, "user_action": listing.user_action})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def stats(request):
    now = timezone.now()
    day_ago = now - timedelta(hours=24)
    stage_counts = dict(GearListing.objects.values_list("stage").annotate(n=Count("id")))
    judged = GearListing.objects.filter(stage=Stage.JUDGED, is_live=True)
    services = [
        {"service": h.service, "state": h.state, "detail": h.detail,
         "online": bool(h.last_seen_at and now - h.last_seen_at < HEARTBEAT_STALE),
         "processed_total": h.processed_total}
        for h in ServiceHeartbeat.objects.order_by("id")
    ]
    return Response({
        "stages": stage_counts,
        "total_listings": sum(stage_counts.values()),
        "new_24h": GearListing.objects.filter(first_seen_at__gte=day_ago).count(),
        "deals_positive": judged.filter(est_profit__gt=0).count(),
        "deals_hot": judged.filter(est_profit__gte=150, confidence__gte=60).exclude(
            user_action__in=["dismissed", "passed"]).count(),
        "catalog_items": CatalogItem.objects.count(),
        "llm_cost_24h": float(PipelineEvent.objects.filter(created_at__gte=day_ago)
                              .aggregate(s=Sum("cost_usd"))["s"] or 0),
        "services": services,
        "worker_online": any(s["online"] for s in services),
    })


# ─── Rider profiles ───────────────────────────────────────────────────────────

class RiderProfileSerializer(serializers.ModelSerializer):
    ski_range = serializers.SerializerMethodField()
    board_range = serializers.SerializerMethodField()

    class Meta:
        model = RiderProfile
        exclude = ["user"]
        read_only_fields = ["created_at", "updated_at"]

    def get_ski_range(self, obj):
        from .fit import ski_range
        r = ski_range(obj)
        return list(r) if r else None

    def get_board_range(self, obj):
        from .fit import board_range
        r = board_range(obj)
        return list(r) if r else None

    def validate_wants(self, v):
        allowed = {"ski", "ski_boot", "snowboard", "bundle"}
        if not isinstance(v, list) or not set(v) <= allowed:
            raise serializers.ValidationError(f"wants must be a list from {sorted(allowed)}")
        return v

    def validate_styles(self, v):
        if not isinstance(v, list):
            raise serializers.ValidationError("styles must be a list")
        return [str(x)[:40] for x in v][:12]

    def validate_home_city(self, v):
        v = (v or "").strip()
        if v and not geo.coords_for(v):
            raise serializers.ValidationError(
                f"Don't know where '{v}' is yet. Try a nearby Colorado town (e.g. Colorado Springs, Monument).")
        return v

    def validate_zone_alert_floors(self, v):
        if not isinstance(v, dict):
            raise serializers.ValidationError("zone_alert_floors must be an object")
        out = {}
        for k, x in v.items():
            if k in geo.ZONES and x not in (None, ""):
                out[k] = float(x)
        return out

    def validate_wishlist(self, v):
        if not isinstance(v, list):
            raise serializers.ValidationError("wishlist must be a list")
        return [str(x).strip()[:80] for x in v if str(x).strip()][:30]


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def profiles(request):
    if request.method == "GET":
        qs = RiderProfile.objects.filter(user=request.user)
        return Response(RiderProfileSerializer(qs, many=True).data)
    ser = RiderProfileSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    obj = ser.save(user=request.user)
    if obj.home_city:
        geo.rezone_all()
    return Response(ser.data, status=status.HTTP_201_CREATED)


@api_view(["GET", "PUT", "PATCH", "DELETE"])
@permission_classes([IsAuthenticated])
def profile_detail(request, pk):
    obj = get_object_or_404(RiderProfile, pk=pk, user=request.user)
    if request.method == "GET":
        return Response(RiderProfileSerializer(obj).data)
    home_before = (obj.home_city, obj.home_radius_mi, obj.is_active)
    if request.method == "DELETE":
        obj.delete()
        if home_before[0]:
            geo.rezone_all()
        return Response(status=status.HTTP_204_NO_CONTENT)
    ser = RiderProfileSerializer(obj, data=request.data, partial=request.method == "PATCH")
    ser.is_valid(raise_exception=True)
    obj = ser.save()
    if (obj.home_city, obj.home_radius_mi, obj.is_active) != home_before:
        geo.rezone_all()  # distances, zones and pickup costs all hang off home
    return Response(ser.data)


# ─── Chat with a listing ──────────────────────────────────────────────────────

class ChatMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = ListingChatMessage
        fields = ["id", "role", "content", "sources", "model", "created_at"]


@api_view(["GET", "POST", "DELETE"])
@permission_classes([IsAuthenticated])
def listing_chat(request, pk):
    """GET history · POST {"message": "..."} → assistant reply · DELETE clears the thread."""
    listing = get_object_or_404(GearListing, pk=pk)
    thread = ListingChatMessage.objects.filter(listing=listing, user=request.user)
    if request.method == "GET":
        return Response(ChatMessageSerializer(thread, many=True).data)
    if request.method == "DELETE":
        thread.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    message = str(request.data.get("message", "")).strip()
    if not message:
        return Response({"error": "message is required"}, status=status.HTTP_400_BAD_REQUEST)
    from .chat import ChatUnavailable, reply
    try:
        answer = reply(listing, request.user, message[:4000])
    except ChatUnavailable as e:
        return Response({"error": str(e)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response(ChatMessageSerializer(answer).data, status=status.HTTP_201_CREATED)


# ─── Pipeline / queue monitor ─────────────────────────────────────────────────

PIPELINE_STAGES = ["raw", "queued", "enriched", "identified", "judged", "skipped", "failed"]
# Which service works each waiting stage
STAGE_SERVICE = {"raw": "prioritizer", "queued": "enricher", "enriched": "identifier", "identified": "valuator"}


def _queue_row(l, now):
    return {
        "id": l.id, "title": l.title[:120], "asking_price": l.asking_price, "priority": l.priority,
        "priority_reason": (l.priority_reason or "")[:200], "category": l.category or l.search_category,
        "catalog_label": str(l.catalog_item) if l.catalog_item_id else "", "city_text": l.city_text,
        "thumb": (l.photos or [None])[0] or l.thumb_url, "url": l.url,
        "waiting_s": int((now - l.stage_changed_at).total_seconds()) if l.stage_changed_at else None,
        "claimed_by": l.claimed_by, "error_count": l.error_count, "last_error": (l.last_error or "")[:300],
        "est_profit": l.est_profit, "confidence": l.confidence,
    }


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def pipeline(request):
    """Everything the Pipeline page needs in one call. ?stage=queued&limit=50 picks the list shown."""
    now = timezone.now()
    hour_ago = now - timedelta(hours=1)
    day_ago = now - timedelta(hours=24)

    counts = dict(GearListing.objects.values_list("stage").annotate(n=Count("id")))
    stages = []
    for st in PIPELINE_STAGES:
        oldest = (GearListing.objects.filter(stage=st).order_by("stage_changed_at")
                  .values_list("stage_changed_at", flat=True).first()) if st in STAGE_SERVICE else None
        stages.append({
            "stage": st, "label": Stage(st).label, "count": counts.get(st, 0),
            "service": STAGE_SERVICE.get(st, ""),
            "oldest_wait_s": int((now - oldest).total_seconds()) if oldest else None,
        })

    # Throughput: items each service moved forward in the last hour / 24h
    moved = PipelineEvent.objects.filter(event="advance")
    per_hour = dict(moved.filter(created_at__gte=hour_ago).values_list("service").annotate(n=Count("id")))
    per_day = dict(moved.filter(created_at__gte=day_ago).values_list("service").annotate(n=Count("id")))
    scraped = PipelineEvent.objects.filter(service="scraper", event="scrape")
    new_hour = sum((e.get("new") or 0) for e in scraped.filter(created_at__gte=hour_ago).values_list("detail", flat=True))

    services = []
    for h in ServiceHeartbeat.objects.order_by("id"):
        services.append({
            "service": h.service, "state": h.state, "detail": h.detail,
            "online": bool(h.last_seen_at and now - h.last_seen_at < HEARTBEAT_STALE),
            "last_seen_s": int((now - h.last_seen_at).total_seconds()) if h.last_seen_at else None,
            "processed_total": h.processed_total,
            "done_1h": per_hour.get(h.service, 0) if h.service != "scraper" else scraped.filter(created_at__gte=hour_ago).count(),
            "done_24h": per_day.get(h.service, 0) if h.service != "scraper" else scraped.filter(created_at__gte=day_ago).count(),
        })

    # Waiting work in, vs work out, over the last hour (for "keeping up?")
    backlog = sum(counts.get(s, 0) for s in ("raw", "queued", "enriched", "identified"))
    finished_1h = per_hour.get("valuator", 0)

    # Selected stage list
    stage = request.query_params.get("stage", "queued")
    if stage not in PIPELINE_STAGES:
        stage = "queued"
    limit = min(int(request.query_params.get("limit", 50) or 50), 200)
    qs = GearListing.objects.filter(stage=stage).select_related("catalog_item")
    if stage in STAGE_SERVICE:
        qs = qs.order_by("-priority", "stage_changed_at")          # claim order
    else:
        qs = qs.order_by("-stage_changed_at")                      # most recent first
    items = [_queue_row(l, now) for l in qs[:limit]]

    # Upcoming + recent searches
    targets = (SearchTarget.objects.filter(search__enabled=True)
               .select_related("search", "location").order_by("next_run_at")[:12])
    upcoming = [{
        "name": f"{t.search.name} @ {t.location.name}", "due_in_s": int((t.next_run_at - now).total_seconds()),
        "last_cards": t.last_card_count, "last_new": t.last_new_count, "failures": t.consecutive_failures,
    } for t in targets]

    events = []
    for e in (PipelineEvent.objects.select_related("listing").order_by("-created_at")[:40]):
        events.append({
            "at": e.created_at, "service": e.service, "event": e.event,
            "stage_from": e.stage_from, "stage_to": e.stage_to,
            "title": (e.listing.title[:80] if e.listing_id else (e.detail or {}).get("target", "")),
            "listing_id": e.listing_id, "error": (e.error or "")[:200],
            "duration_ms": e.duration_ms, "cost_usd": float(e.cost_usd or 0),
            "detail": {k: v for k, v in (e.detail or {}).items() if k in ("new", "cards", "priority", "model", "title", "reason")},
        })

    return Response({
        "now": now, "stages": stages, "services": services, "backlog": backlog,
        "new_1h": new_hour, "finished_1h": finished_1h,
        "cost_24h": float(PipelineEvent.objects.filter(created_at__gte=day_ago).aggregate(s=Sum("cost_usd"))["s"] or 0),
        "errors_24h": PipelineEvent.objects.filter(created_at__gte=day_ago, event="error").count(),
        "stage": stage, "items": items, "upcoming_searches": upcoming, "events": events,
    })


# ─── Tracked items ────────────────────────────────────────────────────────────

class TrackedItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = TrackedItem
        fields = ["id", "name", "category", "brand", "keywords", "exclude_keywords", "msrp", "notes", "active", "sort"]

    def validate(self, attrs):
        for f in ("keywords", "exclude_keywords"):
            if f in attrs:
                v = attrs[f]
                if not isinstance(v, list):
                    raise serializers.ValidationError({f: "must be a list"})
                attrs[f] = [str(x).strip()[:60] for x in v if str(x).strip()][:20]
        return attrs


def _tracked_row(r):
    i = r["item"]
    return {**TrackedItemSerializer(i).data, "photo": r["photo"], "listings": r["listings"], "live": r["live"],
            "item_only": r["item_only"], "with_extras": r["with_extras"], "last_seen": r["last_seen"],
            "variants": len(r["catalog_ids"])}


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def tracked_items(request):
    from .tracking import tracked_overview, untracked_suggestions
    if request.method == "POST":
        ser = TrackedItemSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        item = ser.save()
        return Response(_tracked_row(tracked_overview([item])[0]), status=status.HTTP_201_CREATED)
    items = list(TrackedItem.objects.filter(active=True))
    return Response({
        "items": [_tracked_row(r) for r in tracked_overview(items)],
        "suggestions": untracked_suggestions(items),
    })


@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([IsAuthenticated])
def tracked_item_detail(request, pk):
    from .tracking import catalog_ids_by_item, is_bundle, listings_for, summarize
    item = get_object_or_404(TrackedItem, pk=pk)
    if request.method == "DELETE":
        item.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    if request.method == "PATCH":
        ser = TrackedItemSerializer(item, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        item = ser.save()

    cids = catalog_ids_by_item([item])[item.id]
    listings = list(listings_for(cids))
    variants = []
    for c in CatalogItem.objects.filter(id__in=cids).order_by("model", "year_min"):
        ls = [l for l in listings if l.catalog_item_id == c.id]
        variants.append({"catalog_id": c.id, "label": str(c), "model": c.model, "year_min": c.year_min,
                         "year_max": c.year_max, "msrp": c.msrp, **summarize(ls)})
    rows = [{
        "id": l.id, "url": l.url, "title": l.title, "catalog_id": l.catalog_item_id,
        "variant": str(l.catalog_item) if l.catalog_item_id else "", "asking_price": l.asking_price,
        "original_price": l.original_price, "size": (f"{l.size_cm}cm" if l.size_cm else
                                                     (f"mondo {l.boot_mondo:g}" if l.boot_mondo else l.size_text)),
        "condition_grade": l.condition_grade, "condition_notes": (l.condition_notes or "")[:200],
        "includes": l.includes or {}, "bundle": is_bundle(l), "category": l.category,
        "photo": (l.photos or [None])[0] or l.thumb_url, "city_text": l.city_text, "distance_mi": l.distance_mi,
        "first_seen_at": l.first_seen_at, "posted_at": l.posted_at, "is_live": l.is_live,
        "est_resale_value": l.est_resale_value, "est_profit": l.est_profit, "confidence": l.confidence,
        "id_confidence": l.id_confidence, "price_drops": max(0, l.price_history.count() - 1),
    } for l in listings]
    return Response({"item": TrackedItemSerializer(item).data, "summary": summarize(listings),
                     "variants": variants, "listings": rows})
