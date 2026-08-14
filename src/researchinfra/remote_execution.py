# ruff: noqa: E501
"""Remote-server-first experiment execution over the system OpenSSH client."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

import yaml
from platformdirs import user_config_path

from researchinfra.experiment_tracking import (
    SECRET_KEY_PATTERN,
    ExecutionUnavailableError,
    ExperimentTracker,
    ExperimentTrackingError,
    _artifact_role,
    _observations_from_data,
    _sanitize_remote,
    _validate_argv,
    _validate_run_id,
    _validate_slurm_options,
    _validated_environment,
    capture_git_provenance,
)
from researchinfra.schemas import (
    ArtifactRecord,
    ConfigurationProvenance,
    GitProvenance,
    MetricObservation,
    RemoteExecutionProfile,
    RemoteExecutionProvenance,
    Run,
    RuntimeEnvironmentProvenance,
    SchedulerProvenance,
    utc_now,
)
from researchinfra.workspace_files import read_yaml_mapping, validate_yaml_records, write_yaml


class RemoteExecutionError(ExperimentTrackingError):
    """A bounded remote transport, profile, or lifecycle failure."""


class RemoteConnectionError(RemoteExecutionError):
    """The configured SSH target was unavailable or returned invalid data."""


class RunBackend(Protocol):
    """Execution backend contract independent of local canonical storage."""

    backend_id: str

    def execute(
        self, profile: RemoteExecutionProfile, action: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Execute one bounded backend operation and return structured metadata."""


class RemoteProfileStore:
    """Secret-free remote profiles stored in OS user configuration, never a workspace."""

    def __init__(self, config_dir: str | Path | None = None) -> None:
        self.config_dir = (
            Path(config_dir).expanduser().resolve()
            if config_dir is not None
            else user_config_path("researchinfra", ensure_exists=False)
        )
        self.path = self.config_dir / "remote_profiles.yaml"

    def list(self) -> list[RemoteExecutionProfile]:
        return validate_yaml_records(
            read_yaml_mapping(self.path),
            key="profiles",
            model_type=RemoteExecutionProfile,
            path=self.path,
        )

    def get(self, profile_id: str) -> RemoteExecutionProfile:
        for profile in self.list():
            if profile.id == profile_id:
                return profile
        raise RemoteExecutionError(f"Remote profile not found: {profile_id}")

    def save(self, profile: RemoteExecutionProfile) -> RemoteExecutionProfile:
        _reject_profile_secrets(profile.model_dump(mode="json"))
        profiles = self.list()
        now = utc_now()
        normalized = profile.model_copy(update={"updated_at": now})
        payload = [
            (normalized if item.id == profile.id else item).model_dump(mode="json")
            for item in profiles
        ]
        if not any(item.id == profile.id for item in profiles):
            payload.append(normalized.model_dump(mode="json"))
        write_yaml(self.path, {"profiles": payload})
        return normalized

    def delete(self, profile_id: str) -> None:
        profiles = self.list()
        if not any(item.id == profile_id for item in profiles):
            raise RemoteExecutionError(f"Remote profile not found: {profile_id}")
        write_yaml(
            self.path,
            {
                "profiles": [
                    item.model_dump(mode="json") for item in profiles if item.id != profile_id
                ]
            },
        )


