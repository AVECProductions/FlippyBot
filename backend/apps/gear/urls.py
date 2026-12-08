from django.urls import path

from . import views

app_name = "gear"

urlpatterns = [
    path("gear/deals/", views.deals, name="deals"),
    path("gear/stats/", views.stats, name="stats"),
    path("gear/near-me/", views.near_me, name="near-me"),
    path("gear/pipeline/", views.pipeline, name="pipeline"),
    path("gear/tracked/", views.tracked_items, name="tracked"),
    path("gear/tracked/<int:pk>/", views.tracked_item_detail, name="tracked-detail"),
    path("gear/listings/<int:pk>/", views.listing_detail, name="listing-detail"),
    path("gear/listings/<int:pk>/action/", views.listing_action, name="listing-action"),
    path("gear/listings/<int:pk>/chat/", views.listing_chat, name="listing-chat"),
    path("gear/profiles/", views.profiles, name="profiles"),
    path("gear/profiles/<int:pk>/", views.profile_detail, name="profile-detail"),
]
