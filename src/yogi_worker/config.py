"""Runtime configuration and recipe constants for the worker."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import cache

# Derivative recipe. Keep PIPELINE_VERSION/RECIPE in sync with stored derivatives.
WIDTHS: tuple[int, ...] = (480, 960, 1600, 2400)
AVIF_QUALITY = 56
AVIF_SPEED = 6
WEBP_QUALITY = 82
OG_SIZE: tuple[int, int] = (1200, 630)
LQIP_WIDTH = 24
PIPELINE_VERSION = 1
RECIPE = "macos-preview-web-v1"

# OpenStreetMap Nominatim settings.
NOMINATIM_DEFAULT_URL = "https://nominatim.openstreetmap.org"
NOMINATIM_MIN_INTERVAL_SECONDS = 1.1
NOMINATIM_DEFAULT_USER_AGENT = "yogi-photo-worker/0.1 (personal photo site; contact: eikasia30@gmail.com)"
GEOCODE_ADVISORY_LOCK_ID = 947281003

# Modal object names. GitHub Actions overrides these for the production app so
# the existing local/test deployment remains independent.
MODAL_APP_NAME = os.environ.get("MODAL_APP_NAME", "yogi-photo-worker")
WORKER_SECRET_NAME = os.environ.get("MODAL_SECRET_NAME", "yogi-photo-worker")
MODAL_TRIGGER_LABEL = os.environ.get("MODAL_TRIGGER_LABEL", "yogi-trigger")


def required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not configured")
    return value


@dataclass(frozen=True, slots=True)
class WorkerSettings:
    database_url: str
    cloudflare_account_id: str
    r2_private_bucket: str
    r2_public_bucket: str
    r2_access_key_id: str
    r2_secret_access_key: str
    nominatim_url: str
    nominatim_user_agent: str


@cache
def get_settings() -> WorkerSettings:
    return WorkerSettings(
        database_url=required_env("DATABASE_URL"),
        cloudflare_account_id=required_env("CLOUDFLARE_ACCOUNT_ID"),
        r2_private_bucket=required_env("R2_PRIVATE_BUCKET"),
        r2_public_bucket=required_env("R2_PUBLIC_BUCKET"),
        r2_access_key_id=required_env("R2_ACCESS_KEY_ID"),
        r2_secret_access_key=required_env("R2_SECRET_ACCESS_KEY"),
        nominatim_url=os.environ.get("NOMINATIM_URL", NOMINATIM_DEFAULT_URL).rstrip("/"),
        nominatim_user_agent=os.environ.get("NOMINATIM_USER_AGENT", NOMINATIM_DEFAULT_USER_AGENT),
    )
