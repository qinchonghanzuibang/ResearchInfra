"""Reload-mode application factory configured by the local CLI."""

from __future__ import annotations

import os

from fastapi import FastAPI

from researchinfra.web.app import create_app


def create_app_from_env() -> FastAPI:
    """Create the reload child app from the validated parent CLI environment."""

    workspace = os.environ.get("RESEARCHINFRA_WORKSPACE")
    if not workspace:
        raise RuntimeError("RESEARCHINFRA_WORKSPACE is required for reload mode.")
    return create_app(workspace)
