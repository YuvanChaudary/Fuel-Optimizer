"""Root URL configuration for Spotter Fuel Optimizer API."""

from django.urls import include, path

from apps.api.frontend_views import DashboardView

urlpatterns = [
    path("", DashboardView.as_view(), name="dashboard"),
    path("api/v1/", include("apps.api.urls")),
]
