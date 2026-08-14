from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from researchinfra.application.storage import EditConflictError
from researchinfra.cli import run
from researchinfra.paper_workspace import PaperWorkspaceError, PaperWorkspaceService
from researchinfra.schemas import Paper
from researchinfra.web.app import create_app

EXAMPLE_WORKSPACE = Path(__file__).parents[1] / "examples" / "v1-loop"
PROJECT_ID = "project-evidence-loop"


@pytest.fixture
def paper_workspace(tmp_path: Path) -> tuple[Path, PaperWorkspaceService]:
    workspace = tmp_path / "workspace"
    shutil.copytree(EXAMPLE_WORKSPACE, workspace)
    return workspace, PaperWorkspaceService(workspace, writing_provider=None)


def test_paper_model_remains_compatible_with_library_cards() -> None:
    legacy = Paper.model_validate({"id": "paper-legacy", "title": "Legacy source"})
    assert legacy.project_id is None
    assert legacy.sections == []
    assert legacy.phase is None


def test_sections_patch_citations_checks_and_conflicts(
    paper_workspace: tuple[Path, PaperWorkspaceService],
) -> None:
    workspace, service = paper_workspace
    paper = service.initialize(PROJECT_ID, venue_profile_id="arxiv")
    assert paper.phase == "drafting"
    sections = service.sections(PROJECT_ID)
    assert {item.title for item in sections} >= {"Abstract", "Introduction", "Conclusion"}
    markdown = next(path for path in paper.source_files if path.endswith("main.md"))
    source = (workspace / markdown).read_text(encoding="utf-8")

    insufficient = service.propose_patch(
        PROJECT_ID,
        target_file=markdown,
        action="result_paragraph",
        instruction="State a result that is not present.",
    )
    assert insufficient.status == "insufficient_evidence"
    assert (workspace / markdown).read_text(encoding="utf-8") == source

    insertion = source.index("## Introduction") + len("## Introduction")
    patch = service.propose_patch(
        PROJECT_ID,
        target_file=markdown,
        action="manual",
        start_char=insertion,
        end_char=insertion,
        proposed_text="\n\nThis is explicitly reviewed fixture prose.",
    )
    assert service.patch_diff(patch)
    accepted, revision = service.accept_patch(PROJECT_ID, patch.id)
    assert accepted.status == "accepted"
    assert revision.patch_id == patch.id
    assert "fixture prose" in (workspace / markdown).read_text(encoding="utf-8")

    rejected = service.propose_patch(
        PROJECT_ID,
        target_file=markdown,
        action="manual",
        start_char=0,
        end_char=0,
        proposed_text="SHOULD NOT APPEAR",
    )
    service.reject_patch(PROJECT_ID, rejected.id)
    assert "SHOULD NOT APPEAR" not in (workspace / markdown).read_text(encoding="utf-8")

    citation = service.create_citation_from_source(
        PROJECT_ID, "src-demo-source", key="DemoSource2026"
    )
    before = service.workspace_state(PROJECT_ID)["source_files"]
    current_hash = next(
        item["content_hash"] for item in before if item["relative_path"] == markdown
    )
    current = (workspace / markdown).read_text(encoding="utf-8")
    inserted = service.insert_citation(
        PROJECT_ID,
        target_file=markdown,
        key=citation.key,
        offset=len(current),
        expected_hash=current_hash,
    )
    assert inserted["inserted"] == "[@DemoSource2026]"
    assert service.refresh_citations(PROJECT_ID)[0].occurrences
    with pytest.raises(EditConflictError):
        service.insert_citation(
            PROJECT_ID,
            target_file=markdown,
            key=citation.key,
            offset=0,
            expected_hash=current_hash,
        )

    report = service.run_checks(PROJECT_ID)
    assert {item.category for item in report.findings} == {
        "Evidence",
        "Claims",
        "Experiments",
        "Numbers",
        "Citations",
        "Tables",
        "Figures",
        "Structure",
        "Terminology",
        "Anonymity",
        "Build",
        "Venue",
    }
    assert any(item.status == "unavailable" for item in report.findings)


def test_review_revision_snapshot_package_and_security(
    paper_workspace: tuple[Path, PaperWorkspaceService],
) -> None:
    workspace, service = paper_workspace
    service.initialize(PROJECT_ID)
    preview = service.preview_review(
        reviewer_label="Reviewer 1",
        content=(
            "- The result needs evidence from an experiment.\n"
            "- Clarify the limitation without making a new claim.\n"
            "<script>alert('untrusted')</script>"
        ),
        source_format="markdown",
    )
    assert len(preview["candidates"]) == 2
    review = service.import_review(
        PROJECT_ID,
        reviewer_label=preview["reviewer_label"],
        overall_review=preview["overall_review"],
        source_format="markdown",
        accepted_concerns=[{**preview["candidates"][0], "accepted": True}],
    )
    concern = service.update_concern(
        PROJECT_ID,
        review.id,
        review.concerns[0].id,
        {
            "experiment_ids": ["experiment-evidence-loop-001"],
            "status": "experiment_required",
            "planned_action": "Run and review the fixture experiment.",
        },
    )
    assert concern.experiment_ids == ["experiment-evidence-loop-001"]

    with pytest.raises(PaperWorkspaceError, match="explicit confirmation"):
        service.create_snapshot(PROJECT_ID, phase="anonymous_submission", confirmed=False)
    service.transition_phase(PROJECT_ID, "anonymous_submission", confirmed=True)
    snapshot = service.create_snapshot(PROJECT_ID, phase="anonymous_submission", confirmed=True)
    assert snapshot.source_files
    diff = service.revision_diff(PROJECT_ID, snapshot.id)
    assert not any(item["changed"] for item in diff["files"])

    package_dir, zip_path, manifest = service.create_package(
        PROJECT_ID, phase="anonymous_submission", confirmed=True
    )
    assert package_dir.is_dir() and zip_path.is_file()
    assert manifest["snapshot_id"]
    assert all(".git" not in item["package_path"] for item in manifest["files"])
    assert all(".env" not in item["package_path"] for item in manifest["files"])

    paper = service.get_paper(PROJECT_ID)
    service.update_paper(
        PROJECT_ID,
        {
            "paper_authors": [{"name": "Fixture Author", "affiliation_ids": []}],
            "anonymous": True,
        },
    )
    service.transition_phase(PROJECT_ID, "camera_ready", confirmed=True)
    assert service.get_paper(PROJECT_ID).anonymous is False
    assert paper.id == service.get_paper(PROJECT_ID).id


