"""Prepare isolated Playwright input data outside the source tree."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import yaml
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from researchinfra.agent_runtime import AgentRuntimeService
from researchinfra.experiment_tracking import ExperimentTracker
from researchinfra.lifecycle import SyntheticWorkspaceBenchmark
from researchinfra.paper_workspace import PaperWorkspaceService
from researchinfra.remote_execution import RemoteProfileStore
from researchinfra.schemas import (
    ArtifactRecord,
    ConfigurationProvenance,
    GitProvenance,
    RemoteExecutionProfile,
    RemoteExecutionProvenance,
    RuntimeEnvironmentProvenance,
    SchedulerProvenance,
    utc_now,
)
from researchinfra.workspace_files import write_yaml

ROOT = Path("/tmp/researchinfra-playwright")
REPOSITORY = Path(__file__).resolve().parents[2]


def main() -> None:
    if ROOT.exists():
        shutil.rmtree(ROOT)
    ROOT.mkdir(mode=0o700)
    shutil.copytree(REPOSITORY / "examples" / "v1-loop", ROOT / "visual-workspace")
    shutil.copytree(REPOSITORY / "examples" / "v1-loop", ROOT / "agent-workspace")
    shutil.copytree(REPOSITORY / "examples" / "v1-loop", ROOT / "platform-workspace")
    SyntheticWorkspaceBenchmark.generate(ROOT / "large-workspace", scale=0.101)
    expand_large_workspace(ROOT / "large-workspace")
    add_agent_workflow_fixture(ROOT / "agent-workspace")
    add_visual_comparison_document(ROOT / "visual-workspace")
    add_visual_experiment(ROOT / "visual-workspace")
    add_visual_paper(ROOT / "visual-workspace")
    add_visual_agents(ROOT / "visual-workspace")
    write_text_pdf(
        ROOT / "browser-paper.pdf",
        "ResearchInfra exact browser evidence text for grounded claims.",
        "Browser Imported Paper",
    )
    write_text_pdf(
        ROOT / "comparison-paper.pdf",
        "The comparison method uses a local evidence graph and reports no benchmark result.",
        "Comparison Browser Paper",
    )
    shutil.copyfile(ROOT / "browser-paper.pdf", ROOT / "same-content-renamed.pdf")
    folder = ROOT / "folder-import"
    folder.mkdir()
    (folder / "folder-note.md").write_text(
        "# Folder selected note\n\nFolder selection is a progressive enhancement.\n",
        encoding="utf-8",
    )
    with (ROOT / "oversized.txt").open("wb") as handle:
        handle.truncate(101 * 1024 * 1024)


def expand_large_workspace(workspace: Path) -> None:
    """Concentrate generated records so every bounded GUI list crosses its first page."""

    project = workspace / "projects" / "bench-000"
    project_path = project / "project.yaml"
    project_data = json.loads(project_path.read_text(encoding="utf-8"))

    registry_path = project / "experiments" / "run_registry.yaml"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    template_run = registry["runs"][0]
    registry["runs"] = [
        {
            **template_run,
            "id": f"run-bench-000-{index:05d}",
            "seed": index,
            "metrics": {"accuracy": 0.5 + (index % 50) / 100},
        }
        for index in range(250)
    ]
    registry_path.write_text(json.dumps(registry, separators=(",", ":")) + "\n", encoding="utf-8")

    claim_ids = [f"claim-bench-000-{index:04d}" for index in range(250)]
    project_data["claims"] = claim_ids
    project_path.write_text(
        json.dumps(project_data, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    claim_path = project / "claims" / "claim_evidence.yaml"
    claim_path.write_text(
        json.dumps(
            {
                "project_id": "project-bench-000",
                "claims": [
                    {
                        "claim_id": claim_id,
                        "text": claim_id,
                        "status": "missing",
                        "evidence": [],
                        "warnings": ["Synthetic benchmark fixture; no evidence attached."],
                    }
                    for claim_id in claim_ids
                ],
            },
            separators=(",", ":"),
        )
        + "\n",
        encoding="utf-8",
    )

    task_directory = project / "agents" / "tasks"
    task_template = json.loads(next(task_directory.glob("*.yaml")).read_text(encoding="utf-8"))
    for index in range(110):
        task = {
            **task_template,
            "id": f"task-bench-000-extra-{index:04d}",
            "title": f"Synthetic paginated task {index}",
        }
        (task_directory / f"{task['id']}.yaml").write_text(
            json.dumps(task, separators=(",", ":")) + "\n", encoding="utf-8"
        )


def write_text_pdf(path: Path, text: str, title: str) -> None:
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font)  # noqa: SLF001 - pypdf fixture construction
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
    )
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 16 Tf 72 720 Td ({text}) Tj ET".encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)  # noqa: SLF001
    writer.add_metadata(
        {
            "/Title": title,
            "/Author": "Ada Lovelace",
        }
    )
    with path.open("wb") as handle:
        writer.write(handle)


def add_visual_comparison_document(workspace: Path) -> None:
    source = workspace / "memory" / "documents" / "doc-demo-source"
    target = workspace / "memory" / "documents" / "doc-visual-comparison"
    shutil.copytree(source, target)
    metadata_path = target / "metadata.yaml"
    metadata = yaml.safe_load(metadata_path.read_text(encoding="utf-8"))
    comparison_text = (
        "The method uses a local evidence graph. Its limitation is a small demonstration dataset."
    )
    metadata.update(
        {
            "id": "doc-visual-comparison",
            "title": "Visual Comparison Source",
            "text_path": "memory/documents/doc-visual-comparison/text.md",
            "metadata_path": "memory/documents/doc-visual-comparison/metadata.yaml",
        }
    )
    metadata["chunks"][0].update(
        {"text": comparison_text, "start_char": 0, "end_char": len(comparison_text)}
    )
    metadata_path.write_text(yaml.safe_dump(metadata, sort_keys=False), encoding="utf-8")
    (target / "text.md").write_text(comparison_text, encoding="utf-8")


def add_visual_experiment(workspace: Path) -> None:
    """Create deterministic provenance-rich records for experiment browser QA."""

    os.environ.setdefault("MPLCONFIGDIR", str(ROOT / "matplotlib"))
    tracker = ExperimentTracker(workspace)
    project_id = "project-evidence-loop"
    experiment_id = "experiment-evidence-loop-001"
    run_ids: list[str] = []
    for seed, score in ((1, 0.71), (2, 0.72), (3, 0.73)):
        run = tracker.create_imported_run(
            project_id=project_id,
            experiment_id=experiment_id,
            run_id=f"run-visual-seed-{seed}",
            metrics={"accuracy": score},
            configuration=ConfigurationProvenance(
                seed=seed,
                dataset_ids=["tiny-demo"],
                model_id="treatment",
                config_family="treatment",
                baseline_id="baseline-demo" if seed == 1 else None,
                ablation_id="ablation-demo" if seed > 1 else None,
            ),
        )
        if seed == 1:
            run = tracker.save_run(
                project_id,
                run.model_copy(
                    update={
                        "name": "Remote A100 seed 1",
                        "command": "python train.py --seed 1",
                        "argv": ["python", "train.py", "--seed", "1"],
                        "safe_display_command": "python train.py --seed 1",
                        "git": GitProvenance(
                            repository_root="/home/researcher/project",
                            head_sha="2222222222222222222222222222222222222222",
                            branch="main",
                            dirty=False,
                        ),
                        "runtime_environment": RuntimeEnvironmentProvenance(
                            python_version="3.12.4",
                            operating_system="Linux",
                            architecture="x86_64",
                            hostname="gpu-node-01",
                            conda_environment="project-exp",
                            gpu_models=["NVIDIA A100 80GB"],
                            gpu_count=1,
                            gpu_memory_bytes=[80 * 1024**3],
                        ),
                        "scheduler": SchedulerProvenance(
                            backend="slurm",
                            scheduler="slurm",
                            job_id="8421",
                            queue="gpu",
                            node="gpu-node-01",
                        ),
                        "execution": RemoteExecutionProvenance(
                            backend="slurm",
                            profile_id="visual-gpu",
                            host="gpu-cluster",
                            remote_repository_root="/home/researcher/project",
                            remote_working_directory="/home/researcher/project",
                            remote_run_directory="/home/researcher/project/.researchinfra-runs/run-visual-seed-1",
                            remote_manifest_path="/home/researcher/project/.researchinfra-runs/run-visual-seed-1/run_manifest.json",
                            commit_mismatch=True,
                            remote_conda_environment="project-exp",
                            connection_status="connected",
                        ),
                        "artifact_manifest": [
                            ArtifactRecord(
                                id="artifact-visual-checkpoint",
                                run_id="run-visual-seed-1",
                                path="ssh://visual-gpu/home/researcher/project/checkpoint.pt",
                                type="pt",
                                size_bytes=8 * 1024**3,
                                modified_at=utc_now(),
                                role="checkpoint",
                                storage_backend="ssh",
                                remote_profile_id="visual-gpu",
                                remote_path="/home/researcher/project/checkpoint.pt",
                                synchronization_state="available_remote",
                            )
                        ],
                    }
                ),
            )
        run_ids.append(run.id)
    project_path = workspace / "projects" / "evidence-loop"
    write_yaml(
        project_path / "experiments" / "baseline_registry.yaml",
        {"baselines": [{"id": "baseline-demo"}, {"id": "baseline-missing"}]},
    )
    write_yaml(
        project_path / "experiments" / "ablation_matrix.yaml",
        {"ablations": [{"id": "ablation-demo"}, {"id": "ablation-missing"}]},
    )
    analysis = tracker.create_analysis(
        project_id=project_id,
        analysis_id="analysis-visual-accuracy",
        title="Visual accuracy analysis",
        run_ids=run_ids,
        metric="accuracy",
        grouping=["config_family"],
    )
    tracker.generate_table(
        project_id=project_id,
        analysis_id=analysis.id,
        table_id="table-visual-accuracy",
        title="Visual accuracy table",
    )
    tracker.generate_figure(
        project_id=project_id,
        analysis_id=analysis.id,
        figure_id="figure-visual-accuracy",
        title="Visual accuracy figure",
        plot_type="errorbar",
    )
    changed = tracker.get_run(project_id, run_ids[-1], reconcile=False)
    tracker.save_run(project_id, changed.model_copy(update={"metrics": {"accuracy": 0.79}}))
    tracker.inspect_stale(project_id)
    RemoteProfileStore(ROOT / "preferences").save(
        RemoteExecutionProfile(
            id="visual-gpu",
            name="Visual GPU cluster",
            host="gpu-cluster",
            scheduler="slurm",
            remote_repository_root="/home/researcher/project",
            conda_environment="project-exp",
            default_partition="gpu",
            default_resources={"gres": "gpu:a100:1"},
        )
    )


def add_visual_paper(workspace: Path) -> None:
    """Initialize a deterministic paper and citation registry for browser dogfooding."""

    service = PaperWorkspaceService(workspace, writing_provider=None)
    service.initialize("project-evidence-loop", venue_profile_id="arxiv")
    service.create_citation_from_source(
        "project-evidence-loop", "src-demo-source", key="DemoSource2026"
    )


def add_visual_agents(workspace: Path) -> None:
    """Create deterministic reviewed, blocked, and approval-gated agent states."""

    runtime = AgentRuntimeService(workspace, enable_test_backend=True)
    analysis = runtime.create_task(
        project_id="project-evidence-loop",
        title="Analyze verified visual runs",
        task_type="analysis",
        backend="fake",
        expected_outputs=["A reviewable analysis proposal"],
        approval_policy={"before_execution": False},
        budget={"max_attempts": 2, "timeout_seconds": 30},
    )
    runtime.start("project-evidence-loop", analysis.id, asynchronous=False)
    runtime.create_task(
        project_id="project-evidence-loop",
        title="Draft only after analysis acceptance",
        task_type="writing",
        backend="fake",
        dependency_ids=[analysis.id],
        expected_outputs=["An evidence-constrained writing patch"],
    )
    runtime.create_task(
        project_id="project-evidence-loop",
        title="Review claim provenance",
        task_type="claim",
        backend="fake",
        expected_outputs=["A noncanonical claim candidate"],
    )


def add_agent_workflow_fixture(workspace: Path) -> None:
    """Prepare a disposable Git repository and Paper Workspace for browser agent review."""

    repository = workspace / "repositories" / "browser-code"
    repository.mkdir(parents=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repository, check=True)
    subprocess.run(
        ["git", "config", "user.name", "ResearchInfra Browser"], cwd=repository, check=True
    )
    subprocess.run(
        ["git", "config", "user.email", "browser@example.test"], cwd=repository, check=True
    )
    (repository / "README.md").write_text("# Browser fixture\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repository, check=True)
    subprocess.run(["git", "commit", "-m", "browser fixture"], cwd=repository, check=True)
    PaperWorkspaceService(workspace, writing_provider=None).initialize(
        "project-evidence-loop", venue_profile_id="arxiv"
    )


if __name__ == "__main__":
    main()
