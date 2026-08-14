from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from researchinfra.application.services import ResearchWorkbench
from researchinfra.experiment_tracking import ExperimentTracker
from researchinfra.paper_workspace import PaperWorkspaceService
from researchinfra.sources import SourceRegistry
from researchinfra.workflows import ExperimentService, ProjectService
from researchinfra.workspace import init_workspace


def test_complete_reproducible_experiment_dogfood(tmp_path: Path) -> None:
    """Exercise the real CPU product loop, including stale propagation and recovery."""

    workspace = tmp_path / "workspace"
    init_workspace(workspace)
    project, project_path = ProjectService(workspace).create(name="Dogfood Experiment")
    ExperimentService(workspace).plan(project.id)
    experiment_id = ProjectService(workspace).get(project.id).experiments[0]
    shutil.copy2(Path(__file__).parent / "fixtures" / "mini_experiment.py", project_path)
    subprocess.run(["git", "init"], cwd=project_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "dogfood@example.test"], cwd=project_path, check=True
    )
    subprocess.run(
        ["git", "config", "user.name", "ResearchInfra Dogfood"], cwd=project_path, check=True
    )
    subprocess.run(["git", "add", "."], cwd=project_path, check=True)
    subprocess.run(["git", "commit", "-m", "dogfood fixture"], cwd=project_path, check=True)

    tracker = ExperimentTracker(workspace)
    successful = []
    for seed in (1, 2, 3):
        run = tracker.launch(
            project_id=project.id,
            experiment_id=experiment_id,
            run_id=f"run-seed-{seed}",
            argv=[
                sys.executable,
                "mini_experiment.py",
                "--seed",
                str(seed),
                "--metrics",
                f"metrics-{seed}.jsonl",
                "--artifact",
                f"artifact-{seed}.txt",
            ],
            working_directory=".",
            confirmed=True,
            seed=seed,
            config_family="tiny-model",
            baseline_id="baseline" if seed == 1 else None,
            ablation_id="treatment" if seed > 1 else None,
            metrics_paths=[f"metrics-{seed}.jsonl"],
            artifact_paths=[f"artifact-{seed}.txt"],
            wait=True,
        )
        assert run.status == "completed"
        assert run.git and run.git.head_sha
        assert run.runtime_environment and run.runtime_environment.python_version
        assert run.artifact_manifest and run.artifact_manifest[0].sha256
        successful.append(run)

    assert not successful[0].git.dirty
    assert successful[1].git.dirty

    failed = tracker.launch(
        project_id=project.id,
        experiment_id=experiment_id,
        run_id="run-intentional-failure",
        argv=[sys.executable, "mini_experiment.py", "--seed", "9", "--fail"],
        working_directory=".",
        confirmed=True,
        wait=True,
    )
    assert failed.status == "failed"
    assert "intentional failure" in "\n".join(
        tracker.log_lines(project.id, failed.id, stream="stderr")["lines"]
    )

    group = tracker.create_group(
        project_id=project.id,
        group_id="group-three-seeds",
        name="Three deterministic seeds",
        run_ids=[item.id for item in successful],
        purpose="seeds",
        matching_dimensions=["config_family"],
    )
    aggregate = tracker.aggregate(project.id, run_ids=group.run_ids, metric="score")
    assert aggregate.count == 3 and aggregate.mean == pytest.approx(0.72)
    comparison = tracker.compare(
        project.id,
        left_run_ids=[successful[0].id],
        right_run_ids=[successful[1].id, successful[2].id],
        metric="score",
    )
    assert comparison.difference == pytest.approx(0.015)
    assert comparison.warning

    analysis = tracker.create_analysis(
        project_id=project.id,
        analysis_id="analysis-dogfood",
        title="Dogfood seed analysis",
        run_ids=group.run_ids,
        metric="score",
        grouping=["config_family"],
    )
    table = tracker.generate_table(
        project_id=project.id,
        analysis_id=analysis.id,
        table_id="table-dogfood",
        title="Dogfood seed table",
    )
    figure = tracker.generate_figure(
        project_id=project.id,
        analysis_id=analysis.id,
        figure_id="figure-dogfood",
        title="Dogfood seed figure",
        plot_type="errorbar",
    )
    assert table.cell_provenance and figure.output_artifact and figure.output_artifact.sha256

    workbench = ResearchWorkbench(workspace)
    claim = workbench.create_claim(project.id, text="The selected score is 0.72.")
    workbench.attach_evidence(claim.id, kind="run", reference=successful[1].id)
    assert workbench.numeric_check_for_claim(project.id, claim.id)["status"] == "match"
    workbench.attach_evidence(claim.id, kind="table", reference=table.id)

    source = tracker.get_run(project.id, successful[1].id, reconcile=False)
    tracker.save_run(project.id, source.model_copy(update={"metrics": {"score": 0.99}}))
    stale = tracker.inspect_stale(project.id)
    assert any(item["id"] == table.id and item["stale"] for item in stale["tables"])
    assert any(item["claim_id"] == claim.id for item in stale["affected_claims"])

    tracker.regenerate_analysis(project.id, analysis.id)
    table = tracker.generate_table(
        project_id=project.id,
        analysis_id=analysis.id,
        table_id=table.id,
        title=table.title,
    )
    figure = tracker.generate_figure(
        project_id=project.id,
        analysis_id=analysis.id,
        figure_id=figure.id,
        title=figure.title,
        plot_type="errorbar",
    )
    current = tracker.inspect_stale(project.id)
    assert not any(item["stale"] for item in current["analyses"])
    assert not any(item["stale"] for item in current["tables"])
    assert not any(item["stale"] for item in current["figures"])

    # Continue the same canonical objects through the complete paper lifecycle.
    sources = SourceRegistry(workspace)
    source_one = sources.add(
        "https://example.test/dogfood-one",
        source_id="src-dogfood-one",
        source_type="paper",
        title="Dogfood Source One",
        authors=["Fixture Author"],
        year=2025,
        doi="10.0000/dogfood.one",
    )
    sources.add(
        "https://example.test/dogfood-two",
        source_id="src-dogfood-two",
        source_type="paper",
        title="Dogfood Source Two",
        authors=["Fixture Author"],
        year=2024,
        arxiv_id="2401.00001",
    )
    paper_service = PaperWorkspaceService(workspace, writing_provider=None)
    paper = paper_service.initialize(project.id, venue_profile_id="arxiv")
    paper = paper_service.update_paper(project.id, {"claims": [claim.id]})
    markdown = next(path for path in paper.source_files if path.endswith("main.md"))
    source_file = workspace / markdown
    original_hash = next(
        item["content_hash"]
        for item in paper_service.workspace_state(project.id)["source_files"]
        if item["relative_path"] == markdown
    )
    dogfood_text = (
        "# Dogfood Paper\n\n## Results\n\n"
        f"{claim.text}\n\n## Limitations\n\nThis is testing-only fixture prose.\n"
    )
    paper_service.files.write(markdown, dogfood_text, expected_hash=original_hash)
    links = paper_service.refresh_claim_links(project.id)
    assert links[0].match_status == "exact"
    assert links[0].numeric_status == "ambiguous"

    citation = paper_service.create_citation_from_source(project.id, source_one.id)
    current_hash = next(
        item["content_hash"]
        for item in paper_service.workspace_state(project.id)["source_files"]
        if item["relative_path"] == markdown
    )
    inserted = paper_service.insert_citation(
        project.id,
        target_file=markdown,
        key=citation.key,
        offset=len(source_file.read_text(encoding="utf-8")),
        expected_hash=current_hash,
    )
    current_hash = inserted["content_hash"]
    inserted_table = paper_service.insert_artifact(
        project.id,
        kind="table",
        object_id=table.id,
        target_file=markdown,
        offset=len(source_file.read_text(encoding="utf-8")),
        expected_hash=current_hash,
    )
    inserted_figure = paper_service.insert_artifact(
        project.id,
        kind="figure",
        object_id=figure.id,
        target_file=markdown,
        offset=len(source_file.read_text(encoding="utf-8")),
        expected_hash=inserted_table["content_hash"],
        caption="Testing-only dogfood result figure",
    )
    assert inserted_figure["occurrence"]["fingerprint"]

    report = paper_service.run_checks(project.id)
    assert any(
        item.category == "Numbers" and item.status == "needs_human_verification"
        for item in report.findings
    )
    unavailable_build = paper_service.build(project.id)
    assert unavailable_build.status in {"succeeded", "failed", "unavailable"}
    paper_service.transition_phase(project.id, "anonymous_submission", confirmed=True)
    anonymous = paper_service.create_snapshot(
        project.id, phase="anonymous_submission", confirmed=True
    )
    assert anonymous.source_files and anonymous.check_report_id

    preview = paper_service.preview_review(
        reviewer_label="Reviewer Dogfood",
        content="- Link the changed result to the existing experiment.\n- Clarify the limitation.",
        source_format="markdown",
    )
    review = paper_service.import_review(
        project.id,
        reviewer_label=preview["reviewer_label"],
        overall_review=preview["overall_review"],
        source_format="markdown",
        accepted_concerns=preview["candidates"],
    )
    concern = paper_service.update_concern(
        project.id,
        review.id,
        review.concerns[0].id,
        {
            "experiment_ids": [experiment_id],
            "status": "revision_required",
            "planned_action": "Revise only after reviewing the changed structured result.",
        },
    )
    latest_hash = next(
        item["content_hash"]
        for item in paper_service.workspace_state(project.id)["source_files"]
        if item["relative_path"] == markdown
    )
    revision_patch = paper_service.propose_patch(
        project.id,
        target_file=markdown,
        action="manual",
        start_char=len(source_file.read_text(encoding="utf-8")),
        end_char=len(source_file.read_text(encoding="utf-8")),
        proposed_text="\nReviewer-linked fixture clarification.\n",
        concern_ids=[concern.id],
    )
    assert revision_patch.original_hash == latest_hash
    _accepted, revision = paper_service.accept_patch(project.id, revision_patch.id)
    assert revision.concern_ids == [concern.id]
    assert paper_service.revision_diff(project.id, anonymous.id)["files"]

    paper_service.update_paper(
        project.id,
        {"paper_authors": [{"name": "Dogfood Author", "affiliation_ids": []}]},
    )
    paper_service.transition_phase(project.id, "camera_ready", confirmed=True)
    package_dir, archive, manifest = paper_service.create_package(
        project.id, phase="camera_ready", confirmed=True
    )
    assert package_dir.is_dir() and archive.is_file() and manifest["files"]

    imported_path = project_path / "external-metrics.json"
    imported_path.write_text(json.dumps({"metrics": {"score": 0.5}}), encoding="utf-8")
    imported = tracker.import_run_file(
        project_id=project.id,
        experiment_id=experiment_id,
        path=imported_path.name,
        run_id="run-imported-independent",
        confirmed=True,
    )
    assert imported.status == "imported" and imported.external_source
