from __future__ import annotations

import base64
import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from researchinfra.remote_execution import (
    FakeRemoteBackend,
    RemoteConnectionError,
    RemoteExecutionError,
    RemoteExecutionService,
    RemoteProfileStore,
)
from researchinfra.schemas import RemoteExecutionProfile
from researchinfra.workflows import ExperimentService, ProjectService
from researchinfra.workspace import init_workspace


@pytest.fixture
def remote_workspace(tmp_path: Path) -> tuple[Path, str, str, Path, RemoteProfileStore]:
    workspace = tmp_path / "workspace"
    init_workspace(workspace)
    project, project_path = ProjectService(workspace).create(name="Remote Experiment")
    ExperimentService(workspace).plan(project.id)
    experiment_id = ProjectService(workspace).get(project.id).experiments[0]
    subprocess.run(["git", "init"], cwd=project_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "remote-tests@example.test"],
        cwd=project_path,
        check=True,
    )
    subprocess.run(["git", "config", "user.name", "Remote Tests"], cwd=project_path, check=True)
    subprocess.run(["git", "add", "."], cwd=project_path, check=True)
    subprocess.run(["git", "commit", "-m", "local fixture"], cwd=project_path, check=True)
    store = RemoteProfileStore(tmp_path / "user-preferences")
    return workspace, project.id, experiment_id, project_path, store


def _profile(*, scheduler: str = "ssh") -> RemoteExecutionProfile:
    return RemoteExecutionProfile(
        id=f"gpu-{scheduler}",
        name=f"GPU {scheduler}",
        host="gpu-cluster",
        username="researcher",
        port=2222,
        scheduler=scheduler,
        remote_repository_root="/srv/research/demo",
        remote_working_directory_template="/srv/research/demo/training",
        conda_environment="granularity-axis",
        setup_command=["prepare-runtime", "--quiet"],
        default_partition="gpu" if scheduler == "slurm" else None,
        default_resources={"gres": "gpu:1"} if scheduler == "slurm" else {},
    )


def _remote_git(sha: str = "b" * 40) -> dict[str, object]:
    return {
        "repository_root": "/srv/research/demo",
        "branch": "main",
        "head_sha": sha,
        "dirty": False,
        "changed_files": [],
        "submodules": {},
    }


def _runtime() -> dict[str, object]:
    return {
        "python_version": "3.11.9",
        "operating_system": "Linux-6.8",
        "architecture": "x86_64",
        "hostname": "gpu-node-1",
        "conda_environment": "granularity-axis",
        "python_packages": {"torch": "2.6.0"},
        "pytorch_version": "2.6.0",
        "cuda_runtime": "12.4",
        "cuda_driver": "550.54",
        "gpu_models": ["NVIDIA A100"],
        "gpu_count": 1,
        "gpu_memory_bytes": [80 * 1024**3],
        "cpu_count": 32,
    }


def test_profiles_are_user_level_secret_free_and_inspection_warns_on_commit_mismatch(
    remote_workspace: tuple[Path, str, str, Path, RemoteProfileStore],
) -> None:
    workspace, project_id, _experiment_id, _project_path, store = remote_workspace
    profile = store.save(_profile())
    assert store.path.parent != workspace
    assert store.get(profile.id).host == "gpu-cluster"
    with pytest.raises(RemoteExecutionError, match="cannot store secret"):
        store.save(_profile().model_copy(update={"default_resources": {"api_token": "forbidden"}}))
    backend = FakeRemoteBackend({"inspect": {"git": _remote_git(), "environment": _runtime()}})
    service = RemoteExecutionService(workspace, profile_store=store, backend=backend)
    inspected = service.inspect(project_id=project_id, profile_id=profile.id)
    assert inspected["commit_mismatch"] is True
    assert "no synchronization" in inspected["warning"]
    assert inspected["remote_environment"]["conda_environment"] == "granularity-axis"


