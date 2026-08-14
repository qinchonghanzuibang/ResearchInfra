from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from researchinfra.discovery import Inbox
from researchinfra.schemas import InboxItem
from researchinfra.web.app import create_app
from researchinfra.workspace import WorkspaceError
from researchinfra.workspace_files import WorkspaceDataError, write_yaml

EXAMPLE_WORKSPACE = Path(__file__).parents[1] / "examples" / "v1-loop"
PROJECT_ID = "project-evidence-loop"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    target = tmp_path / "workspace"
    shutil.copytree(EXAMPLE_WORKSPACE, target)
    Inbox(target).add_many(
        [
            InboxItem(
                id="inbox-promote",
                feed_id="feed-test",
                type="paper",
                title="Promote this paper",
                url="https://example.test/promote",
            ),
            InboxItem(
                id="inbox-skip",
                feed_id="feed-test",
                type="web",
                title="Skip this page",
                url="https://example.test/skip",
            ),
        ]
    )
    return target


@pytest.fixture
def client(workspace: Path):  # type: ignore[no-untyped-def]
    with TestClient(
        create_app(workspace, preferences_dir=workspace.parent / "preferences")
    ) as test_client:
        yield test_client


def test_health_dashboard_project_library_search_graph_and_spa(client: TestClient) -> None:
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["index"]["state"] == "ready"

    dashboard = client.get("/api/v1/dashboard").json()
    assert dashboard["active_projects"][0]["id"] == PROJECT_ID
    assert len(dashboard["unprocessed_inbox"]) == 2

    project = client.get(f"/api/v1/projects/{PROJECT_ID}").json()["item"]
    assert project["project"]["title"] == "Evidence Loop"
    assert project["results"]["metrics"][0]["run_id"] == "run-0001"
    assert client.get("/api/v1/sources/src-demo-source").status_code == 200
    assert client.get("/api/v1/documents/doc-demo-source/text").status_code == 200
    assert client.get("/api/v1/sources").json()["total"] == 1
    assert client.get("/api/v1/documents").json()["total"] == 1

    search = client.get("/api/v1/search", params={"q": "evidence"}).json()
    assert search["total"] > 0
    assert all(item["relative_path"] for item in search["items"])
    graph = client.get("/api/v1/evidence-graph").json()
    assert {"src-demo-source", "doc-demo-source", PROJECT_ID} <= {
        item["id"] for item in graph["nodes"]
    }

    root = client.get("/")
    assert root.status_code == 200
    assert '<div id="root"></div>' in root.text
    assert client.get(f"/projects/{PROJECT_ID}").status_code == 200
    assert client.get("/assets/does-not-exist.js").status_code == 404


def test_plugin_doctor_migration_backup_and_restore_api(
    client: TestClient, workspace: Path, tmp_path: Path
) -> None:
    plugins = client.get("/api/v1/plugins")
    assert plugins.status_code == 200
    assert "reference-importer" in {item["id"] for item in plugins.json()["items"]}
    enabled = client.post("/api/v1/plugins/reference-importer/enable")
    assert enabled.json()["item"]["state"] == "enabled"
    configured = client.put(
        "/api/v1/plugins/reference-importer/config",
        json={
            "workspace": {"mode": "preview"},
            "user": {},
            "secret_environment": {},
        },
    )
    assert configured.status_code == 200
    assert configured.json()["item"]["configuration"]["workspace"] == {"mode": "preview"}
    assert client.post("/api/v1/plugins/reference-importer/test").json()["item"]["state"] == "ready"

    doctor = client.get("/api/v1/doctor").json()["item"]
    assert doctor["mutated"] is False
    assert set(doctor["counts"]) == {"healthy", "warning", "error", "unavailable"}
    preview = client.get("/api/v1/migrations/preview").json()["item"]
    assert preview["current_schema"] == "0.1"
    assert preview["mutated"] is False
    assert client.post("/api/v1/migrations", json={"confirmed": False}).status_code == 400
    migrated = client.post("/api/v1/migrations", json={"confirmed": True})
    assert migrated.status_code == 200
    assert migrated.json()["item"]["status"] == "completed"

    archive = tmp_path / "api-backup.zip"
    backup = client.post(
        "/api/v1/backups",
        json={"output": str(archive), "confirmed": True},
    )
    assert backup.status_code == 200
    assert backup.json()["item"]["schema_version"] == "0.2"
    destination = tmp_path / "api-restored"
    restore_preview = client.post(
        "/api/v1/restore/preview",
        json={"archive": str(archive), "destination": str(destination)},
    )
    assert restore_preview.json()["item"]["conflict_count"] == 0
    restored = client.post(
        "/api/v1/restore",
        json={
            "archive": str(archive),
            "destination": str(destination),
            "confirmed": True,
            "overwrite": False,
            "migrate": True,
        },
    )
    assert restored.status_code == 200
    assert restored.json()["item"]["verified"] is True
    assert (destination / ".researchinfra" / "workspace.yaml").is_file()


