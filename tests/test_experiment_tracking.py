from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

from researchinfra.application.services import ResearchWorkbench
from researchinfra.experiment_tracking import (
    ExperimentTracker,
    ExperimentTrackingError,
    _validated_environment,
    capture_git_provenance,
    capture_runtime_environment,
)
from researchinfra.schemas import ConfigurationProvenance, Run
from researchinfra.web.app import create_app
from researchinfra.workflows import ExperimentService, ProjectService
from researchinfra.workspace import init_workspace
from researchinfra.workspace_files import read_yaml_mapping, write_yaml


@pytest.fixture
def experiment_workspace(tmp_path: Path) -> tuple[Path, str, str, Path]:
    workspace = tmp_path / "workspace"
    init_workspace(workspace)
    project, project_path = ProjectService(workspace).create(name="Reproducible Demo")
    ExperimentService(workspace).plan(project.id)
    experiment_id = ProjectService(workspace).get(project.id).experiments[0]
    shutil.copy2(Path(__file__).parent / "fixtures" / "mini_experiment.py", project_path)
    return workspace, project.id, experiment_id, project_path


def test_old_run_loading_and_rich_serialization(
    experiment_workspace: tuple[Path, str, str, Path],
) -> None:
    workspace, project_id, experiment_id, project_path = experiment_workspace
    registry = project_path / "experiments" / "run_registry.yaml"
    data = read_yaml_mapping(registry)
    data["runs"] = [
        {
            "id": "run-0001",
            "experiment_id": experiment_id,
            "command": "python old.py",
            "status": "completed",
            "seed": 3,
            "metrics": {"score": 0.8},
            "artifacts": [],
        }
    ]
    write_yaml(registry, data)

    tracker = ExperimentTracker(workspace)
    old = tracker.get_run(project_id, "run-0001")
    assert old.metrics == {"score": 0.8}
    rich = tracker.save_run(
        project_id,
        old.model_copy(
            update={
                "configuration": ConfigurationProvenance(
                    seed=3, dataset_ids=["tiny-v1"], dataset_fingerprints={"tiny-v1": "abc"}
                ),
                "argv": ["python", "old.py"],
            }
        ),
    )
    assert rich.project_id == project_id
    assert rich.record_fingerprint
    assert (project_path / "experiments" / "runs" / "run-0001" / "run.yaml").is_file()
    Run.model_validate(yaml.safe_load(registry.read_text(encoding="utf-8"))["runs"][0])


def test_git_runtime_and_secret_provenance(
    experiment_workspace: tuple[Path, str, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _workspace, _project_id, _experiment_id, project_path = experiment_workspace
    subprocess.run(["git", "init"], cwd=project_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "tests@example.test"],
        cwd=project_path,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "ResearchInfra Tests"],
        cwd=project_path,
        check=True,
    )
    subprocess.run(["git", "add", "."], cwd=project_path, check=True)
    subprocess.run(["git", "commit", "-m", "fixture"], cwd=project_path, check=True)
    clean = capture_git_provenance(project_path)
    assert clean and clean.head_sha and not clean.dirty
    (project_path / "mini_experiment.py").write_text("# dirty\n", encoding="utf-8")
    dirty = capture_git_provenance(project_path)
    assert dirty and dirty.dirty and dirty.changed_files

    actual, persisted = _validated_environment(
        {"VISIBLE_SETTING": "yes", "SERVICE_API_TOKEN": "super-secret"}
    )
    assert actual["SERVICE_API_TOKEN"] == "super-secret"
    assert persisted["SERVICE_API_TOKEN"] == "<redacted>"
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    runtime = capture_runtime_environment()
    assert runtime.python_version
    assert runtime.gpu_count == 0
    assert runtime.gpu_models == []

    monkeypatch.setattr(
        shutil, "which", lambda name: "/mock/nvidia-smi" if name == "nvidia-smi" else None
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda argv, **_kwargs: subprocess.CompletedProcess(
            argv, 0, "NVIDIA A100, 40960, 555.42\n", ""
        ),
    )
    gpu_runtime = capture_runtime_environment()
    assert gpu_runtime.gpu_models == ["NVIDIA A100"]
    assert gpu_runtime.gpu_memory_bytes == [40960 * 1024 * 1024]