def test_direct_remote_submit_restart_reconcile_logs_metrics_artifacts_fetch_and_cancel(
    remote_workspace: tuple[Path, str, str, Path, RemoteProfileStore],
) -> None:
    workspace, project_id, experiment_id, _project_path, store = remote_workspace
    profile = store.save(_profile())
    content = b"remote checkpoint bytes"
    responses = {
        "inspect": {"git": _remote_git(), "environment": _runtime()},
        "submit_direct": {"status": "running", "pid": 4321},
        "status": {
            "status": "completed",
            "pid": 4321,
            "exit_code": 0,
            "started_at": "2026-08-14T00:00:00+00:00",
            "finished_at": "2026-08-14T00:01:00+00:00",
        },
        "logs": {
            "stream": "stdout",
            "lines": ["epoch 1", "completed"],
            "truncated": False,
        },
        "read_metrics": {"content": '{"metric":"accuracy","value":81.4,"step":1}\n'},
        "artifacts": {
            "artifacts": [
                {
                    "path": "/srv/research/demo/.researchinfra-runs/remote-1/checkpoint.bin",
                    "size_bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "modified_at": "2026-08-14T00:01:00+00:00",
                }
            ]
        },
        "fetch": {
            "base64": base64.b64encode(content).decode(),
            "sha256": hashlib.sha256(content).hexdigest(),
        },
        "cancel": {"cancelled": True},
    }
    backend = FakeRemoteBackend(responses)
    service = RemoteExecutionService(workspace, profile_store=store, backend=backend)
    submitted = service.submit(
        project_id=project_id,
        experiment_id=experiment_id,
        profile_id=profile.id,
        argv=["python", "train.py", "--seed", "1"],
        confirmed=True,
        run_id="remote-1",
        seed=1,
        metrics_paths=["metrics.jsonl"],
        artifact_paths=["checkpoint.bin"],
    )
    assert submitted.status == "running"
    assert submitted.execution and submitted.execution.remote_pid == 4321
    assert submitted.execution.remote_conda_environment == "granularity-axis"
    assert submitted.execution.commit_mismatch
    submit_payload = next(payload for action, payload in backend.calls if action == "submit_direct")
    assert submit_payload["argv"][:4] == ["conda", "run", "-n", "granularity-axis"]
    assert submit_payload["setup_argv"] == ["prepare-runtime", "--quiet"]

    # A new service instance proves reconciliation does not depend on the original GUI process.
    restarted = RemoteExecutionService(workspace, profile_store=store, backend=backend)
    completed = restarted.reconcile(project_id, submitted.id)
    assert completed.status == "completed" and completed.duration_seconds == 60
    assert restarted.logs(project_id, submitted.id)["lines"][-1] == "completed"
    refreshed = restarted.refresh_metrics(
        project_id,
        submitted.id,
        remote_path="/srv/research/demo/.researchinfra-runs/remote-1/metrics.jsonl",
    )
    assert refreshed.metrics["accuracy"] == pytest.approx(81.4)
    artifacts = restarted.list_artifacts(project_id, submitted.id)
    assert artifacts[0].storage_backend == "ssh"
    assert artifacts[0].synchronization_state == "available_remote"
    fetched = restarted.fetch_artifact(project_id, submitted.id, artifacts[0].id, confirmed=True)
    assert fetched.synchronization_state == "materialized"
    assert (workspace / fetched.local_materialized_path).read_bytes() == content
    cancelled = restarted.cancel(project_id, submitted.id, confirmed=True)
    assert cancelled.status == "cancelled"


def test_remote_slurm_uses_backend_not_local_scheduler_and_handles_stale_job(
    remote_workspace: tuple[Path, str, str, Path, RemoteProfileStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace, project_id, experiment_id, _project_path, store = remote_workspace
    profile = store.save(_profile(scheduler="slurm"))
    backend = FakeRemoteBackend(
        {
            "inspect": {"git": _remote_git(), "environment": _runtime()},
            "submit_slurm": {"status": "queued", "job_id": "9876"},
            "status": {"status": "unknown", "job_id": "9876"},
        }
    )
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    service = RemoteExecutionService(workspace, profile_store=store, backend=backend)
    run = service.submit(
        project_id=project_id,
        experiment_id=experiment_id,
        profile_id=profile.id,
        argv=["python", "train.py"],
        confirmed=True,
        run_id="slurm-remote",
        slurm_options={"time": "01:00:00"},
    )
    assert run.status == "queued"
    assert run.scheduler and run.scheduler.job_id == "9876"
    action, payload = next(item for item in backend.calls if item[0] == "submit_slurm")
    assert action == "submit_slurm"
    assert payload["slurm_options"] == {
        "gres": "gpu:1",
        "partition": "gpu",
        "time": "01:00:00",
    }
    reconciled = service.reconcile(project_id, run.id)
    assert reconciled.status == "unknown"
    assert reconciled.failure_reason is None


def test_remote_failure_is_unknown_and_never_leaks_credentials(
    remote_workspace: tuple[Path, str, str, Path, RemoteProfileStore],
) -> None:
    workspace, project_id, experiment_id, _project_path, store = remote_workspace
    profile = store.save(_profile())
    backend = FakeRemoteBackend(
        {
            "inspect": {"git": _remote_git(), "environment": _runtime()},
            "submit_direct": RemoteConnectionError("host unavailable"),
        }
    )
    service = RemoteExecutionService(workspace, profile_store=store, backend=backend)
    with pytest.raises(RemoteConnectionError, match="unavailable"):
        service.submit(
            project_id=project_id,
            experiment_id=experiment_id,
            profile_id=profile.id,
            argv=["python", "train.py"],
            environment={"WANDB_API_KEY": "never-persist-this"},
            confirmed=True,
            run_id="remote-uncertain",
        )
    uncertain = service.tracker.get_run(project_id, "remote-uncertain", reconcile=False)
    assert uncertain.status == "unknown"
    assert uncertain.environment_overrides["WANDB_API_KEY"] == "<redacted>"
    registry = (
        workspace / "projects" / "remote-experiment" / "experiments" / "run_registry.yaml"
    ).read_text(encoding="utf-8")
    assert "never-persist-this" not in registry
