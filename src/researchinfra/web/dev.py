"""Reload-mode application factory configured by the local CLI."""

from __future__ import annotations

import os

from fastapi import FastAPI

from researchinfra.web.app import create_app


def create_app_from_env() -> FastAPI:
    """Create the reload child app from the validated parent CLI environment."""

    workspace = os.environ.get("RESEARCHINFRA_WORKSPACE") or None
    launcher_enabled = os.environ.get("RESEARCHINFRA_LAUNCHER_ENABLED", "1") == "1"
    execution_enabled = os.environ.get("RESEARCHINFRA_EXECUTION_ENABLED", "1") == "1"
    preferences_dir = os.environ.get("RESEARCHINFRA_PREFERENCES_DIR") or None
    return create_app(
        workspace,
        launcher_enabled=launcher_enabled,
        execution_enabled=execution_enabled,
        preferences_dir=preferences_dir,
    )
