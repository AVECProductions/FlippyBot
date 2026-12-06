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

from .models import CatalogItem, GearListing, PipelineEvent, ServiceHeartbeat, Stage

HEARTBEAT_STALE = timedelta(seconds=45)


class DealSerializer(serializers.ModelSerializer):
    catalog_label = serializers.SerializerMethodField()
    reasoning = serializers.SerializerMethodField()
    red_flags = serializers.SerializerMethodField()
    photo = serializers.SerializerMethodField()

    class Meta:
        model = GearListing
        fields = [
            "id", "fb_item_id", "url", "title", "asking_price", "original_price", "city_text", "distance_mi",
            "category", "catalog_label", "size_cm", "boot_mondo", "size_text", "condition_grade",
            "condition_notes", "includes", "id_confidence", "est_resale_value", "est_profit", "confidence",
            "deal_score", "reasoning", "red_flags", "photo", "first_seen_at", "posted_at", "is_live",
            "user_action", "priority",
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
    ?category=ski|ski_boot|snowboard|bundle  ?min_profit=50  ?max_price=500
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

    show = p.get("show", "active")
    if show == "active":
        qs = qs.exclude(user_action__in=["dismissed", "passed"])
    elif show in ("dismissed", "contacted", "bought", "passed"):
        qs = qs.filter(user_action=show)

    sort = {"profit": "-est_profit", "newest": "-first_seen_at"}.get(p.get("sort"), "-deal_score")
    qs = qs.order_by(sort, "-first_seen_at")

    limit = min(int(p.get("limit", 100) or 100), 500)
    return Response(DealSerializer(qs[:limit], many=True).data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def listing_detail(request, pk):
    listing = get_object_or_404(GearListing.objects.select_related("catalog_item"), pk=pk)
    return Response(DealDetailSerializer(listing).data)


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