def test_inbox_mutations_persist_canonical_state(client: TestClient, workspace: Path) -> None:
    promoted = client.post("/api/v1/inbox/inbox-promote/promote")
    skipped = client.post("/api/v1/inbox/inbox-skip/skip")

    assert promoted.status_code == 200
    assert promoted.json()["item"]["title"] == "Promote this paper"
    assert skipped.json()["item"]["status"] == "skipped"
    inbox_data = yaml.safe_load((workspace / ".researchinfra" / "inbox.yaml").read_text())
    statuses = {item["id"]: item["status"] for item in inbox_data["items"]}
    assert statuses == {"inbox-promote": "saved", "inbox-skip": "skipped"}
    sources = yaml.safe_load((workspace / ".researchinfra" / "sources.yaml").read_text())
    assert any(item["title"] == "Promote this paper" for item in sources["sources"])


def test_source_extract_project_update_and_run_registry(
    client: TestClient, workspace: Path
) -> None:
    source = client.post(
        "/api/v1/sources",
        json={
            "target": "sources/demo-source.md",
            "source_type": "note",
            "title": "Updated demo source",
            "tags": ["gui"],
        },
    )
    assert source.status_code == 201
    source_id = source.json()["item"]["id"]
    extracted = client.post(f"/api/v1/sources/{source_id}/extract")
    assert extracted.status_code == 200
    assert extracted.json()["item"]["extraction_status"] == "succeeded"

    updated = client.patch(
        f"/api/v1/projects/{PROJECT_ID}",
        json={
            "research_question": "Can the GUI preserve canonical state?",
            "owner": "local researcher",
            "next_actions": ["Inspect the saved YAML"],
        },
    )
    assert updated.status_code == 200
    assert updated.json()["item"]["owner"] == "local researcher"
    project_data = yaml.safe_load(
        (workspace / "projects" / "evidence-loop" / "project.yaml").read_text()
    )
    assert project_data["research_question"] == "Can the GUI preserve canonical state?"
    assert project_data["papers"] == ["paper-demo-source"]

    run = client.post(
        f"/api/v1/projects/{PROJECT_ID}/runs",
        json={
            "experiment_id": "experiment-evidence-loop-001",
            "metrics": {"gui_smoke": "passed"},
        },
    )
    assert run.status_code == 201
    assert run.json()["item"]["id"] == "run-0002"
    results = client.get(f"/api/v1/projects/{PROJECT_ID}/results").json()["item"]
    assert any(item["name"] == "gui_smoke" for item in results["metrics"])
    assert (
        client.get(
            f"/api/v1/projects/{PROJECT_ID}/experiments/experiment-evidence-loop-001"
        ).status_code
        == 200
    )
    assert client.get(f"/api/v1/projects/{PROJECT_ID}/runs/run-0002").status_code == 200
    assert client.get(f"/api/v1/projects/{PROJECT_ID}/runs").json()["total"] == 2


def test_project_creation_and_update(client: TestClient, workspace: Path) -> None:
    created = client.post("/api/v1/projects", json={"name": "GUI Research Project"})
    assert created.status_code == 201
    project_id = created.json()["item"]["id"]
    updated = client.patch(
        f"/api/v1/projects/{project_id}",
        json={
            "thesis": "Canonical files survive every interface.",
            "status": "active",
        },
    )
    assert updated.status_code == 200
    assert updated.json()["item"]["thesis"] == "Canonical files survive every interface."
    project_path = workspace / "projects" / "gui-research-project" / "project.yaml"
    assert yaml.safe_load(project_path.read_text())["status"] == "active"


