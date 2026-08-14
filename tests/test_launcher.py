from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from researchinfra.application.preferences import ApplicationPreferences
from researchinfra.web.app import create_app
from researchinfra.web.session import LauncherDisabledError, WorkbenchSession
from researchinfra.workspace import init_workspace


def test_recent_workspace_preferences_are_bounded_and_removable(tmp_path: Path) -> None:
    preferences = ApplicationPreferences(tmp_path / "preferences")
    for index in range(14):
        workspace = tmp_path / f"workspace-{index}"
        workspace.mkdir()
        preferences.remember_workspace(workspace, name=f"Workspace {index}")
    recent = preferences.recent_workspaces()
    assert len(recent) == 12
    assert recent[0]["name"] == "Workspace 13"
    preferences.remove_recent(recent[0]["path"])
    assert all(item["name"] != "Workspace 13" for item in preferences.recent_workspaces())
    assert set(json.loads(preferences.path.read_text())) == {"recent_workspaces"}


def test_launcher_create_open_switch_and_invalid_path(tmp_path: Path) -> None:
    preferences = tmp_path / "preferences"
    with TestClient(create_app(preferences_dir=preferences)) as client:
        status = client.get("/api/v1/launcher/status")
        assert status.status_code == 200
        assert status.json()["item"]["selected"] is None
        assert client.get("/api/v1/dashboard").status_code == 409

        workspace = tmp_path / "created"
        created = client.post(
            "/api/v1/launcher/workspaces",
            json={"path": str(workspace), "name": "Created Workspace"},
        )
        assert created.status_code == 201
        assert created.json()["item"]["name"] == "Created Workspace"
        assert client.get("/api/v1/onboarding").json()["item"]["empty"] is True

        switched = client.post("/api/v1/launcher/switch")
        assert switched.json()["item"]["selected"] is None
        reopened = client.post("/api/v1/launcher/open", json={"path": str(workspace)})
        assert reopened.status_code == 200
        assert client.get("/api/v1/workspace").json()["workspace_path"] == "."

        invalid = client.post("/api/v1/launcher/open", json={"path": str(tmp_path / "missing")})
        assert invalid.status_code == 400


def test_remote_bound_session_hides_paths_and_disables_launcher(tmp_path: Path) -> None:
    workspace = init_workspace(tmp_path / "workspace", name="Remote Workspace").path
    session = WorkbenchSession(
        workspace,
        launcher_enabled=False,
        preferences=ApplicationPreferences(tmp_path / "preferences"),
    )
    status = session.status()
    assert status["recent"] == []
    assert status["selected"] == {"name": "Remote Workspace"}
    with pytest.raises(LauncherDisabledError):
        session.switch()

    with TestClient(
        create_app(
            workspace,
            launcher_enabled=False,
            preferences_dir=tmp_path / "preferences-api",
        )
    ) as client:
        body = client.get("/api/v1/launcher/status").json()["item"]
        assert body["recent"] == []
        assert "path" not in body["selected"]
        assert client.post("/api/v1/launcher/switch").status_code == 403
