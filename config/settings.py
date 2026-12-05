"""Django settings for Spotter Fuel Optimizer API."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Load local .env if present; existing process environment variables take precedence.
load_dotenv(BASE_DIR / ".env", override=False)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return int(raw)


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return float(raw)


SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "django-insecure-local-dev-only-change-for-production-spotter-key",
)

DEBUG = _env_bool("DJANGO_DEBUG", True)

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost,testserver").split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.staticfiles",
    "rest_framework",
    "apps.api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

# Send origin (without path/query) on cross-origin HTTPS requests so browser tile
# providers (e.g., Stadia Maps domain/localhost auth) receive Referer/Origin cleanly.
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
            ],
        },
    }
]

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# No database persistence is required for the fuel optimizer service.
DATABASES: dict[str, dict[str, str]] = {}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

# Request size protection (1 MiB default for JSON route-optimization requests).
DATA_UPLOAD_MAX_MEMORY_SIZE = _env_int("DATA_UPLOAD_MAX_MEMORY_SIZE", 1048576)

# Safe local-memory cache for development and single-process runs.
# See docs/05_API_DESIGN.md for single-process & multi-worker cache limitations.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "spotter-fuel-optimizer-cache",
        "TIMEOUT": _env_int("OPTIMIZER_CACHE_TTL_SECONDS", 3600),
        "OPTIONS": {
            "MAX_ENTRIES": _env_int("OPTIMIZER_CACHE_MAX_ENTRIES", 1000),
        },
    }
}

OPTIMIZER_CACHE_TTL_SECONDS = _env_int("OPTIMIZER_CACHE_TTL_SECONDS", 3600)
OPTIMIZER_ALGORITHM_VERSION = "greedy-next-cheaper-v1"

# Station dataset path & version metadata.
CLEAN_STATIONS_CSV_PATH = Path(
    os.environ.get("CLEAN_STATIONS_CSV_PATH", str(BASE_DIR / "data" / "fuel_stations_clean.csv"))
)
STATION_DATASET_VERSION = os.environ.get("STATION_DATASET_VERSION", "2026-12-clean-unverified-0")

# Routing provider configuration (OpenRouteService Directions GeoJSON API).
ORS_API_KEY = os.environ.get("ORS_API_KEY", "").strip()
# Official HeiGIT endpoint (legacy https://api.openrouteservice.org was removed on 2026-11-24).
DEFAULT_ORS_BASE_URL = "https://api.heigit.org/openrouteservice"
ORS_BASE_URL = (os.environ.get("ORS_BASE_URL", "").strip() or DEFAULT_ORS_BASE_URL).rstrip("/")
ORS_PROFILE = os.environ.get("ORS_PROFILE", "driving-car").strip() or "driving-car"
ORS_CONNECT_TIMEOUT_SECONDS = _env_float("ORS_CONNECT_TIMEOUT_SECONDS", 5.0)
ORS_READ_TIMEOUT_SECONDS = _env_float("ORS_READ_TIMEOUT_SECONDS", 15.0)

# Rate limiting settings (uses DRF AnonRateThrottle backed by Django cache).
RATE_LIMIT_ENABLED = _env_bool("RATE_LIMIT_ENABLED", True)
API_RATE_THROTTLE_RATE = os.environ.get("API_RATE_THROTTLE_RATE", "60/minute").strip() or "60/minute"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
    "UNAUTHENTICATED_TOKEN": None,
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
    ],
    "DEFAULT_THROTTLE_CLASSES": (
        ["rest_framework.throttling.AnonRateThrottle"] if RATE_LIMIT_ENABLED else []
    ),
    "DEFAULT_THROTTLE_RATES": {
        "anon": API_RATE_THROTTLE_RATE,
    },
    "EXCEPTION_HANDLER": "apps.api.exceptions.custom_exception_handler",
}

# Frontend Leaflet basemap tile configuration (Stadia Maps Alidade Smooth).
# Localhost/127.0.0.1 requires no API key; deployed domains can use Domain-Based Auth
# or a domain-restricted public key via STADIA_MAPS_API_KEY.
DEFAULT_MAP_TILE_URL = "https://tiles.stadiamaps.com/tiles/alidade_smooth/{z}/{x}/{y}{r}.png"
DEFAULT_MAP_TILE_ATTRIBUTION = (
    '&copy; <a href="https://stadiamaps.com/" target="_blank" rel="noopener noreferrer">Stadia Maps</a> '
    '&copy; <a href="https://openmaptiles.org/" target="_blank" rel="noopener noreferrer">OpenMapTiles</a> '
    '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors'
)
MAP_TILE_URL = os.environ.get("MAP_TILE_URL", DEFAULT_MAP_TILE_URL).strip()
MAP_TILE_ATTRIBUTION = os.environ.get("MAP_TILE_ATTRIBUTION", DEFAULT_MAP_TILE_ATTRIBUTION).strip()
STADIA_MAPS_API_KEY = os.environ.get("STADIA_MAPS_API_KEY", "").strip()