def test_path_and_package_escape_guards(
    paper_workspace: tuple[Path, PaperWorkspaceService],
) -> None:
    workspace, service = paper_workspace
    paper = service.initialize(PROJECT_ID)
    markdown = next(path for path in paper.source_files if path.endswith("main.md"))
    state = service.workspace_state(PROJECT_ID)
    source_hash = next(
        item["content_hash"] for item in state["source_files"] if item["relative_path"] == markdown
    )
    with pytest.raises(PaperWorkspaceError, match="inside its project"):
        service.propose_patch(
            PROJECT_ID,
            target_file=".researchinfra/workspace.yaml",
            action="manual",
            proposed_text="no",
        )
    with pytest.raises(PaperWorkspaceError, match="not registered"):
        service.insert_citation(
            PROJECT_ID,
            target_file=markdown,
            key="missing",
            offset=0,
            expected_hash=source_hash,
        )
    with pytest.raises(PaperWorkspaceError, match="Unsafe LaTeX include"):
        service._resolve_include(PROJECT_ID, "../../.env")
    outside = workspace.parent / "outside.png"
    outside.write_bytes(b"not-an-image")
    with pytest.raises(PaperWorkspaceError, match="Unsafe figure path"):
        service._resolve_asset_reference(PROJECT_ID, workspace / markdown, "../../outside.png")


def test_typed_paper_review_api_and_remote_build_restriction(
    paper_workspace: tuple[Path, PaperWorkspaceService],
) -> None:
    workspace, _service = paper_workspace
    preferences = workspace.parent / "preferences"
    with TestClient(create_app(workspace, preferences_dir=preferences)) as client:
        initialized = client.post(
            f"/api/v1/projects/{PROJECT_ID}/paper/init", json={"venue": "arxiv"}
        )
        assert initialized.status_code == 200
        state = client.get(f"/api/v1/projects/{PROJECT_ID}/paper")
        assert state.status_code == 200
        assert state.json()["item"]["sections"]
        checked = client.post(f"/api/v1/projects/{PROJECT_ID}/paper/check")
        assert checked.status_code == 200
        preview = client.post(
            f"/api/v1/projects/{PROJECT_ID}/reviews/preview",
            json={
                "reviewer_label": "Reviewer A",
                "content": "- Please clarify the fixture limitation.",
                "source_format": "markdown",
            },
        )
        assert preview.status_code == 200
        candidate = preview.json()["item"]["candidates"][0]
        imported = client.post(
            f"/api/v1/projects/{PROJECT_ID}/reviews",
            json={
                "reviewer_label": "Reviewer A",
                "overall_review": "Fixture review",
                "source_format": "markdown",
                "accepted_concerns": [candidate],
            },
        )
        assert imported.status_code == 201
        search = client.get(
            "/api/v1/search", params={"q": "fixture limitation", "project_id": PROJECT_ID}
        )
        assert search.status_code == 200
        assert any(item["object_type"] == "review_concern" for item in search.json()["items"])
        graph = client.get("/api/v1/evidence-graph", params={"project_id": PROJECT_ID}).json()
        graph_types = {item["type"] for item in graph["nodes"]}
        assert {"workspace_paper", "draft_section", "review", "review_concern"} <= graph_types

    with TestClient(
        create_app(
            workspace,
            execution_enabled=False,
            preferences_dir=preferences,
        )
    ) as remote_client:
        blocked = remote_client.post(f"/api/v1/projects/{PROJECT_ID}/paper/build")
        assert blocked.status_code == 403


def test_paper_submission_cli_requires_confirmation(
    paper_workspace: tuple[Path, PaperWorkspaceService], capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, service = paper_workspace
    service.initialize(PROJECT_ID)
    assert (
        run(
            [
                "submission",
                "check",
                "--project",
                PROJECT_ID,
                "--workspace",
                str(workspace),
            ]
        )
        == 0
    )
    assert "Paper Check" in capsys.readouterr().out
    assert (
        run(
            [
                "submission",
                "package",
                "--project",
                PROJECT_ID,
                "--workspace",
                str(workspace),
                "--phase",
                "anonymous_submission",
            ]
        )
        == 2
    )
    assert "explicit confirmation" in capsys.readouterr().err