def test_paper_initialization_checks_and_confirmed_packaging(client: TestClient) -> None:
    unconfirmed = client.post(
        f"/api/v1/projects/{PROJECT_ID}/paper-package",
        json={"venue": "arxiv", "phase": "arxiv", "confirmed": False},
    )
    assert unconfirmed.status_code == 400
    assert "explicit confirmation" in unconfirmed.json()["error"]["message"]

    initialized = client.post(f"/api/v1/projects/{PROJECT_ID}/paper/init", json={"venue": "arxiv"})
    assert initialized.status_code == 200
    checked = client.post(f"/api/v1/projects/{PROJECT_ID}/paper-check?venue=arxiv")
    assert checked.status_code == 200
    report = client.get(f"/api/v1/projects/{PROJECT_ID}/paper-check/report?venue=arxiv")
    assert report.status_code == 200
    assert "Paper Check" in report.json()["item"]["content"]

    packaged = client.post(
        f"/api/v1/projects/{PROJECT_ID}/paper-package",
        json={"venue": "arxiv", "phase": "arxiv", "confirmed": True},
    )
    assert packaged.status_code == 200
    assert packaged.json()["item"]["zip_path"].endswith("arxiv.zip")


def test_agent_shell_execution_requires_confirmation(client: TestClient) -> None:
    task = client.post(
        f"/api/v1/projects/{PROJECT_ID}/agents",
        json={"task_type": "writing", "title": "Review evidence"},
    ).json()["item"]
    response = client.post(
        f"/api/v1/projects/{PROJECT_ID}/agents/{task['id']}/run",
        json={"backend": "shell", "dry_run": False, "confirmed": False},
    )
    assert response.status_code == 400
    assert "explicit confirmation" in response.json()["error"]["message"]


def test_exact_evidence_claim_attachment_and_conservative_check(
    client: TestClient, workspace: Path
) -> None:
    text = client.get("/api/v1/documents/doc-demo-source/text").json()["item"]["text"]
    quote = "It intentionally contains no benchmark result"
    start = text.index(quote)
    evidence_response = client.post(
        "/api/v1/evidence",
        json={
            "source_id": "src-demo-source",
            "document_id": "doc-demo-source",
            "quote": quote,
            "start_char": start,
            "end_char": start + len(quote),
            "project_ids": [PROJECT_ID],
            "tags": ["exact-selection"],
        },
    )
    assert evidence_response.status_code == 201
    evidence = evidence_response.json()["item"]
    stored = yaml.safe_load(
        (workspace / "memory" / "evidence" / f"{evidence['id']}.yaml").read_text()
    )
    assert stored["quote"] == quote
    assert stored["start_char"] == start

    bad_quote = client.post(
        "/api/v1/evidence",
        json={
            "source_id": "src-demo-source",
            "document_id": "doc-demo-source",
            "quote": "fabricated selection",
        },
    )
    assert bad_quote.status_code == 400

    claim_response = client.post(
        f"/api/v1/projects/{PROJECT_ID}/claims",
        json={"text": "The GUI preserves every scientific conclusion."},
    )
    claim_id = claim_response.json()["item"]["id"]
    attached = client.post(
        f"/api/v1/projects/{PROJECT_ID}/claims/{claim_id}/evidence",
        json={
            "kind": "evidence_span",
            "reference": evidence["id"],
            "relationship": "supports",
        },
    )
    assert attached.status_code == 200
    claims = client.get(f"/api/v1/projects/{PROJECT_ID}/claims").json()["items"]
    managed = next(item for item in claims if item["id"] == claim_id)
    assert managed["support_state"] == "partial"
    assert any("human verification" in warning for warning in managed["warnings"])

    graph = client.get("/api/v1/evidence-graph", params={"project_id": PROJECT_ID}).json()
    assert any(
        edge["source"] == evidence["id"] and edge["target"] == claim_id for edge in graph["edges"]
    )
    detached = client.delete(
        f"/api/v1/projects/{PROJECT_ID}/claims/{claim_id}/evidence/evidence_span/{evidence['id']}"
    )
    assert detached.status_code == 200


