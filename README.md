# yogi-app

Modal worker for the [Yogi](https://github.com/YangchenYe323/yogi) photograph gallery. It processes one `photo_jobs` row at a time: reads metadata from the RAF with ExifTool, encodes AVIF/WebP/OG derivatives from the rendered JPEG, uploads them to R2, and publishes the photo. The website triggers it after upload; a per-minute sweep catches missed or stale jobs.

## Requirements

- uv and Python 3.12
- Modal CLI
- PostgreSQL with the Yogi schema (use the direct, unpooled URL)
- The private and public R2 buckets used by the site

## Quick start

```bash
git clone https://github.com/YangchenYe323/yogi-app.git
cd yogi-app
uv sync --dev
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run pyright
```

## Configure and deploy

Create a Modal secret named `yogi-photo-worker` with:

- `DATABASE_URL` — direct/unpooled Postgres URL (geocoding holds a session-level advisory lock)
- `CLOUDFLARE_ACCOUNT_ID`
- `R2_PRIVATE_BUCKET`
- `R2_PUBLIC_BUCKET`
- `R2_ACCESS_KEY_ID`
- `R2_SECRET_ACCESS_KEY`
- `MODAL_TRIGGER_SECRET`

Deploy:

```bash
MODAL_IMAGE_BUILDER_VERSION=2025.06 uv run modal deploy app.py
```

Set the site's `MODAL_TRIGGER_URL` to the trigger URL printed by the deploy, and use the same `MODAL_TRIGGER_SECRET` in the site's environment.

The trigger endpoint accepts `POST` with the `x-yogi-secret` header and JSON body `{"job_id": "<uuid>"}`.

## Production

Pushes to `main` that touch worker code deploy through [`.github/workflows/deploy.yml`](.github/workflows/deploy.yml). The workflow runs lint, type checks, and tests, then deploys with:

```text
MODAL_APP_NAME=yogi-photo-worker-prod
MODAL_SECRET_NAME=yogi-photo-worker-prod
MODAL_TRIGGER_LABEL=yogi-prod-trigger
MODAL_IMAGE_BUILDER_VERSION=2025.06
```

Add `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET` as GitHub repository secrets. The app and the Modal secret must both be named as above.

The defaults for a manual/test deploy are the `yogi-photo-worker` app and secret with the `yogi-trigger` label.
