"""Postgres connection helper. Neon supplies DATABASE_URL."""

from __future__ import annotations

from typing import Any, cast

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row

from yogi_worker.config import get_settings


def connect() -> Connection[dict[str, Any]]:
    connection = psycopg.connect(
        get_settings().database_url,
        row_factory=dict_row,  # pyright: ignore[reportArgumentType]
    )
    return cast(Connection[dict[str, Any]], connection)