def test_draft_edits_use_hashes_atomic_writes_and_metadata_only_audit(
    client: TestClient, workspace: Path
) -> None:
    relative_path = "projects/evidence-loop/draft/outline.md"
    current = client.get("/api/v1/drafts/file", params={"path": relative_path}).json()["item"]
    secret_content = current["content"] + "\nTOP_SECRET_DRAFT_VALUE\n"
    saved = client.put(
        "/api/v1/drafts/file",
        params={"path": relative_path},
        json={"content": secret_content, "expected_hash": current["content_hash"]},
    )
    assert saved.status_code == 200
    assert (workspace / relative_path).read_text() == secret_content
    conflict = client.put(
        "/api/v1/drafts/file",
        params={"path": relative_path},
        json={"content": "stale overwrite", "expected_hash": current["content_hash"]},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "edit_conflict"
    audit = (workspace / ".researchinfra" / "audit.jsonl").read_text()
    assert "TOP_SECRET_DRAFT_VALUE" not in audit
    assert relative_path in audit


def test_path_traversal_symlink_escape_and_error_redaction(
    client: TestClient, workspace: Path, tmp_path: Path
) -> None:
    traversal = client.get("/api/v1/drafts/file", params={"path": "../../outside.md"})
    assert traversal.status_code == 400
    assert str(workspace) not in traversal.text

    outside = tmp_path / "outside.md"
    outside.write_text("outside", encoding="utf-8")
    link = workspace / "projects" / "evidence-loop" / "draft" / "escape.md"
    link.symlink_to(outside)
    escaped = client.get(
        "/api/v1/drafts/file",
        params={"path": "projects/evidence-loop/draft/escape.md"},
    )
    assert escaped.status_code == 400
    assert str(outside) not in escaped.text


def test_malformed_yaml_has_structured_recovery_error(workspace: Path) -> None:
    (workspace / ".researchinfra" / "sources.yaml").write_text(
        "sources: [unterminated", encoding="utf-8"
    )
    with TestClient(
        create_app(workspace, preferences_dir=workspace.parent / "preferences")
    ) as test_client:
        response = test_client.get("/api/v1/sources")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "malformed_workspace_file"
    assert "restore it from git" in response.json()["error"]["message"]
    assert str(workspace) not in response.text


def test_settings_never_return_secret_values(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "DO_NOT_EXPOSE_THIS_VALUE")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://secret-host.invalid/v1")
    response = client.get("/api/v1/settings")
    assert response.status_code == 200
    assert "DO_NOT_EXPOSE_THIS_VALUE" not in response.text
    assert "secret-host.invalid" not in response.text


def test_external_file_change_is_searchable_without_manual_rebuild(
    client: TestClient, workspace: Path
) -> None:
    external = workspace / "memory" / "ideas" / "external-note.md"
    external.write_text("# External note\n\nquasar-index-refresh-token\n", encoding="utf-8")
    response = client.get("/api/v1/search", params={"q": "quasar-index-refresh-token"})
    assert response.status_code == 200
    assert any(
        item["relative_path"].endswith("external-note.md") for item in response.json()["items"]
    )


def test_atomic_write_failure_leaves_original_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "canonical.yaml"
    target.write_text("state: original\n", encoding="utf-8")

    def fail_replace(_source: str, _target: Path) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr("researchinfra.workspace_files.os.replace", fail_replace)
    with pytest.raises(WorkspaceDataError, match="atomically write"):
        write_yaml(target, {"state": "replacement"})
    assert target.read_text(encoding="utf-8") == "state: original\n"
    assert not list(tmp_path.glob(".canonical.yaml.*.tmp"))


def test_workspace_startup_rejects_invalid_directory(tmp_path: Path) -> None:
    with pytest.raises(WorkspaceError, match="Workspace config not found"):
        create_app(tmp_path)