def test_local_launch_success_failure_logs_artifacts_and_cancel(
    experiment_workspace: tuple[Path, str, str, Path],
) -> None:
    workspace, project_id, experiment_id, _project_path = experiment_workspace
    tracker = ExperimentTracker(workspace)
    success = tracker.launch(
        project_id=project_id,
        experiment_id=experiment_id,
        argv=[
            sys.executable,
            "mini_experiment.py",
            "--seed",
            "1",
            "--metrics",
            "metrics-1.jsonl",
            "--artifact",
            "artifact-1.txt",
        ],
        working_directory=".",
        confirmed=True,
        run_id="run-success",
        seed=1,
        metrics_paths=["metrics-1.jsonl"],
        artifact_paths=["artifact-1.txt"],
        dataset_ids=["tiny-v1"],
        dataset_fingerprints={"tiny-v1": "sha256:tiny"},
        config_family="treatment",
        wait=True,
    )
    assert success.status == "completed"
    assert success.metrics["score"] == pytest.approx(0.71)
    assert len(success.metric_series) == 2
    assert success.artifact_manifest[0].sha256
    assert "completed score" in "\n".join(tracker.log_lines(project_id, success.id)["lines"])
    artifact_path = tracker.workspace / success.artifact_manifest[0].path
    artifact_path.write_text("mutated", encoding="utf-8")
    assert tracker.inspect_artifacts(project_id, success.id)["stale"]
    stdout_path = tracker.workspace / success.stdout_path
    stdout_path.write_text("x" * (2 * 1024 * 1024 + 1024), encoding="utf-8")
    assert tracker.log_lines(project_id, success.id)["truncated"]

    failed = tracker.launch(
        project_id=project_id,
        experiment_id=experiment_id,
        argv=[sys.executable, "mini_experiment.py", "--seed", "2", "--fail"],
        working_directory=".",
        confirmed=True,
        run_id="run-failed",
        wait=True,
    )
    assert failed.status == "failed" and failed.exit_code == 7
    assert "intentional failure" in "\n".join(
        tracker.log_lines(project_id, failed.id, stream="stderr")["lines"]
    )

    running = tracker.launch(
        project_id=project_id,
        experiment_id=experiment_id,
        argv=[sys.executable, "mini_experiment.py", "--seed", "3", "--sleep", "10"],
        working_directory=".",
        confirmed=True,
        run_id="run-cancel",
    )
    assert running.status == "running"
    tracker.cancel(project_id, running.id, confirmed=True)
    for _ in range(40):
        cancelled = tracker.get_run(project_id, running.id)
        if cancelled.exit_code is not None:
            break
        time.sleep(0.05)
    assert cancelled.status == "cancelled"


