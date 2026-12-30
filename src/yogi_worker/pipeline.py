"""Orchestration for one photo job: claim, download, derive, checkpoint."""

from __future__ import annotations

import hashlib
import logging
import tempfile
from pathlib import Path

from yogi_worker.config import RECIPE
from yogi_worker.geocoding import reverse_geocode_label
from yogi_worker.imaging import build_social, build_variants, load_render
from yogi_worker.metadata import read_raf_metadata
from yogi_worker.repository import (
    StaleJob,
    checkpoint_metadata,
    checkpoint_social,
    checkpoint_variants,
    claim_job,
    finish_if_empty,
    load_photo,
    mark_failure,
)
from yogi_worker.storage import get_storage, sha256_file

log = logging.getLogger("yogi.worker")


def process_job(job_id: str) -> None:
    claimed = claim_job(job_id)
    if claimed is None:
        log.info("Job %s is not claimable; skipping", job_id)
        return

    log.info("Claimed job %s (photo %s, attempt %s)", job_id, claimed.photo_id, claimed.attempts)
    try:
        if not claimed.resources:
            finish_if_empty(claimed)
            return

        photo = load_photo(claimed.photo_id)
        if photo is None:
            raise RuntimeError("Photo row no longer exists")
        if photo.revision != claimed.photo_revision:
            raise RuntimeError("Job revision no longer matches the photo revision")
        render_key = photo.render_key
        if not render_key:
            raise RuntimeError("Photo has no rendered JPEG master")

        resources = claimed.resources
        storage = get_storage()
        with tempfile.TemporaryDirectory(prefix="yogi-") as tmp:
            tmpdir = Path(tmp)
            original_path = tmpdir / "original.RAF"
            render_path = tmpdir / "render.jpg"
            log.info("Downloading masters for job %s", job_id)
            storage.download_private(photo.original_key, original_path)
            storage.download_private(render_key, render_path)
            original_sha = sha256_file(original_path)
            render_sha = sha256_file(render_path)

            if "metadata" in resources:
                log.info("Reading RAF metadata for job %s", job_id)
                metadata = read_raf_metadata(original_path)
                geocoded_label = None
                gps = metadata.gps
                if gps is not None and not (photo.location_label or "").strip():
                    try:
                        geocoded_label = reverse_geocode_label(*gps)
                    except Exception:
                        # Reverse geocoding is optional; the coordinates remain
                        # usable as the public heading.
                        log.warning("Reverse geocoding failed for job %s", job_id, exc_info=True)
                    if geocoded_label:
                        log.info("Reverse-geocoded label for job %s: %s", job_id, geocoded_label)
                checkpoint_metadata(claimed, metadata, original_sha, render_sha, geocoded_label)
                log.info("Metadata checkpointed for job %s", job_id)

            image = load_render(render_path)
            try:
                width, height = image.size
                content_hash = hashlib.sha256(
                    f"{RECIPE}:{original_sha}:{render_sha}:{width}x{height}".encode()
                ).hexdigest()[:24]

                if "variants" in resources:
                    log.info("Encoding variants for job %s (%sx%s)", job_id, width, height)
                    records, uploads = build_variants(image, photo.slug, content_hash)
                    for upload in uploads:
                        storage.put_public(upload.key, upload.data, upload.content_type)
                    checkpoint_variants(claimed, width, height, content_hash, records)
                    log.info("Variants checkpointed for job %s", job_id)

                if "social" in resources:
                    log.info("Building social assets for job %s", job_id)
                    social = build_social(image, photo.slug, content_hash)
                    storage.put_public(
                        social.upload.key,
                        social.upload.data,
                        social.upload.content_type,
                    )
                    checkpoint_social(
                        claimed,
                        social.og,
                        social.lqip,
                        social.dominant_color,
                    )
                    log.info("Social assets checkpointed for job %s", job_id)
            finally:
                image.close()
    except StaleJob as error:
        log.info("Job %s abandoned: %s", job_id, error)
    except Exception as error:
        log.exception("Job %s failed on attempt %s", job_id, claimed.attempts)
        try:
            mark_failure(claimed, str(error))
        except Exception:
            log.exception("Could not record failure for job %s", job_id)
        raise