class SSHBackend:
    """Bounded JSON RPC transported through the system OpenSSH client."""

    backend_id = "ssh"

    def __init__(
        self,
        *,
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        timeout: int = 30,
    ) -> None:
        self.runner = runner
        self.timeout = timeout

    def execute(
        self, profile: RemoteExecutionProfile, action: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        ssh = shutil.which("ssh")
        if not ssh:
            raise ExecutionUnavailableError("The system OpenSSH client is not installed.")
        target = _ssh_target(profile)
        command = [
            ssh,
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            f"ConnectTimeout={min(self.timeout, 30)}",
        ]
        if profile.port:
            command.extend(["-p", str(profile.port)])
        # The remote shell string is entirely constant. All user-controlled values travel
        # as JSON on stdin and are consumed by subprocess argv calls in the fixed agent.
        command.extend([target, f"python3 -c {shlex.quote(REMOTE_AGENT)}"])
        request = json.dumps({"action": action, "payload": payload}, separators=(",", ":"))
        try:
            completed = self.runner(
                command,
                input=request,
                capture_output=True,
                text=True,
                check=False,
                timeout=self.timeout,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise RemoteConnectionError(f"SSH operation failed before completion: {exc}") from exc
        if completed.returncode != 0:
            message = completed.stderr.strip()[:1200] or "remote command returned no details"
            raise RemoteConnectionError(f"SSH operation failed: {message}")
        try:
            response = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise RemoteConnectionError(
                "Remote host returned an invalid structured response."
            ) from exc
        if not isinstance(response, dict):
            raise RemoteConnectionError("Remote host returned an unexpected response type.")
        if not response.get("ok"):
            raise RemoteExecutionError(str(response.get("error") or "Remote operation failed."))
        result = response.get("result", {})
        if not isinstance(result, dict):
            raise RemoteConnectionError("Remote operation result was not an object.")
        return result


class SlurmBackend(SSHBackend):
    """Slurm operations executed through SSH on the configured login node."""

    backend_id = "slurm"


class FakeRemoteBackend:
    """Deterministic injected backend used for CI and local dogfooding."""

    backend_id = "fake"

    def __init__(self, responses: dict[str, Any] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def execute(
        self, profile: RemoteExecutionProfile, action: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self.calls.append((action, payload))
        result = self.responses.get(action, {})
        if isinstance(result, Exception):
            raise result
        if callable(result):
            result = result(profile, payload)
        return dict(result)


class RemoteExecutionService:
    """Coordinate remote profiles/backends with durable local canonical Run state."""

    def __init__(
        self,
        workspace: str | Path,
        *,
        profile_store: RemoteProfileStore | None = None,
        backend: RunBackend | None = None,
    ) -> None:
        self.tracker = ExperimentTracker(workspace)
        self.workspace = self.tracker.workspace
        self.projects = self.tracker.projects
        self.profiles = profile_store or RemoteProfileStore()
        self.backend = backend or SSHBackend()

    def test_connection(self, profile_id: str) -> dict[str, Any]:
        profile = self.profiles.get(profile_id)
        result = self.backend.execute(profile, "ping", {})
        return {"profile_id": profile.id, "connected": True, **result}

    def inspect(
        self,
        *,
        project_id: str,
        profile_id: str,
        local_working_directory: str = ".",
        remote_working_directory: str | None = None,
    ) -> dict[str, Any]:
        profile = self.profiles.get(profile_id)
        local = self.tracker._resolve_project_path(
            project_id, local_working_directory, must_exist=True, directory=True
        )
        remote_working = _remote_working_directory(profile, remote_working_directory)
        remote = self.backend.execute(
            profile,
            "inspect",
            {
                "repository_root": profile.remote_repository_root,
                "working_directory": remote_working,
                "conda_environment": profile.conda_environment,
            },
        )
        local_git = capture_git_provenance(local)
        remote_git = _remote_git(remote.get("git"))
        local_sha = local_git.head_sha if local_git else None
        remote_sha = remote_git.head_sha if remote_git else None
        return {
            "profile": _public_profile(profile),
            "local_git": local_git.model_dump(mode="json") if local_git else None,
            "remote_git": remote_git.model_dump(mode="json") if remote_git else None,
            "commit_mismatch": bool(local_sha and remote_sha and local_sha != remote_sha),
            "warning": "Local and remote Git commits differ; no synchronization was performed."
            if local_sha and remote_sha and local_sha != remote_sha
            else None,
            "remote_environment": remote.get("environment"),
            "remote_working_directory": remote_working,
        }

    def submit(
        self,
        *,
        project_id: str,
        experiment_id: str,
        profile_id: str,
        argv: Sequence[str],
        confirmed: bool,
        run_id: str | None = None,
        name: str | None = None,
        remote_working_directory: str | None = None,
        environment: dict[str, str] | None = None,
        seed: int | None = None,
        dataset_ids: Sequence[str] = (),
        dataset_fingerprints: dict[str, str] | None = None,
        model_id: str | None = None,
        checkpoint_id: str | None = None,
        baseline_id: str | None = None,
        ablation_id: str | None = None,
        config_family: str | None = None,
        metrics_paths: Sequence[str] = (),
        artifact_paths: Sequence[str] = (),
        slurm_options: dict[str, str] | None = None,
    ) -> Run:
        if not confirmed:
            raise RemoteExecutionError("Remote submission requires explicit confirmation.")
        self.tracker._require_experiment(project_id, experiment_id)
        profile = self.profiles.get(profile_id)
        clean_argv = _validate_argv(argv)
        actual_environment, persisted_environment = _validated_environment(environment or {})
        identifier = run_id or self.tracker._new_run_id(project_id)
        _validate_run_id(identifier)
        if any(item.id == identifier for item in self.tracker._raw_runs(project_id)):
            raise RemoteExecutionError(f"Run already exists: {identifier}")
        inspection = self.inspect(project_id=project_id, profile_id=profile_id)
        local_git = _remote_git(inspection["local_git"])
        remote_git = _remote_git(inspection["remote_git"])
        remote_working = _remote_working_directory(profile, remote_working_directory)
        remote_run_dir = str(
            PurePosixPath(profile.remote_repository_root) / ".researchinfra-runs" / identifier
        )
        manifest_path = str(PurePosixPath(remote_run_dir) / "run_manifest.json")
        now = utc_now()
        configuration = ConfigurationProvenance(
            cli_arguments=clean_argv[1:],
            environment_whitelist={},
            seed=seed,
            dataset_ids=list(dataset_ids),
            dataset_fingerprints=dataset_fingerprints or {},
            model_id=model_id,
            checkpoint_id=checkpoint_id,
            baseline_id=baseline_id,
            ablation_id=ablation_id,
            config_family=config_family,
        )
        execution = RemoteExecutionProvenance(
            backend="slurm" if profile.scheduler == "slurm" else "ssh",
            profile_id=profile.id,
            host=profile.host,
            remote_repository_root=profile.remote_repository_root,
            remote_working_directory=remote_working,
            remote_run_directory=remote_run_dir,
            remote_manifest_path=manifest_path,
            local_git=local_git,
            remote_git=remote_git,
            commit_mismatch=inspection["commit_mismatch"],
            remote_conda_environment=profile.conda_environment,
            connection_status="connected",
            last_reconciled_at=now,
        )
        run = Run(
            id=identifier,
            project_id=project_id,
            experiment_id=experiment_id,
            name=name or identifier,
            command=shlex.join(clean_argv),
            argv=clean_argv,
            safe_display_command=shlex.join(clean_argv),
            working_directory=remote_working,
            environment_overrides=persisted_environment,
            status="submitted",
            seed=seed,
            created_at=now,
            queued_at=now,
            git=remote_git,
            configuration=configuration,
            runtime_environment=_remote_runtime(inspection.get("remote_environment")),
            scheduler=SchedulerProvenance(
                backend=execution.backend,
                scheduler="slurm" if profile.scheduler == "slurm" else None,
            ),
            execution=execution,
            notes=(
                "Local and remote commits differ; execution used the recorded remote commit."
                if execution.commit_mismatch
                else None
            ),
        )
        self.tracker.save_run(project_id, run)
        payload = {
            "repository_root": profile.remote_repository_root,
            "working_directory": remote_working,
            "run_directory": remote_run_dir,
            "manifest_path": manifest_path,
            "run_id": identifier,
            "experiment_id": experiment_id,
            "argv": _remote_execution_argv(profile, clean_argv),
            "setup_argv": _validate_argv(profile.setup_command) if profile.setup_command else [],
            "environment": actual_environment,
            "safe_environment": persisted_environment,
            "metrics_paths": list(metrics_paths),
            "artifact_paths": list(artifact_paths),
            "git_sha": remote_git.head_sha if remote_git else None,
        }
        action = "submit_slurm" if profile.scheduler == "slurm" else "submit_direct"
        if profile.scheduler == "slurm":
            payload["slurm_options"] = _merged_slurm_options(profile, slurm_options or {})
        try:
            response = self.backend.execute(profile, action, payload)
        except RemoteExecutionError as exc:
            uncertain = run.model_copy(
                update={
                    "status": "unknown",
                    "failure_reason": (
                        "Remote submission could not be confirmed. Reconcile before retrying: "
                        f"{exc}"
                    ),
                    "execution": execution.model_copy(
                        update={"connection_status": "unavailable", "last_reconciled_at": utc_now()}
                    ),
                }
            )
            self.tracker.save_run(project_id, uncertain)
            raise
        status = _remote_status(str(response.get("status", "queued")))
        scheduler = (
            run.scheduler.model_copy(update={"job_id": response.get("job_id")})
            if run.scheduler
            else None
        )
        execution = execution.model_copy(
            update={
                "remote_pid": response.get("pid"),
                "last_reconciled_at": utc_now(),
            }
        )
        return self.tracker.save_run(
            project_id,
            run.model_copy(
                update={
                    "status": status,
                    "started_at": utc_now() if status == "running" else None,
                    "scheduler": scheduler,
                    "execution": execution,
                }
            ),
        )

    def reconcile(self, project_id: str, run_id: str) -> Run:
        run = self.tracker.get_run(project_id, run_id, reconcile=False)
        execution = _require_remote_execution(run)
        profile = self.profiles.get(execution.profile_id or "")
        try:
            response = self.backend.execute(profile, "status", _remote_run_payload(run))
        except RemoteExecutionError:
            updated_execution = execution.model_copy(
                update={"connection_status": "unavailable", "last_reconciled_at": utc_now()}
            )
            return self.tracker.save_run(
                project_id,
                run.model_copy(update={"status": "unknown", "execution": updated_execution}),
            )
        status = _remote_status(str(response.get("status", "unknown")))
        finished_at = _remote_datetime(response.get("finished_at"))
        started_at = _remote_datetime(response.get("started_at")) or run.started_at
        scheduler = run.scheduler
        if scheduler:
            scheduler = scheduler.model_copy(
                update={
                    "job_id": response.get("job_id") or scheduler.job_id,
                    "queue": response.get("queue") or scheduler.queue,
                    "node": response.get("node") or scheduler.node,
                }
            )
        updated_execution = execution.model_copy(
            update={
                "remote_pid": response.get("pid") or execution.remote_pid,
                "connection_status": "connected",
                "last_reconciled_at": utc_now(),
            }
        )
        duration = None
        if started_at and finished_at:
            duration = max(0.0, (finished_at - started_at).total_seconds())
        return self.tracker.save_run(
            project_id,
            run.model_copy(
                update={
                    "status": status,
                    "started_at": started_at,
                    "finished_at": finished_at,
                    "duration_seconds": duration,
                    "exit_code": response.get("exit_code"),
                    "failure_reason": response.get("failure_reason"),
                    "scheduler": scheduler,
                    "execution": updated_execution,
                }
            ),
        )

    def cancel(self, project_id: str, run_id: str, *, confirmed: bool) -> Run:
        if not confirmed:
            raise RemoteExecutionError("Remote cancellation requires explicit confirmation.")
        run = self.tracker.get_run(project_id, run_id, reconcile=False)
        execution = _require_remote_execution(run)
        profile = self.profiles.get(execution.profile_id or "")
        response = self.backend.execute(profile, "cancel", _remote_run_payload(run))
        return self.tracker.save_run(
            project_id,
            run.model_copy(
                update={
                    "status": "cancelled",
                    "finished_at": utc_now(),
                    "failure_reason": "Cancelled through an explicitly confirmed remote action.",
                    "execution": execution.model_copy(
                        update={"connection_status": "connected", "last_reconciled_at": utc_now()}
                    ),
                    "exit_code": response.get("exit_code"),
                }
            ),
        )

    def logs(
        self,
        project_id: str,
        run_id: str,
        *,
        stream: str = "stdout",
        limit: int = 200,
        query: str | None = None,
    ) -> dict[str, Any]:
        if stream not in {"stdout", "stderr"}:
            raise RemoteExecutionError("Remote log stream must be stdout or stderr.")
        run = self.tracker.get_run(project_id, run_id, reconcile=False)
        execution = _require_remote_execution(run)
        profile = self.profiles.get(execution.profile_id or "")
        return self.backend.execute(
            profile,
            "logs",
            {
                **_remote_run_payload(run),
                "stream": stream,
                "limit": min(2000, max(1, limit)),
                "query": query,
            },
        )

    def list_artifacts(self, project_id: str, run_id: str) -> list[ArtifactRecord]:
        run = self.tracker.get_run(project_id, run_id, reconcile=False)
        execution = _require_remote_execution(run)
        profile = self.profiles.get(execution.profile_id or "")
        response = self.backend.execute(profile, "artifacts", _remote_run_payload(run))
        records: list[ArtifactRecord] = []
        for index, item in enumerate(response.get("artifacts", [])):
            if not isinstance(item, dict) or not item.get("path"):
                continue
            remote_path = str(item["path"])
            records.append(
                ArtifactRecord(
                    id=f"artifact-{run.id}-remote-{index + 1:04d}",
                    run_id=run.id,
                    path=f"ssh://{profile.id}{remote_path}",
                    type=Path(remote_path).suffix.removeprefix(".") or "file",
                    size_bytes=max(0, int(item.get("size_bytes", 0))),
                    sha256=item.get("sha256"),
                    modified_at=_remote_datetime(item.get("modified_at")) or utc_now(),
                    role=_artifact_role(Path(remote_path)),
                    storage_backend="ssh",
                    remote_profile_id=profile.id,
                    remote_path=remote_path,
                    synchronization_state="available_remote",
                )
            )
        updated = run.model_copy(
            update={
                "artifact_manifest": records,
                "artifacts": [item.path for item in records],
            }
        )
        self.tracker.save_run(project_id, updated)
        return records

    def fetch_artifact(
        self,
        project_id: str,
        run_id: str,
        artifact_id: str,
        *,
        confirmed: bool,
        max_bytes: int = 100 * 1024 * 1024,
    ) -> ArtifactRecord:
        if not confirmed:
            raise RemoteExecutionError("Artifact materialization requires explicit confirmation.")
        run = self.tracker.get_run(project_id, run_id, reconcile=False)
        execution = _require_remote_execution(run)
        artifact = next((item for item in run.artifact_manifest if item.id == artifact_id), None)
        if not artifact or not artifact.remote_path:
            raise RemoteExecutionError(f"Remote artifact not found: {artifact_id}")
        profile = self.profiles.get(execution.profile_id or "")
        response = self.backend.execute(
            profile,
            "fetch",
            {
                **_remote_run_payload(run),
                "path": artifact.remote_path,
                "max_bytes": min(max(1, max_bytes), 100 * 1024 * 1024),
            },
        )
        try:
            content = base64.b64decode(str(response["base64"]), validate=True)
        except (KeyError, ValueError) as exc:
            raise RemoteConnectionError("Remote artifact response was invalid.") from exc
        digest = hashlib.sha256(content).hexdigest()
        if response.get("sha256") and response["sha256"] != digest:
            raise RemoteConnectionError("Fetched artifact hash did not match remote metadata.")
        project = self.projects.get(project_id)
        destination = (
            self.projects.path_for(project)
            / "results"
            / "remote_artifacts"
            / run.id
            / Path(artifact.remote_path).name
        )
        _atomic_write_bytes(destination, content)
        materialized = artifact.model_copy(
            update={
                "path": str(destination.relative_to(self.workspace)),
                "sha256": digest,
                "storage_backend": "ssh",
                "synchronization_state": "materialized",
                "local_materialized_path": str(destination.relative_to(self.workspace)),
            }
        )
        manifest = [
            materialized if item.id == artifact.id else item for item in run.artifact_manifest
        ]
        self.tracker.save_run(
            project_id,
            run.model_copy(
                update={
                    "artifact_manifest": manifest,
                    "artifacts": [item.path for item in manifest],
                }
            ),
        )
        return materialized

    def refresh_metrics(self, project_id: str, run_id: str, *, remote_path: str) -> Run:
        run = self.tracker.get_run(project_id, run_id, reconcile=False)
        execution = _require_remote_execution(run)
        profile = self.profiles.get(execution.profile_id or "")
        response = self.backend.execute(
            profile,
            "read_metrics",
            {**_remote_run_payload(run), "path": remote_path, "max_bytes": 10 * 1024 * 1024},
        )
        observations, metrics = _parse_remote_metric_content(
            str(response.get("content", "")),
            suffix=PurePosixPath(remote_path).suffix,
            source_path=f"ssh://{profile.id}{remote_path}",
        )
        if not metrics:
            raise RemoteExecutionError("Remote metrics contained no unambiguous numeric values.")
        return self.tracker.save_run(
            project_id,
            run.model_copy(update={"metrics": metrics, "metric_series": observations}),
        )


def _public_profile(profile: RemoteExecutionProfile) -> dict[str, Any]:
    return profile.model_dump(mode="json")


def _reject_profile_secrets(value: dict[str, Any]) -> None:
    for key, item in value.items():
        if SECRET_KEY_PATTERN.search(key) and item is not None and item not in ("", [], {}):
            raise RemoteExecutionError(f"Remote profiles cannot store secret field: {key}")
        if isinstance(item, dict):
            _reject_profile_secrets(item)


def _ssh_target(profile: RemoteExecutionProfile) -> str:
    component = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
    if not component.fullmatch(profile.host):
        raise RemoteExecutionError("SSH host must be a host name or SSH config alias.")
    if profile.username and not component.fullmatch(profile.username):
        raise RemoteExecutionError("SSH username contains unsupported characters.")
    return f"{profile.username}@{profile.host}" if profile.username else profile.host


def _remote_working_directory(profile: RemoteExecutionProfile, override: str | None) -> str:
    value = override or profile.remote_working_directory_template or profile.remote_repository_root
    path = PurePosixPath(value)
    root = PurePosixPath(profile.remote_repository_root)
    if not path.is_absolute() or path != root and root not in path.parents:
        raise RemoteExecutionError(
            "Remote working directory must stay inside the remote repository."
        )
    return str(path)


def _remote_execution_argv(profile: RemoteExecutionProfile, argv: Sequence[str]) -> list[str]:
    command = list(argv)
    if profile.conda_environment:
        command = ["conda", "run", "-n", profile.conda_environment, *command]
    return _validate_argv(command)


def _merged_slurm_options(
    profile: RemoteExecutionProfile, values: dict[str, str]
) -> dict[str, str]:
    merged = dict(profile.default_resources)
    if profile.default_partition:
        merged.setdefault("partition", profile.default_partition)
    if profile.default_account:
        merged.setdefault("account", profile.default_account)
    if profile.default_qos:
        merged.setdefault("qos", profile.default_qos)
    merged.update(values)
    allowed_extra = {"account", "qos"}
    core = {key: value for key, value in merged.items() if key not in allowed_extra}
    clean = _validate_slurm_options(core)
    for key in allowed_extra:
        if key in merged:
            value = str(merged[key])
            if not value or any(character in value for character in "\r\n\x00"):
                raise RemoteExecutionError(f"Invalid Slurm option: {key}")
            clean[key] = value
    return clean


def _remote_git(value: Any) -> GitProvenance | None:
    if not isinstance(value, dict):
        return None
    record = GitProvenance.model_validate(value)
    return record.model_copy(update={"remote_url": _sanitize_remote(record.remote_url)})


def _remote_runtime(value: Any) -> RuntimeEnvironmentProvenance | None:
    if not isinstance(value, dict):
        return None
    try:
        return RuntimeEnvironmentProvenance.model_validate(value)
    except ValueError:
        return None


def _require_remote_execution(run: Run) -> RemoteExecutionProvenance:
    if not run.execution or run.execution.backend not in {"ssh", "slurm"}:
        raise RemoteExecutionError(f"Run is not remote: {run.id}")
    return run.execution


def _remote_run_payload(run: Run) -> dict[str, Any]:
    execution = _require_remote_execution(run)
    return {
        "repository_root": execution.remote_repository_root,
        "run_directory": execution.remote_run_directory,
        "manifest_path": execution.remote_manifest_path,
        "pid": execution.remote_pid,
        "job_id": run.scheduler.job_id if run.scheduler else None,
        "backend": execution.backend,
    }


def _remote_status(value: str) -> str:
    normalized = value.strip().casefold().split("+", maxsplit=1)[0]
    mapping = {
        "planned": "planned",
        "submitted": "submitted",
        "pending": "queued",
        "queued": "queued",
        "configuring": "queued",
        "running": "running",
        "completing": "running",
        "completed": "completed",
        "failed": "failed",
        "timeout": "failed",
        "out_of_memory": "failed",
        "cancelled": "cancelled",
        "canceled": "cancelled",
        "interrupted": "interrupted",
        "unknown": "unknown",
    }
    return mapping.get(normalized, "unknown")


def _remote_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _parse_remote_metric_content(
    content: str, *, suffix: str, source_path: str
) -> tuple[list[MetricObservation], dict[str, float]]:
    suffix = suffix.casefold()
    if suffix in {".yaml", ".yml"}:
        raw: Any = yaml.safe_load(content)
    elif suffix == ".json":
        raw = json.loads(content)
    elif suffix == ".jsonl":
        raw = [json.loads(line) for line in content.splitlines() if line.strip()]
    elif suffix == ".csv":
        raw = list(csv.DictReader(io.StringIO(content)))
    else:
        raise RemoteExecutionError("Remote metric refresh supports JSON, JSONL, YAML, or CSV.")
    return _observations_from_data(raw, mapping=None, source_path=source_path)


def _atomic_write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    finally:
        Path(temporary_name).unlink(missing_ok=True)


REMOTE_WRAPPER = r"""
import base64,json,os,subprocess,sys,traceback
from datetime import datetime,timezone
p=json.loads(base64.b64decode(sys.argv[1]).decode())
m=p["manifest_path"]
def now(): return datetime.now(timezone.utc).isoformat()
def save(d):
 t=m+".tmp"; open(t,"w",encoding="utf-8").write(json.dumps(d,indent=2)+"\n"); os.replace(t,m)
d=json.load(open(m,encoding="utf-8")); d.update(status="running",started_at=now(),pid=os.getpid()); save(d)
try:
 with open(p["stdout_path"],"a",encoding="utf-8") as out, open(p["stderr_path"],"a",encoding="utf-8") as err:
  if p.get("setup_argv"):
   setup=subprocess.run(p["setup_argv"],cwd=p["working_directory"],env={**os.environ,**p["environment"]},stdin=subprocess.DEVNULL,stdout=out,stderr=err,check=False)
   if setup.returncode: raise RuntimeError("Remote setup command failed with code %s"%setup.returncode)
  c=subprocess.run(p["argv"],cwd=p["working_directory"],env={**os.environ,**p["environment"]},stdin=subprocess.DEVNULL,stdout=out,stderr=err,check=False)
 d.update(status="completed" if c.returncode==0 else "failed",exit_code=c.returncode,finished_at=now()); save(d)
except BaseException as e:
 d.update(status="failed",failure_reason=str(e),finished_at=now()); save(d); traceback.print_exc()
""".strip()


REMOTE_AGENT = (
    r"""
import base64,hashlib,json,os,platform,shlex,shutil,signal,socket,subprocess,sys
from datetime import datetime,timezone
from pathlib import Path
def now(): return datetime.now(timezone.utc).isoformat()
def contained(raw,root):
 p=Path(raw).expanduser().resolve(); r=Path(root).expanduser().resolve(); p.relative_to(r); return p
def save(path,data):
 path.parent.mkdir(parents=True,exist_ok=True); temp=path.with_name("."+path.name+".tmp"); temp.write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8"); os.replace(temp,path)
def git(cwd):
 def g(*a):
  c=subprocess.run(["git",*a],cwd=cwd,capture_output=True,text=True,check=False,timeout=10); return c.stdout.strip() if c.returncode==0 else None
 root=g("rev-parse","--show-toplevel")
 if not root:return None
 status=g("status","--porcelain=v1") or ""; diff=g("diff","--binary") or ""
 return {"repository_root":root,"remote_url":g("remote","get-url","origin"),"branch":g("branch","--show-current"),"head_sha":g("rev-parse","HEAD"),"dirty":bool(status),"changed_files":[x[3:] for x in status.splitlines()[:200]],"diff_hash":hashlib.sha256(diff.encode()).hexdigest() if diff else None,"patch_path":None,"submodules":{}}
def environment(name):
 code=('import importlib.metadata,json,os,platform,socket\n'
 'd={"python_version":platform.python_version(),"operating_system":platform.platform(),"architecture":platform.machine(),"hostname":socket.gethostname(),"conda_environment":os.environ.get("CONDA_DEFAULT_ENV"),"python_packages":{x.metadata.get("Name"):x.version for x in importlib.metadata.distributions() if x.metadata.get("Name")},"pytorch_version":None,"cuda_runtime":None,"cuda_driver":None,"cudnn_version":None,"gpu_models":[],"gpu_count":0,"gpu_memory_bytes":[],"cpu":platform.processor() or None,"cpu_count":os.cpu_count(),"total_ram_bytes":None}\n'
 'try:\n d["total_ram_bytes"]=os.sysconf("SC_PAGE_SIZE")*os.sysconf("SC_PHYS_PAGES")\nexcept (AttributeError,ValueError,OSError): pass\n'
 'try:\n import torch\n d.update(pytorch_version=torch.__version__,cuda_runtime=torch.version.cuda,cudnn_version=str(torch.backends.cudnn.version()) if torch.backends.cudnn.is_available() else None,gpu_count=torch.cuda.device_count(),gpu_models=[torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())],gpu_memory_bytes=[torch.cuda.get_device_properties(i).total_memory for i in range(torch.cuda.device_count())])\nexcept (ImportError,RuntimeError): pass\n'
 'print(json.dumps(d))')
 argv=["conda","run","-n",name,"python","-c",code] if name else ["python3","-c",code]
 c=subprocess.run(argv,capture_output=True,text=True,check=False,timeout=30)
 if c.returncode!=0:return None
 data=json.loads(c.stdout)
 if shutil.which("nvidia-smi"):
  n=subprocess.run(["nvidia-smi","--query-gpu=name,memory.total,driver_version","--format=csv,noheader,nounits"],capture_output=True,text=True,check=False,timeout=15)
  if n.returncode==0 and n.stdout.strip():
   rows=[[v.strip() for v in row.split(",")] for row in n.stdout.splitlines() if row.strip()]; data["gpu_models"]=[row[0] for row in rows]; data["gpu_count"]=len(rows); data["gpu_memory_bytes"]=[int(float(row[1])*1024*1024) for row in rows]; data["cuda_driver"]=rows[0][2] if rows and len(rows[0])>2 else None
 return data
req=json.loads(sys.stdin.read()); action=req["action"]; p=req.get("payload",{}); result={}
try:
 if action=="ping": result={"host":socket.gethostname(),"time":now()}
 elif action=="inspect":
  root=Path(p["repository_root"]).expanduser().resolve(); cwd=contained(p["working_directory"],root); result={"git":git(cwd),"environment":environment(p.get("conda_environment"))}
 elif action in {"submit_direct","submit_slurm"}:
  root=Path(p["repository_root"]).expanduser().resolve(); cwd=contained(p["working_directory"],root); rd=contained(p["run_directory"],root); rd.mkdir(parents=True,exist_ok=True); manifest=contained(p["manifest_path"],rd)
  data={"run_id":p["run_id"],"experiment_id":p["experiment_id"],"command":shlex.join(p["argv"]),"status":"submitted","created_at":now(),"git_sha":p.get("git_sha"),"environment":p.get("safe_environment",{}),"metrics_paths":p.get("metrics_paths",[]),"artifact_paths":p.get("artifact_paths",[]),"backend":"slurm" if action=="submit_slurm" else "ssh"}; save(manifest,data)
  out=rd/"stdout.log"; err=rd/"stderr.log"
  if action=="submit_direct":
   wrapper={"manifest_path":str(manifest),"stdout_path":str(out),"stderr_path":str(err),"argv":p["argv"],"setup_argv":p.get("setup_argv",[]),"working_directory":str(cwd),"environment":p.get("environment",{})}; encoded=base64.b64encode(json.dumps(wrapper).encode()).decode(); proc=subprocess.Popen(["python3","-c","""
    + repr(REMOTE_WRAPPER)
    + r""",encoded],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True); data.update(status="running",pid=proc.pid,started_at=now()); save(manifest,data); result={"status":"running","pid":proc.pid,"manifest_path":str(manifest)}
  else:
   lines=["#!/bin/sh","set -eu"]+["#SBATCH --%s=%s"%(k,v) for k,v in sorted(p.get("slurm_options",{}).items())]+["#SBATCH --output="+str(out),"#SBATCH --error="+str(err),"cd "+shlex.quote(str(cwd))]+([shlex.join(p["setup_argv"])] if p.get("setup_argv") else [])+[shlex.join(p["argv"])]; script=rd/"submit.sbatch"; script.write_text("\n".join(lines)+"\n",encoding="utf-8"); c=subprocess.run(["sbatch","--parsable",str(script)],capture_output=True,text=True,check=False,timeout=30);
   if c.returncode!=0: raise RuntimeError(c.stderr.strip() or "sbatch failed")
   job=c.stdout.strip().split(";",1)[0]; data.update(status="queued",job_id=job); save(manifest,data); result={"status":"queued","job_id":job,"manifest_path":str(manifest)}
 elif action=="status":
  root=Path(p["repository_root"]).expanduser().resolve(); rd=contained(p["run_directory"],root); manifest=contained(p["manifest_path"],rd); data=json.loads(manifest.read_text(encoding="utf-8"))
  if p.get("backend")=="slurm" and p.get("job_id"):
   c=subprocess.run(["squeue","--noheader","--jobs",str(p["job_id"]),"--format","%T|%P|%N"],capture_output=True,text=True,check=False,timeout=30)
   if c.returncode==0 and c.stdout.strip():
    parts=c.stdout.strip().split("|",2); data.update(status=parts[0],queue=parts[1] if len(parts)>1 else None,node=parts[2] if len(parts)>2 else None)
   else:
    a=subprocess.run(["sacct","-n","-X","-j",str(p["job_id"]),"--format","State,ExitCode","-P"],capture_output=True,text=True,check=False,timeout=30)
    if a.returncode==0 and a.stdout.strip():
     parts=a.stdout.strip().splitlines()[0].split("|",1); data.update(status=parts[0],exit_code=int(parts[1].split(":",1)[0]) if len(parts)>1 and parts[1] else None,finished_at=data.get("finished_at") or now())
  elif data.get("status")=="running" and data.get("pid"):
   try: os.kill(int(data["pid"]),0)
   except ProcessLookupError: data.update(status="unknown",failure_reason="Remote PID disappeared before manifest completion.")
  result=data
 elif action=="cancel":
  if p.get("backend")=="slurm" and p.get("job_id"): c=subprocess.run(["scancel",str(p["job_id"])],capture_output=True,text=True,check=False,timeout=30)
  elif p.get("pid"): os.killpg(int(p["pid"]),signal.SIGTERM)
  result={"cancelled":True}
 elif action=="logs":
  root=Path(p["repository_root"]).expanduser().resolve(); rd=contained(p["run_directory"],root); path=rd/("stdout.log" if p.get("stream")=="stdout" else "stderr.log"); raw=path.read_bytes()[-2097152:] if path.exists() else b""; lines=raw.decode("utf-8",errors="replace").splitlines(); q=p.get("query"); lines=[x for x in lines if not q or q.casefold() in x.casefold()]; result={"stream":p.get("stream"),"lines":lines[-int(p.get("limit",200)):],"truncated":path.exists() and path.stat().st_size>2097152,"remote_path":str(path)}
 elif action=="artifacts":
  root=Path(p["repository_root"]).expanduser().resolve(); rd=contained(p["run_directory"],root); items=[]
  for path in list(rd.rglob("*"))[:1000]:
   if path.is_file() and path.name!="run_manifest.json":
    stat=path.stat(); digest=None
    if stat.st_size<=104857600:
     h=hashlib.sha256(); f=open(path,"rb")
     while chunk:=f.read(1048576): h.update(chunk)
     f.close(); digest=h.hexdigest()
    items.append({"path":str(path),"size_bytes":stat.st_size,"sha256":digest,"modified_at":datetime.fromtimestamp(stat.st_mtime,tz=timezone.utc).isoformat()})
  result={"artifacts":items}
 elif action in {"fetch","read_metrics"}:
  root=Path(p["repository_root"]).expanduser().resolve(); path=contained(p["path"],root); size=path.stat().st_size
  if size>int(p["max_bytes"]): raise RuntimeError("Remote file exceeds the explicit transfer limit.")
  content=path.read_bytes(); result={"sha256":hashlib.sha256(content).hexdigest(),"size_bytes":len(content)}
  if action=="fetch": result["base64"]=base64.b64encode(content).decode()
  else: result["content"]=content.decode("utf-8")
 else: raise RuntimeError("Unsupported remote action")
 print(json.dumps({"ok":True,"result":result},default=str))
except BaseException as e: print(json.dumps({"ok":False,"error":str(e)}))
""".strip()
)
