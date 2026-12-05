"""URL routing for ``apps.api``."""

from django.urls import path

from apps.api.views import OptimizeFuelRouteView

app_name = "api"

urlpatterns = [
    path("optimize/", OptimizeFuelRouteView.as_view(), name="optimize-route"),
]
