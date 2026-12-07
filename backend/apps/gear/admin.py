from django.contrib import admin
from django.utils.html import format_html

from .models import (
    AlertRule, CatalogItem, CompSnapshot, GearListing, MarketLocation,
    PipelineEvent, PipelineSettings, PriceObservation, SearchDefinition,
    SearchTarget, ServiceHeartbeat, RiderProfile, ListingChatMessage, TrackedItem,
)


@admin.register(PipelineSettings)
class PipelineSettingsAdmin(admin.ModelAdmin):
    list_display = ["__str__", "scraper_enabled", "prioritizer_enabled", "enricher_enabled",
                    "identifier_enabled", "valuator_enabled", "min_request_gap_s", "updated_at"]

    def has_add_permission(self, request):
        return not PipelineSettings.objects.exists()


@admin.register(MarketLocation)
class MarketLocationAdmin(admin.ModelAdmin):
    list_display = ["name", "fb_slug", "lat", "lon", "enabled"]
    list_editable = ["enabled"]


class SearchTargetInline(admin.TabularInline):
    model = SearchTarget
    extra = 0
    fields = ["location", "next_run_at", "last_run_at", "last_card_count", "last_new_count",
              "consecutive_failures", "last_error"]
    readonly_fields = ["last_run_at", "last_card_count", "last_new_count", "consecutive_failures", "last_error"]


@admin.register(SearchDefinition)
class SearchDefinitionAdmin(admin.ModelAdmin):
    list_display = ["name", "query", "category", "interval_minutes", "min_price", "max_price", "enabled"]
    list_filter = ["category", "enabled"]
    list_editable = ["enabled", "interval_minutes"]
    inlines = [SearchTargetInline]


@admin.register(SearchTarget)
class SearchTargetAdmin(admin.ModelAdmin):
    list_display = ["__str__", "next_run_at", "last_run_at", "last_card_count", "last_new_count",
                    "consecutive_failures"]
    list_filter = ["search__category", "location"]


@admin.register(CatalogItem)
class CatalogItemAdmin(admin.ModelAdmin):
    list_display = ["brand", "model", "category", "year_min", "year_max", "msrp", "needs_review", "listing_count"]
    list_filter = ["category", "needs_review", "brand"]
    search_fields = ["brand", "model", "aliases"]

    @admin.display(description="Listings")
    def listing_count(self, obj):
        return obj.listings.count()


class PriceObservationInline(admin.TabularInline):
    model = PriceObservation
    extra = 0
    readonly_fields = ["price", "observed_at"]


@admin.register(GearListing)
class GearListingAdmin(admin.ModelAdmin):
    list_display = ["thumb", "title", "asking_price", "city_text", "search_category", "stage",
                    "priority", "est_profit", "confidence", "deal_score", "is_live", "first_seen_at"]
    list_filter = ["stage", "search_category", "category", "is_live", "market_location", "user_action"]
    search_fields = ["title", "description", "fb_item_id"]
    readonly_fields = ["fb_item_id", "first_seen_at", "last_seen_at", "stage_changed_at", "link"]
    list_per_page = 50
    inlines = [PriceObservationInline]

    @admin.display(description="")
    def thumb(self, obj):
        if obj.thumb_url:
            return format_html('<img src="{}" style="height:48px;border-radius:4px">', obj.thumb_url)
        return ""

    @admin.display(description="Marketplace")
    def link(self, obj):
        return format_html('<a href="{}" target="_blank">open listing ↗</a>', obj.url)


@admin.register(PipelineEvent)
class PipelineEventAdmin(admin.ModelAdmin):
    list_display = ["created_at", "service", "event", "stage_from", "stage_to", "tokens", "duration_ms", "short_error"]
    list_filter = ["service", "event"]
    readonly_fields = [f.name for f in PipelineEvent._meta.fields]

    @admin.display(description="Error")
    def short_error(self, obj):
        return (obj.error or "")[:80]


@admin.register(ServiceHeartbeat)
class ServiceHeartbeatAdmin(admin.ModelAdmin):
    list_display = ["service", "state", "detail", "last_seen_at", "processed_total", "started_at"]


admin.site.register(CompSnapshot)
admin.site.register(AlertRule)


@admin.register(RiderProfile)
class RiderProfileAdmin(admin.ModelAdmin):
    list_display = ["name", "user", "is_active", "height_cm", "boot_mondo", "ability", "alert_on_fit"]


@admin.register(ListingChatMessage)
class ListingChatMessageAdmin(admin.ModelAdmin):
    list_display = ["listing", "user", "role", "created_at", "model", "tokens"]
    raw_id_fields = ["listing"]


@admin.register(TrackedItem)
class TrackedItemAdmin(admin.ModelAdmin):
    list_display = ["name", "category", "brand", "keywords", "exclude_keywords", "active", "sort"]
    list_filter = ["category", "active"]
    list_editable = ["active", "sort"]
