"""Django application configuration for ``apps.api``."""

from django.apps import AppConfig


class ApiConfig(AppConfig):
    """Configuration for the REST API app (no heavy work in ready())."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.api"
