"""Transactional reads, claims, and checkpoints for photo_jobs/photos."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from psycopg import Connection

from yogi_worker.config import PIPELINE_VERSION
from yogi_worker.database import connect
from yogi_worker.metadata import RafMetadata

log = logging.getLogger("yogi.worker")


class StaleJob(Exception):
    """Another worker reclaimed this job; this worker must not write further."""


@dataclass(frozen=True, slots=True)
class JobClaim:
    id: str
    photo_id: str
    photo_revision: int
    resources: tuple[str, ...]
    attempts: int
    max_attempts: int


@dataclass(frozen=True, slots=True)
class LockedJob:
    status: str
    attempts: int
    resources: tuple[str, ...]
    photo_revision: int


@dataclass(frozen=True, slots=True)
class PhotoRecord:
    id: str
    slug: str
    revision: int
    original_key: str
    render_key: str | None
    location_label: str | None


def _as_resources(value: Any) -> tuple[str, ...]:
    return tuple(str(resource) for resource in (value or ()))


def claim_job(job_id: str) -> JobClaim | None:
    with connect() as conn:
        row = conn.execute(
            """
            update photo_jobs
               set status = 'processing',
                   attempts = attempts + 1,
                   started_at = now(),
                   error = null
             where id = %s
               and status in ('queued', 'partial')
               and available_at <= now()
               and attempts < max_attempts
            returning id, photo_id, photo_revision, resources, attempts, max_attempts
            """,
            (job_id,),
        ).fetchone()
    if row is None:
        return None
    return JobClaim(
        id=str(row["id"]),
        photo_id=str(row["photo_id"]),
        photo_revision=int(row["photo_revision"]),
        resources=_as_resources(row["resources"]),
        attempts=int(row["attempts"]),
        max_attempts=int(row["max_attempts"]),
    )


def load_photo(photo_id: str) -> PhotoRecord | None:
    with connect() as conn:
        row = conn.execute(
            "select id, slug, revision, original_key, render_key, location_label from photos where id = %s",
            (photo_id,),
        ).fetchone()
    if row is None:
        return None
    return PhotoRecord(
        id=str(row["id"]),
        slug=str(row["slug"]),
        revision=int(row["revision"]),
        original_key=str(row["original_key"]),
        render_key=str(row["render_key"]) if row["render_key"] is not None else None,
        location_label=str(row["location_label"]) if row["location_label"] is not None else None,
    )


def _lock_job(conn: Connection[dict[str, Any]], job: JobClaim) -> LockedJob:
    row = conn.execute(
        "select status, attempts, resources, photo_revision from photo_jobs where id = %s for update",
        (job.id,),
    ).fetchone()
    if (
        row is None
        or row["status"] != "processing"
        or int(row["attempts"]) != job.attempts
        or int(row["photo_revision"]) != job.photo_revision
    ):
        raise StaleJob("job was reclaimed or changed by another worker")
    return LockedJob(
        status=str(row["status"]),
        attempts=int(row["attempts"]),
        resources=_as_resources(row["resources"]),
        photo_revision=int(row["photo_revision"]),
    )


def _publish_if_ready(conn: Connection[dict[str, Any]], photo_id: str) -> None:
    conn.execute(
        """
        update photos
           set is_public = true
         where id = %s
           and derivatives ? 'og'
           and jsonb_typeof(derivatives->'og') = 'object'
           and derivatives->'og' ? 'key'
           and jsonb_typeof(derivatives->'avif') = 'array'
           and jsonb_array_length(derivatives->'avif') > 0
           and jsonb_typeof(derivatives->'webp') = 'array'
           and jsonb_array_length(derivatives->'webp') > 0
        """,
        (photo_id,),
    )


def _advance(conn: Connection[dict[str, Any]], job: JobClaim, current: LockedJob, stage: str) -> None:
    remaining = [resource for resource in current.resources if resource != stage]
    if remaining:
        conn.execute("update photo_jobs set resources = %s where id = %s", (remaining, job.id))
        return
    conn.execute(
        "update photo_jobs set resources = %s, status = 'completed', completed_at = now(), "
        "error = null where id = %s",
        (remaining, job.id),
    )
    _publish_if_ready(conn, job.photo_id)


def checkpoint_metadata(
    job: JobClaim,
    metadata: RafMetadata,
    original_sha: str,
    render_sha: str,
    geocoded_label: str | None = None,
) -> None:
    with connect() as conn:
        with conn.transaction():
            current = _lock_job(conn, job)
            conn.execute(
                """
                update photos
                   set taken_on = %s,
                       camera = %s,
                       lens = %s,
                       focal_length_mm = %s,
                       focal_length_35mm = %s,
                       aperture = %s,
                       exposure_time_seconds = %s,
                       iso = %s,
                       gps_lat = %s,
                       gps_lon = %s,
                       location_label = coalesce(nullif(btrim(location_label), ''), %s),
                       original_sha256 = %s,
                       render_sha256 = %s,
                       pipeline_version = %s
                 where id = %s
                """,
                (
                    metadata.taken_on,
                    metadata.camera,
                    metadata.lens,
                    metadata.focal_length_mm,
                    metadata.focal_length_35mm,
                    metadata.aperture,
                    metadata.exposure_time_seconds,
                    metadata.iso,
                    metadata.gps_lat,
                    metadata.gps_lon,
                    geocoded_label,
                    original_sha,
                    render_sha,
                    PIPELINE_VERSION,
                    job.photo_id,
                ),
            )
            _advance(conn, job, current, "metadata")


def checkpoint_variants(
    job: JobClaim,
    width: int,
    height: int,
    content_hash: str,
    records: dict[str, list[dict[str, Any]]],
) -> None:
    with connect() as conn:
        with conn.transaction():
            current = _lock_job(conn, job)
            row = conn.execute(
                "select derivatives from photos where id = %s for update",
                (job.photo_id,),
            ).fetchone()
            derivatives = dict(row["derivatives"] or {}) if row else {}
            derivatives["avif"] = records["avif"]
            derivatives["webp"] = records["webp"]
            derivatives["hash"] = content_hash
            conn.execute(
                """
                update photos
                   set width = %s, height = %s, derivatives = %s::jsonb, pipeline_version = %s
                 where id = %s
                """,
                (
                    width,
                    height,
                    json.dumps(derivatives),
                    PIPELINE_VERSION,
                    job.photo_id,
                ),
            )
            _advance(conn, job, current, "variants")


def checkpoint_social(
    job: JobClaim,
    og: dict[str, Any],
    lqip: str,
    dominant_color: str,
) -> None:
    with connect() as conn:
        with conn.transaction():
            current = _lock_job(conn, job)
            row = conn.execute(
                "select derivatives from photos where id = %s for update",
                (job.photo_id,),
            ).fetchone()
            derivatives = dict(row["derivatives"] or {}) if row else {}
            derivatives["og"] = og
            conn.execute(
                """
                update photos
                   set derivatives = %s::jsonb, lqip = %s, dominant_color = %s, pipeline_version = %s
                 where id = %s
                """,
                (
                    json.dumps(derivatives),
                    lqip,
                    dominant_color,
                    PIPELINE_VERSION,
                    job.photo_id,
                ),
            )
            _advance(conn, job, current, "social")


def finish_if_empty(job: JobClaim) -> None:
    with connect() as conn:
        with conn.transaction():
            current = _lock_job(conn, job)
            if current.resources:
                return
            conn.execute(
                "update photo_jobs set status = 'completed', completed_at = now(), "
                "error = null where id = %s",
                (job.id,),
            )
            _publish_if_ready(conn, job.photo_id)


def mark_failure(job: JobClaim, error: str) -> None:
    message = error[:2000] or "unknown worker error"
    with connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "select status, attempts, max_attempts from photo_jobs where id = %s for update",
                (job.id,),
            ).fetchone()
            if row is None or row["status"] != "processing" or int(row["attempts"]) != job.attempts:
                return
            if int(row["attempts"]) >= int(row["max_attempts"]):
                conn.execute(
                    "update photo_jobs set status = 'failed', completed_at = now(), error = %s where id = %s",
                    (message, job.id),
                )
            else:
                backoff = min(300, 15 * (2 ** max(0, job.attempts - 1)))
                conn.execute(
                    """
                    update photo_jobs
                       set status = 'partial', error = %s, available_at = now() + make_interval(secs => %s)
                     where id = %s
                    """,
                    (message, backoff, job.id),
                )


def sweep_jobs(limit: int = 50) -> list[str]:
    """Recover stale jobs, fail exhausted ones, and return due job ids to spawn."""
    with connect() as conn:
        conn.execute(
            """
            update photo_jobs
               set status = case when attempts >= max_attempts then 'failed' else 'queued' end,
                   error = case
                     when attempts >= max_attempts then 'stale worker; retries exhausted'
                     else 'stale worker reset'
                   end,
                   completed_at = case when attempts >= max_attempts then now() else null end,
                   available_at = case when attempts >= max_attempts then available_at else now() end
             where status = 'processing'
               and started_at < now() - interval '10 minutes'
            """
        )
        conn.execute(
            """
            update photo_jobs
               set status = 'failed', completed_at = now(), error = coalesce(error, 'retries exhausted')
             where status in ('queued', 'partial')
               and attempts >= max_attempts
            """
        )
        rows = conn.execute(
            """
            select id
              from photo_jobs
             where status in ('queued', 'partial')
               and available_at <= now()
               and attempts < max_attempts
             order by available_at asc, created_at asc
             limit %s
            """,
            (limit,),
        ).fetchall()
    job_ids = [str(row["id"]) for row in rows]
    if job_ids:
        log.info("Sweep found %s due job(s)", len(job_ids))
    return job_ids
