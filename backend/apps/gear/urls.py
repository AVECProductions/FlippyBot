from django.urls import path

from . import views

app_name = "gear"

urlpatterns = [
    path("gear/deals/", views.deals, name="deals"),
    path("gear/stats/", views.stats, name="stats"),
    path("gear/listings/<int:pk>/", views.listing_detail, name="listing-detail"),
    path("gear/listings/<int:pk>/action/", views.listing_action, name="listing-action"),
]
