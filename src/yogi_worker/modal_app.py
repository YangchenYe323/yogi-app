"""Modal wiring: the processing function, HTTP trigger, and cron sweep."""

from __future__ import annotations

import hmac
import os
import uuid

import modal
from fastapi import HTTPException, Request

from yogi_worker.config import MODAL_APP_NAME, MODAL_TRIGGER_LABEL, WORKER_SECRET_NAME
from yogi_worker.pipeline import process_job
from yogi_worker.repository import sweep_jobs

worker_secret = modal.Secret.from_name(WORKER_SECRET_NAME)

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("libimage-exiftool-perl")
    .pip_install(
        "pillow==13.0.0",
        "boto3>=1.40,<2",
        "psycopg[binary]>=3.2,<4",
        "fastapi[standard]",
    )
    .add_local_python_source("yogi_worker")
)

app = modal.App(MODAL_APP_NAME, include_source=True)


@app.function(
    name="process_job",
    image=image,
    secrets=[worker_secret],
    timeout=900,
    max_containers=4,
)
def process_job_modal(job_id: str) -> None:
    process_job(job_id)


@app.function(
    name="trigger",
    image=image,
    secrets=[worker_secret],
    timeout=60,
)
@modal.fastapi_endpoint(method="POST", label=MODAL_TRIGGER_LABEL)
async def trigger(request: Request) -> dict[str, bool]:
    expected = os.environ.get("MODAL_TRIGGER_SECRET", "")
    provided = request.headers.get("x-yogi-secret", "")
    if not expected or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Expected a JSON body") from None

    job_id = body.get("job_id") if isinstance(body, dict) else None
    if not isinstance(job_id, str):
        raise HTTPException(status_code=400, detail="job_id is required")
    try:
        uuid.UUID(job_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="job_id must be a UUID") from None

    await process_job_modal.spawn.aio(job_id)
    return {"queued": True}


@app.function(
    name="sweep",
    image=image,
    secrets=[worker_secret],
    schedule=modal.Cron("* * * * *"),
    timeout=120,
)
def sweep() -> int:
    job_ids = sweep_jobs()
    for job_id in job_ids:
        process_job_modal.spawn(job_id)
    return len(job_ids)
