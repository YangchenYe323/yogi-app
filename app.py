"""Modal deployment entry point.

Run from this workspace with:

    uv run modal deploy app.py
"""

from yogi_worker.modal_app import app

__all__ = ["app"]