def test_executor_path_and_shell_safety(
    experiment_workspace: tuple[Path, str, str, Path], tmp_path: Path
) -> None:
    workspace, project_id, experiment_id, project_path = experiment_workspace
    tracker = ExperimentTracker(workspace)
    with pytest.raises(ExperimentTrackingError, match="shell evaluation"):
        tracker.launch(
            project_id=project_id,
            experiment_id=experiment_id,
            argv=["sh", "-c", "touch injected"],
            working_directory=".",
            confirmed=True,
        )
    with pytest.raises(ExperimentTrackingError, match="contained"):
        tracker.launch(
            project_id=project_id,
            experiment_id=experiment_id,
            argv=[sys.executable, "mini_experiment.py", "--seed", "1"],
            working_directory="../",
            confirmed=True,
        )
    outside = tmp_path / "outside"
    outside.mkdir()
    (project_path / "escape").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ExperimentTrackingError, match="escapes"):
        tracker.launch(
            project_id=project_id,
            experiment_id=experiment_id,
            argv=[sys.executable, "mini_experiment.py", "--seed", "1"],
            working_directory="escape",
            confirmed=True,
        )


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("metrics.json", json.dumps({"metrics": {"score": 0.81}})),
        (
            "metrics.jsonl",
            '{"metric":"score","value":0.80,"step":1}\n{"metric":"score","value":0.82,"step":2}\n',
        ),
        ("metrics.csv", "metric,value,step\nscore,0.83,1\n"),
        ("metrics.yaml", "metrics:\n  score: 0.84\n"),
    ],
)
def test_file_metric_imports(
    experiment_workspace: tuple[Path, str, str, Path], filename: str, content: str
) -> None:
    workspace, project_id, experiment_id, project_path = experiment_workspace
    (project_path / filename).write_text(content, encoding="utf-8")
    tracker = ExperimentTracker(workspace)
    preview = tracker.preview_run_file(
        project_id=project_id, experiment_id=experiment_id, path=filename
    )
    assert preview["metrics"]["score"] > 0
    run = tracker.import_run_file(
        project_id=project_id,
        experiment_id=experiment_id,
        path=filename,
        run_id=f"import-{Path(filename).suffix.removeprefix('.')}",
        confirmed=True,
    )
    assert run.status == "imported"
    assert run.external_source and run.external_source.source_hash


def test_tensorboard_wandb_and_mlflow_import_adapters(
    experiment_workspace: tuple[Path, str, str, Path],
) -> None:
    from tensorboard.compat.proto.event_pb2 import Event
    from tensorboard.compat.proto.summary_pb2 import Summary
    from tensorboard.summary.writer.event_file_writer import EventFileWriter

    workspace, project_id, experiment_id, project_path = experiment_workspace
    event_dir = project_path / "events"
    writer = EventFileWriter(str(event_dir))
    writer.add_event(
        Event(
            wall_time=1.0,
            step=1,
            summary=Summary(value=[Summary.Value(tag="score", simple_value=0.9)]),
        )
    )
    writer.flush()
    writer.close()
    event_path = next(event_dir.glob("events.out.tfevents.*"))
    tracker = ExperimentTracker(workspace)
    relative_event = str(event_path.relative_to(project_path))
    preview = tracker.preview_tensorboard(
        project_id=project_id, experiment_id=experiment_id, path=relative_event
    )
    assert preview["tags"] == {"score": 1}
    tensorboard_run = tracker.import_tensorboard(
        project_id=project_id,
        experiment_id=experiment_id,
        path=relative_event,
        run_id="import-tensorboard",
        selected_tags=["score"],
        confirmed=True,
    )
    assert tensorboard_run.metrics["score"] == pytest.approx(0.9)

    remote = SimpleNamespace(
        id="wandb-remote",
        name="remote demo",
        url="https://wandb.example/run",
        state="finished",
        summary={"score": 0.91, "note": "ignored"},
        config={"seed": 4, "api_token": "secret"},
        scan_history=lambda keys: [{"score": 0.91, "_step": 2, "_timestamp": 2.0}],
    )
    wandb_client = SimpleNamespace(runs=lambda _reference: [remote])
    wandb_run = tracker.import_wandb(
        project_id=project_id,
        experiment_id=experiment_id,
        reference="entity/project",
        external_run_id="wandb-remote",
        run_id="import-wandb",
        confirmed=True,
        history_metrics=["score"],
        client=wandb_client,
    )
    assert wandb_run.external_source and wandb_run.external_source.external_id == "wandb-remote"
    assert wandb_run.configuration.config_snapshot["wandb"]["api_token"] == "<redacted>"

    mlflow_remote = SimpleNamespace(
        info=SimpleNamespace(
            run_id="mlflow-remote",
            experiment_id="7",
            status="FINISHED",
            artifact_uri="file:///tmp/mlruns/7",
        ),
        data=SimpleNamespace(
            metrics={"score": 0.92}, params={"seed": "5"}, tags={"token": "secret"}
        ),
    )
    mlflow_client = SimpleNamespace(
        search_runs=lambda experiment_ids: [mlflow_remote],
        list_artifacts=lambda _run_id: [
            SimpleNamespace(path="model/checkpoint.bin", file_size=10, is_dir=False)
        ],
    )
    mlflow_run = tracker.import_mlflow(
        project_id=project_id,
        experiment_id=experiment_id,
        external_experiment_ids=["7"],
        external_run_id="mlflow-remote",
        run_id="import-mlflow",
        confirmed=True,
        client=mlflow_client,
    )
    assert mlflow_run.metrics["score"] == pytest.approx(0.92)
    assert mlflow_run.configuration.config_snapshot["mlflow_tags"]["token"] == "<redacted>"


def test_slurm_mocked_script_submission_and_status(
    experiment_workspace: tuple[Path, str, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, project_id, experiment_id, _project_path = experiment_workspace
    tracker = ExperimentTracker(workspace)
    tracker.create_imported_run(
        project_id=project_id,
        experiment_id=experiment_id,
        run_id="run-slurm",
        metrics={"score": 0.5},
    )
    generated = tracker.create_slurm_script(
        project_id=project_id,
        run_id="run-slurm",
        argv=[sys.executable, "mini_experiment.py", "--seed", "1"],
        working_directory=".",
        options={"partition": "cpu", "time": "00:01:00"},
    )
    monkeypatch.setattr(shutil, "which", lambda name: f"/mock/{name}")

    def runner(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        output = "12345\n" if "sbatch" in argv[0] else "RUNNING|cpu|node-1\n"
        return subprocess.CompletedProcess(argv, 0, output, "")

    submitted = tracker.submit_slurm(
        project_id=project_id,
        run_id="run-slurm",
        script_path=generated["script_path"],
        confirmed=True,
        runner=runner,
    )
    assert submitted.scheduler and submitted.scheduler.job_id == "12345"
    assert tracker.slurm_status("12345", runner=runner)["state"] == "RUNNING"


def test_group_statistics_coverage_analysis_outputs_and_staleness(
    experiment_workspace: tuple[Path, str, str, Path],
) -> None:
    workspace, project_id, experiment_id, project_path = experiment_workspace
    tracker = ExperimentTracker(workspace)
    for seed, score in ((1, 0.71), (2, 0.72), (3, 0.73), (4, 0.80), (5, 0.81), (6, 0.82)):
        family = "baseline" if seed <= 3 else "treatment"
        tracker.create_imported_run(
            project_id=project_id,
            experiment_id=experiment_id,
            run_id=f"run-{seed}",
            metrics={"score": score},
            configuration=ConfigurationProvenance(
                seed=seed,
                dataset_ids=["tiny-v1"],
                model_id=family,
                config_family=family,
                baseline_id="baseline-a" if family == "baseline" else None,
                ablation_id="ablation-a" if family == "treatment" else None,
            ),
        )
    group = tracker.create_group(
        project_id=project_id,
        group_id="group-baseline",
        name="Baseline seeds",
        run_ids=["run-1", "run-2", "run-3"],
        purpose="seeds",
        matching_dimensions=["dataset", "method", "config_family"],
    )
    assert group.run_ids == ["run-1", "run-2", "run-3"]
    with pytest.raises(ExperimentTrackingError, match="incompatible"):
        tracker.create_group(
            project_id=project_id,
            group_id="group-invalid",
            name="Incompatible configs",
            run_ids=["run-1", "run-4"],
            matching_dimensions=["config_family"],
        )
    aggregate = tracker.aggregate(project_id, run_ids=group.run_ids, metric="score")
    assert aggregate.count == 3 and aggregate.confidence_interval_95
    comparison = tracker.compare(
        project_id,
        left_run_ids=["run-1", "run-2", "run-3"],
        right_run_ids=["run-4", "run-5", "run-6"],
        metric="score",
    )
    assert comparison.difference == pytest.approx(0.09)
    assert comparison.test == "exact unpaired permutation"
    assert comparison.p_value is not None

    write_yaml(
        project_path / "experiments" / "baseline_registry.yaml",
        {"baselines": [{"id": "baseline-a"}, {"id": "baseline-missing"}]},
    )
    write_yaml(
        project_path / "experiments" / "ablation_matrix.yaml",
        {"ablations": [{"id": "ablation-a"}, {"id": "ablation-missing"}]},
    )
    coverage = tracker.coverage(project_id, expected_seeds=[1, 2, 3])
    assert coverage["missing_baselines"] == ["baseline-missing"]
    assert coverage["missing_ablations"] == ["ablation-missing"]

    analysis = tracker.create_analysis(
        project_id=project_id,
        analysis_id="analysis-score",
        title="Seed score comparison",
        run_ids=[f"run-{seed}" for seed in range(1, 7)],
        metric="score",
        grouping=["config_family"],
        comparison_groups=(["run-1", "run-2", "run-3"], ["run-4", "run-5", "run-6"]),
    )
    table = tracker.generate_table(
        project_id=project_id,
        analysis_id=analysis.id,
        table_id="table-score",
        title="Score by family",
    )
    figure = tracker.generate_figure(
        project_id=project_id,
        analysis_id=analysis.id,
        figure_id="figure-score",
        title="Score by family",
        plot_type="errorbar",
    )
    assert table.cell_provenance["0:mean"].contributing_run_ids
    assert set(table.export_paths) == {"markdown", "csv", "latex"}
    assert figure.output_artifact and figure.output_artifact.sha256

    changed = tracker.get_run(project_id, "run-4", reconcile=False)
    tracker.save_run(project_id, changed.model_copy(update={"metrics": {"score": 0.88}}))
    stale = tracker.inspect_stale(project_id)
    assert next(item for item in stale["analyses"] if item["id"] == analysis.id)["stale"]
    assert next(item for item in stale["tables"] if item["id"] == table.id)["stale"]
    assert next(item for item in stale["figures"] if item["id"] == figure.id)["stale"]
    tracker.regenerate_analysis(project_id, analysis.id)
    tracker.generate_table(
        project_id=project_id,
        analysis_id=analysis.id,
        table_id=table.id,
        title=table.title,
    )
    tracker.generate_figure(
        project_id=project_id,
        analysis_id=analysis.id,
        figure_id=figure.id,
        title=figure.title,
        plot_type="errorbar",
    )
    refreshed = tracker.inspect_stale(project_id)
    assert not any(item["stale"] for item in refreshed["analyses"])
    assert not any(item["stale"] for item in refreshed["tables"])
    assert not any(item["stale"] for item in refreshed["figures"])


def test_claim_numeric_match_mismatch_and_remote_execution_restriction(
    experiment_workspace: tuple[Path, str, str, Path],
) -> None:
    workspace, project_id, experiment_id, _project_path = experiment_workspace
    tracker = ExperimentTracker(workspace)
    tracker.create_imported_run(
        project_id=project_id,
        experiment_id=experiment_id,
        run_id="run-claim",
        metrics={"accuracy": 81.4},
    )
    workbench = ResearchWorkbench(workspace)
    matching = workbench.create_claim(project_id, text="Accuracy reached 81.4.")
    workbench.attach_evidence(matching.id, kind="run", reference="run-claim")
    assert workbench.numeric_check_for_claim(project_id, matching.id)["status"] == "match"
    mismatch = workbench.create_claim(project_id, text="Accuracy reached 79.8.")
    workbench.attach_evidence(mismatch.id, kind="run", reference="run-claim")
    assert workbench.numeric_check_for_claim(project_id, mismatch.id)["status"] == "mismatch"

    with TestClient(
        create_app(
            workspace,
            execution_enabled=False,
            preferences_dir=workspace.parent / "preferences",
        )
    ) as client:
        response = client.post(
            f"/api/v1/projects/{project_id}/runs/launch",
            json={
                "experiment_id": experiment_id,
                "argv": [sys.executable, "mini_experiment.py", "--seed", "1"],
                "working_directory": ".",
                "confirmed": True,
            },
        )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "local_execution_disabled"
