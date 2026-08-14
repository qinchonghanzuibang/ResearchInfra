"""Local-first reproducible run execution, import, provenance, and analysis."""

from __future__ import annotations

import csv
import hashlib
import importlib
import importlib.metadata
import itertools
import json
import math
import mimetypes
import os
import platform
import re
import shlex
import shutil
import signal
import socket
import statistics
import subprocess
import threading
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import yaml

from researchinfra.schemas import (
    AggregateMetric,
    AnalysisSpec,
    ArtifactRecord,
    ConfigurationProvenance,
    ExternalRunSource,
    FigureRecord,
    GitProvenance,
    MetricObservation,
    Run,
    RunGroup,
    RuntimeEnvironmentProvenance,
    SchedulerProvenance,
    StatisticalComparison,
    TableCellProvenance,
    TableRecord,
    utc_now,
)
from researchinfra.workflows import ProjectService
from researchinfra.workspace import require_workspace
from researchinfra.workspace_files import (
    atomic_write_text,
    read_yaml_mapping,
    validate_yaml_model,
    validate_yaml_records,
    write_yaml,
)


class ExperimentTrackingError(RuntimeError):
    """A safe, user-facing experiment tracking failure."""


class ExecutionUnavailableError(ExperimentTrackingError):
    """Raised when an optional local capability is unavailable."""


TERMINAL_RUN_STATES = {"completed", "failed", "cancelled", "interrupted", "imported"}
SECRET_KEY_PATTERN = re.compile(
    r"(?:secret|token|password|passwd|api[_-]?key|credential|private[_-]?key)", re.I
)
ENVIRONMENT_KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
MAX_CONFIG_BYTES = 2 * 1024 * 1024
MAX_LOG_READ_BYTES = 2 * 1024 * 1024
MAX_LOG_LINES = 2_000
MAX_CHANGED_FILES = 200


class ExperimentTracker:
    """Shared service for canonical experiment execution and derived analyses."""

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = require_workspace(workspace)
        self.projects = ProjectService(self.workspace)
        self._processes: dict[tuple[str, str], subprocess.Popen[str]] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # Canonical run records

    def list_runs(self, project_id: str) -> list[Run]:
        """Load old and rich Run records through the same additive schema."""

        path = self._registry_path(project_id)
        runs = validate_yaml_records(read_yaml_mapping(path), key="runs", model_type=Run, path=path)
        return [self._reconcile(project_id, run) for run in runs]

    def get_run(self, project_id: str, run_id: str, *, reconcile: bool = True) -> Run:
        for run in self.list_runs(project_id) if reconcile else self._raw_runs(project_id):
            if run.id == run_id:
                return run
        raise ExperimentTrackingError(f"Run not found: {run_id}")

    def save_run(self, project_id: str, run: Run) -> Run:
        """Atomically synchronize the registry and inspectable per-run snapshot."""

        project = self.projects.get(project_id)
        if run.project_id not in {None, project.id}:
            raise ExperimentTrackingError("Run project provenance does not match its registry.")
        normalized = run.model_copy(
            update={
                "project_id": project.id,
                "record_fingerprint": _run_fingerprint(run),
            }
        )
        with self._lock:
            path = self._registry_path(project.id)
            data = read_yaml_mapping(path)
            existing = validate_yaml_records(data, key="runs", model_type=Run, path=path)
            replaced = False
            payload: list[dict[str, Any]] = []
            for item in existing:
                if item.id == normalized.id:
                    payload.append(normalized.model_dump(mode="json"))
                    replaced = True
                else:
                    payload.append(item.model_dump(mode="json"))
            if not replaced:
                payload.append(normalized.model_dump(mode="json"))
            data.update({"project_id": project.id, "runs": payload})
            data.setdefault(
                "warnings",
                ["Run presence alone does not establish scientific support."],
            )
            write_yaml(path, data)
            write_yaml(
                self._run_directory(project.id, normalized.id) / "run.yaml",
                normalized.model_dump(mode="json"),
            )
        return normalized

    def create_imported_run(
        self,
        *,
        project_id: str,
        experiment_id: str,
        run_id: str,
        metrics: dict[str, Any],
        metric_series: Sequence[MetricObservation] = (),
        configuration: ConfigurationProvenance | None = None,
        external_source: ExternalRunSource | None = None,
        artifacts: Sequence[str] = (),
        name: str | None = None,
    ) -> Run:
        self._require_experiment(project_id, experiment_id)
        _validate_run_id(run_id)
        if any(item.id == run_id for item in self._raw_runs(project_id)):
            raise ExperimentTrackingError(f"Run already exists: {run_id}")
        now = utc_now()
        run = Run(
            id=run_id,
            project_id=project_id,
            experiment_id=experiment_id,
            name=name,
            status="imported",
            metrics=_safe_metric_mapping(metrics),
            metric_series=list(metric_series),
            configuration=configuration,
            external_source=external_source,
            created_at=now,
            started_at=now,
            finished_at=now,
            notes="Imported run; external values were copied into canonical ResearchInfra state.",
        )
        saved = self.save_run(project_id, run)
        return self.refresh_artifacts(project_id, saved.id, list(artifacts)) if artifacts else saved

    # ------------------------------------------------------------------
    # Guarded local execution and reconciliation

    def launch(
        self,
        *,
        project_id: str,
        experiment_id: str,
        argv: Sequence[str],
        working_directory: str,
        confirmed: bool,
        run_id: str | None = None,
        name: str | None = None,
        environment: dict[str, str] | None = None,
        environment_whitelist: Sequence[str] = (),
        config_files: Sequence[str] = (),
        seed: int | None = None,
        dataset_ids: Sequence[str] = (),
        dataset_fingerprints: dict[str, str] | None = None,
        model_id: str | None = None,
        checkpoint_id: str | None = None,
        baseline_id: str | None = None,
        ablation_id: str | None = None,
        config_family: str | None = None,
        group_id: str | None = None,
        parent_run_id: str | None = None,
        retry_of_run_id: str | None = None,
        metrics_paths: Sequence[str] = (),
        artifact_paths: Sequence[str] = (),
        capture_patch: bool = False,
        wait: bool = False,
    ) -> Run:
        """Launch one reviewed argv command without shell interpolation."""

        if not confirmed:
            raise ExperimentTrackingError("Run execution requires explicit confirmation.")
        self._require_experiment(project_id, experiment_id)
        clean_argv = _validate_argv(argv)
        working = self._resolve_project_path(
            project_id, working_directory, must_exist=True, directory=True
        )
        clean_environment, persisted_environment = _validated_environment(environment or {})
        identifier = run_id or self._new_run_id(project_id)
        _validate_run_id(identifier)
        if any(item.id == identifier for item in self._raw_runs(project_id)):
            raise ExperimentTrackingError(f"Run already exists: {identifier}")

        run_dir = self._run_directory(project_id, identifier)
        log_dir = run_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        stdout_path = log_dir / "stdout.log"
        stderr_path = log_dir / "stderr.log"
        config = self._capture_configuration(
            project_id=project_id,
            run_id=identifier,
            argv=clean_argv,
            config_files=config_files,
            environment_whitelist=environment_whitelist,
            seed=seed,
            dataset_ids=dataset_ids,
            dataset_fingerprints=dataset_fingerprints or {},
            model_id=model_id,
            checkpoint_id=checkpoint_id,
            baseline_id=baseline_id,
            ablation_id=ablation_id,
            config_family=config_family,
        )
        git = capture_git_provenance(working)
        if git and capture_patch and git.dirty:
            patch = _git_output(working, ["diff", "--binary"], limit=10 * 1024 * 1024)
            if patch:
                patch_path = run_dir / "git.patch"
                atomic_write_text(patch_path, patch)
                git = git.model_copy(update={"patch_path": self._relative(patch_path)})
        now = utc_now()
        queued = Run(
            id=identifier,
            project_id=project_id,
            experiment_id=experiment_id,
            name=name or identifier,
            group_id=group_id,
            parent_run_id=parent_run_id,
            retry_of_run_id=retry_of_run_id,
            command=shlex.join(clean_argv),
            argv=clean_argv,
            safe_display_command=shlex.join(clean_argv),
            working_directory=self._relative(working),
            environment_overrides=persisted_environment,
            status="queued",
            seed=seed,
            created_at=now,
            queued_at=now,
            stdout_path=self._relative(stdout_path),
            stderr_path=self._relative(stderr_path),
            git=git,
            configuration=config,
            runtime_environment=capture_runtime_environment(),
            scheduler=capture_scheduler_environment(),
        )
        self.save_run(project_id, queued)

        process_environment = os.environ.copy()
        process_environment.update(clean_environment)
        stdout_handle = stdout_path.open("w", encoding="utf-8")
        stderr_handle = stderr_path.open("w", encoding="utf-8")
        try:
            process = subprocess.Popen(  # noqa: S603 - explicit reviewed argv, shell disabled
                clean_argv,
                cwd=working,
                env=process_environment,
                stdin=subprocess.DEVNULL,
                stdout=stdout_handle,
                stderr=stderr_handle,
                text=True,
                shell=False,
                start_new_session=True,
            )
        except OSError as exc:
            stdout_handle.close()
            stderr_handle.close()
            failed = queued.model_copy(
                update={
                    "status": "failed",
                    "finished_at": utc_now(),
                    "failure_reason": f"Could not start executable: {exc.strerror or exc}",
                }
            )
            self.save_run(project_id, failed)
            return failed

        running = queued.model_copy(
            update={
                "status": "running",
                "started_at": utc_now(),
                "pid": process.pid,
                "process_group_id": process.pid,
            }
        )
        self.save_run(project_id, running)
        with self._lock:
            self._processes[(project_id, identifier)] = process
        if wait:
            self._finish_process(
                project_id,
                identifier,
                process,
                stdout_handle,
                stderr_handle,
                list(metrics_paths),
                list(artifact_paths),
            )
            return self.get_run(project_id, identifier)
        thread = threading.Thread(
            target=self._finish_process,
            args=(
                project_id,
                identifier,
                process,
                stdout_handle,
                stderr_handle,
                list(metrics_paths),
                list(artifact_paths),
            ),
            daemon=True,
            name=f"researchinfra-run-{identifier}",
        )
        thread.start()
        return running

    def cancel(self, project_id: str, run_id: str, *, confirmed: bool) -> Run:
        if not confirmed:
            raise ExperimentTrackingError("Run cancellation requires explicit confirmation.")
        run = self.get_run(project_id, run_id)
        if run.status != "running":
            raise ExperimentTrackingError(f"Run is not running: {run.status}")
        cancelled = run.model_copy(
            update={
                "status": "cancelled",
                "finished_at": utc_now(),
                "failure_reason": "Cancelled by an explicitly confirmed user action.",
            }
        )
        self.save_run(project_id, cancelled)
        try:
            if run.process_group_id and hasattr(os, "killpg"):
                os.killpg(run.process_group_id, signal.SIGTERM)
            elif run.pid:
                os.kill(run.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        return self.get_run(project_id, run_id, reconcile=False)

    def log_lines(
        self,
        project_id: str,
        run_id: str,
        *,
        stream: str = "stdout",
        limit: int = 200,
        query: str | None = None,
    ) -> dict[str, Any]:
        if stream not in {"stdout", "stderr"}:
            raise ExperimentTrackingError("Log stream must be stdout or stderr.")
        limit = max(1, min(limit, MAX_LOG_LINES))
        run = self.get_run(project_id, run_id)
        relative = run.stdout_path if stream == "stdout" else run.stderr_path
        if not relative:
            return {"stream": stream, "lines": [], "truncated": False, "path": None}
        path = self._resolve_workspace_path(relative, must_exist=True)
        lines, truncated = _tail_text(path, max_bytes=MAX_LOG_READ_BYTES)
        if query:
            needle = query.casefold()
            lines = [line for line in lines if needle in line.casefold()]
        return {
            "stream": stream,
            "lines": lines[-limit:],
            "truncated": truncated or len(lines) > limit,
            "path": relative,
        }

    def log_path(self, project_id: str, run_id: str, *, stream: str) -> Path:
        """Resolve one durable local log path for an explicit open/download action."""

        if stream not in {"stdout", "stderr"}:
            raise ExperimentTrackingError("Log stream must be stdout or stderr.")
        run = self.get_run(project_id, run_id)
        relative = run.stdout_path if stream == "stdout" else run.stderr_path
        if not relative:
            raise ExperimentTrackingError(f"Run has no {stream} log: {run_id}")
        return self._resolve_workspace_path(relative, must_exist=True)

    def _finish_process(
        self,
        project_id: str,
        run_id: str,
        process: subprocess.Popen[str],
        stdout_handle: Any,
        stderr_handle: Any,
        metrics_paths: list[str],
        artifact_paths: list[str],
    ) -> None:
        exit_code = process.wait()
        stdout_handle.close()
        stderr_handle.close()
        with self._lock:
            self._processes.pop((project_id, run_id), None)
        current = self.get_run(project_id, run_id, reconcile=False)
        finished = utc_now()
        started = current.started_at or current.created_at
        duration = max(0.0, (finished - started).total_seconds())
        status = current.status
        if status != "cancelled":
            status = "completed" if exit_code == 0 else "failed"
        failure = current.failure_reason
        if status == "failed" and not failure:
            failure = f"Process exited with code {exit_code}."
        updated = current.model_copy(
            update={
                "status": status,
                "finished_at": finished,
                "duration_seconds": duration,
                "exit_code": exit_code,
                "failure_reason": failure,
            }
        )
        updated = self.save_run(project_id, updated)
        if metrics_paths:
            try:
                observations, summaries = self._load_metric_paths(
                    project_id, updated, metrics_paths, mapping=None
                )
            except (ExperimentTrackingError, FileNotFoundError, OSError, ValueError) as exc:
                updated = self.save_run(
                    project_id,
                    updated.model_copy(
                        update={
                            "notes": _append_note(
                                updated.notes, f"Metric capture requires attention: {exc}"
                            )
                        }
                    ),
                )
            else:
                updated = self.save_run(
                    project_id,
                    updated.model_copy(
                        update={"metric_series": observations, "metrics": summaries}
                    ),
                )
        if artifact_paths:
            try:
                self.refresh_artifacts(project_id, run_id, artifact_paths)
            except (ExperimentTrackingError, FileNotFoundError, OSError) as exc:
                self.save_run(
                    project_id,
                    updated.model_copy(
                        update={
                            "notes": _append_note(
                                updated.notes, f"Artifact capture requires attention: {exc}"
                            )
                        }
                    ),
                )

    def _reconcile(self, project_id: str, run: Run) -> Run:
        if run.status != "running" or not run.pid:
            return run
        process = self._processes.get((project_id, run.id))
        if process is not None:
            return run
        if _pid_exists(run.pid):
            return run
        interrupted = run.model_copy(
            update={
                "status": "interrupted",
                "finished_at": run.finished_at or utc_now(),
                "failure_reason": (
                    "Recorded process is no longer running and no exit result was reconciled; "
                    "manual verification is required."
                ),
            }
        )
        return self.save_run(project_id, interrupted)

    # ------------------------------------------------------------------
    # Artifact manifests and metric imports

    def refresh_artifacts(self, project_id: str, run_id: str, paths: Sequence[str]) -> Run:
        run = self.get_run(project_id, run_id, reconcile=False)
        existing = {item.path: item for item in run.artifact_manifest}
        records: list[ArtifactRecord] = []
        changed_paths: list[str] = []
        for relative in paths:
            path = self._resolve_project_path(project_id, relative, must_exist=True)
            if not path.is_file():
                raise ExperimentTrackingError("Artifact manifests support files, not directories.")
            digest = _stream_sha256(path)
            workspace_relative = self._relative(path)
            previous = existing.get(workspace_relative)
            changed = previous is not None and previous.sha256 != digest
            if changed:
                changed_paths.append(workspace_relative)
            records.append(
                ArtifactRecord(
                    id=f"artifact-{run_id}-{hashlib.sha256(workspace_relative.encode()).hexdigest()[:10]}",
                    run_id=run_id,
                    path=workspace_relative,
                    type=path.suffix.lower().removeprefix(".") or "file",
                    size_bytes=path.stat().st_size,
                    sha256=digest,
                    modified_at=datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc),
                    role=_artifact_role(path),
                    media_type=mimetypes.guess_type(path.name)[0],
                    changed=changed,
                )
            )
        updated = run.model_copy(
            update={
                "artifacts": [item.path for item in records],
                "artifact_manifest": records,
                "stale": bool(changed_paths),
                "stale_reasons": [f"Artifact changed: {path}" for path in changed_paths],
            }
        )
        return self.save_run(project_id, updated)

    def inspect_artifacts(self, project_id: str, run_id: str) -> dict[str, Any]:
        run = self.get_run(project_id, run_id)
        changes: list[dict[str, Any]] = []
        for item in run.artifact_manifest:
            if item.storage_backend != "local" and not item.local_materialized_path:
                changes.append(
                    {
                        "artifact_id": item.id,
                        "path": item.path,
                        "expected_sha256": item.sha256,
                        "current_sha256": item.sha256,
                        "changed": item.synchronization_state in {"changed", "missing", "error"},
                        "remote": True,
                    }
                )
                continue
            try:
                path = self._resolve_workspace_path(
                    item.local_materialized_path or item.path, must_exist=True
                )
                digest = _stream_sha256(path)
                changed = digest != item.sha256
                changes.append(
                    {
                        "artifact_id": item.id,
                        "path": item.path,
                        "expected_sha256": item.sha256,
                        "current_sha256": digest,
                        "changed": changed,
                    }
                )
            except FileNotFoundError:
                changes.append(
                    {
                        "artifact_id": item.id,
                        "path": item.path,
                        "expected_sha256": item.sha256,
                        "current_sha256": None,
                        "changed": True,
                    }
                )
        return {"run_id": run_id, "artifacts": changes, "stale": any(x["changed"] for x in changes)}

    def preview_run_file(
        self,
        *,
        project_id: str,
        experiment_id: str,
        path: str,
        mapping: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        self._require_experiment(project_id, experiment_id)
        source = self._resolve_project_path(project_id, path, must_exist=True)
        observations, summaries = self._parse_metric_file(source, mapping=mapping)
        return {
            "project_id": project_id,
            "experiment_id": experiment_id,
            "source_path": self._relative(source),
            "source_hash": _stream_sha256(source),
            "metrics": summaries,
            "metric_series": [item.model_dump(mode="json") for item in observations],
            "requires_mapping": not bool(summaries),
            "columns": _metric_file_columns(source),
        }

    def import_run_file(
        self,
        *,
        project_id: str,
        experiment_id: str,
        path: str,
        run_id: str,
        confirmed: bool,
        mapping: dict[str, str] | None = None,
        artifact_paths: Sequence[str] = (),
    ) -> Run:
        if not confirmed:
            raise ExperimentTrackingError("Run import requires explicit confirmation.")
        preview = self.preview_run_file(
            project_id=project_id,
            experiment_id=experiment_id,
            path=path,
            mapping=mapping,
        )
        if not preview["metrics"]:
            raise ExperimentTrackingError(
                "No unambiguous numeric metrics were found; provide an explicit mapping."
            )
        return self.create_imported_run(
            project_id=project_id,
            experiment_id=experiment_id,
            run_id=run_id,
            metrics=preview["metrics"],
            metric_series=[
                MetricObservation.model_validate(item) for item in preview["metric_series"]
            ],
            external_source=ExternalRunSource(
                provider="file",
                source_path=preview["source_path"],
                source_hash=preview["source_hash"],
            ),
            artifacts=artifact_paths,
        )

    def _parse_metric_file(
        self, path: Path, *, mapping: dict[str, str] | None
    ) -> tuple[list[MetricObservation], dict[str, float]]:
        suffix = path.suffix.casefold()
        if suffix in {".yaml", ".yml"}:
            raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        elif suffix == ".json":
            raw = json.loads(path.read_text(encoding="utf-8"))
        elif suffix == ".jsonl":
            raw = [
                json.loads(line)
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        elif suffix == ".csv":
            with path.open(newline="", encoding="utf-8") as handle:
                raw = list(csv.DictReader(handle))
        else:
            raise ExperimentTrackingError("Run import supports YAML, JSON, JSONL, or CSV.")
        return _observations_from_data(raw, mapping=mapping, source_path=self._relative(path))

    def _load_metric_paths(
        self,
        project_id: str,
        run: Run,
        paths: Sequence[str],
        mapping: dict[str, str] | None,
    ) -> tuple[list[MetricObservation], dict[str, float]]:
        observations: list[MetricObservation] = []
        summaries: dict[str, float] = {}
        for relative in paths:
            path = self._resolve_project_path(project_id, relative, must_exist=True)
            current, latest = self._parse_metric_file(path, mapping=mapping)
            observations.extend(current)
            summaries.update(latest)
        return observations, summaries

    # ------------------------------------------------------------------
    # Paths and helpers

    def _registry_path(self, project_id: str) -> Path:
        project = self.projects.get(project_id)
        return self.projects.path_for(project) / "experiments" / "run_registry.yaml"

    def _raw_runs(self, project_id: str) -> list[Run]:
        path = self._registry_path(project_id)
        return validate_yaml_records(read_yaml_mapping(path), key="runs", model_type=Run, path=path)

    def _run_directory(self, project_id: str, run_id: str) -> Path:
        project = self.projects.get(project_id)
        return self.projects.path_for(project) / "experiments" / "runs" / run_id

    def _resolve_project_path(
        self,
        project_id: str,
        relative_path: str,
        *,
        must_exist: bool = False,
        directory: bool = False,
    ) -> Path:
        project = self.projects.get(project_id)
        base = self.projects.path_for(project).resolve()
        candidate = Path(relative_path)
        if not relative_path.strip() or candidate.is_absolute() or ".." in candidate.parts:
            raise ExperimentTrackingError("Path must be project-relative and contained.")
        path = (base / candidate).resolve(strict=False)
        try:
            path.relative_to(base)
        except ValueError as exc:
            raise ExperimentTrackingError("Path escapes the approved project directory.") from exc
        if must_exist and (not path.exists() or (directory and not path.is_dir())):
            raise ExperimentTrackingError(f"Project path not found: {relative_path}")
        return path

    def _resolve_workspace_path(self, relative_path: str, *, must_exist: bool = False) -> Path:
        candidate = Path(relative_path)
        if not relative_path.strip() or candidate.is_absolute() or ".." in candidate.parts:
            raise ExperimentTrackingError("Path must be workspace-relative and contained.")
        path = (self.workspace / candidate).resolve(strict=False)
        try:
            path.relative_to(self.workspace)
        except ValueError as exc:
            raise ExperimentTrackingError("Path escapes the workspace boundary.") from exc
        if must_exist and not path.is_file():
            raise FileNotFoundError(f"Workspace file not found: {relative_path}")
        return path

    def _relative(self, path: Path) -> str:
        return str(path.resolve().relative_to(self.workspace))

    def _require_experiment(self, project_id: str, experiment_id: str) -> None:
        project = self.projects.get(project_id)
        if experiment_id not in project.experiments:
            raise ExperimentTrackingError(f"Experiment not found in project: {experiment_id}")

    def _new_run_id(self, project_id: str) -> str:
        existing = {run.id for run in self._raw_runs(project_id)}
        index = 1
        while f"run-{index:04d}" in existing:
            index += 1
        return f"run-{index:04d}"

    def _capture_configuration(
        self,
        *,
        project_id: str,
        run_id: str,
        argv: list[str],
        config_files: Sequence[str],
        environment_whitelist: Sequence[str],
        seed: int | None,
        dataset_ids: Sequence[str],
        dataset_fingerprints: dict[str, str],
        model_id: str | None,
        checkpoint_id: str | None,
        baseline_id: str | None,
        ablation_id: str | None,
        config_family: str | None,
    ) -> ConfigurationProvenance:
        copied: list[str] = []
        structured: dict[str, Any] = {}
        destination = self._run_directory(project_id, run_id) / "config"
        for relative in config_files:
            source = self._resolve_project_path(project_id, relative, must_exist=True)
            if not source.is_file() or source.stat().st_size > MAX_CONFIG_BYTES:
                raise ExperimentTrackingError(
                    "Config snapshots must be files no larger than 2 MiB."
                )
            target = destination / source.name
            if target.exists():
                target = destination / f"{source.stem}-{_stream_sha256(source)[:8]}{source.suffix}"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            copied.append(self._relative(target))
            if source.suffix.casefold() in {".yaml", ".yml", ".json"}:
                try:
                    value = (
                        yaml.safe_load(source.read_text(encoding="utf-8"))
                        if source.suffix.casefold() in {".yaml", ".yml"}
                        else json.loads(source.read_text(encoding="utf-8"))
                    )
                    structured[source.name] = _redact_mapping(value)
                except (OSError, ValueError, yaml.YAMLError):
                    structured[source.name] = "Snapshot copied; structured parsing failed."
        whitelisted = {
            key: "<redacted>" if SECRET_KEY_PATTERN.search(key) else os.environ[key]
            for key in environment_whitelist
            if ENVIRONMENT_KEY_PATTERN.fullmatch(key) and key in os.environ
        }
        return ConfigurationProvenance(
            cli_arguments=argv[1:],
            config_files=copied,
            config_snapshot=structured,
            environment_whitelist=whitelisted,
            seed=seed,
            dataset_ids=list(dataset_ids),
            dataset_fingerprints=dataset_fingerprints,
            model_id=model_id,
            checkpoint_id=checkpoint_id,
            baseline_id=baseline_id,
            ablation_id=ablation_id,
            config_family=config_family,
        )

    # ------------------------------------------------------------------
    # Optional import adapters

    def capabilities(self) -> dict[str, dict[str, Any]]:
        """Report optional integrations without making them core dependencies."""

        return {
            "tensorboard": {
                "available": importlib.util.find_spec("tensorboard") is not None,
                "reason": "Install the experiments extra to read TensorBoard event files.",
            },
            "wandb": {
                "available": importlib.util.find_spec("wandb") is not None,
                "credential_environment": "WANDB_API_KEY",
            },
            "mlflow": {
                "available": importlib.util.find_spec("mlflow") is not None,
                "tracking_uri_environment": "MLFLOW_TRACKING_URI",
            },
            "slurm": {
                "available": shutil.which("sbatch") is not None,
                "sbatch": shutil.which("sbatch"),
                "squeue": shutil.which("squeue"),
            },
        }

    def preview_tensorboard(
        self, *, project_id: str, experiment_id: str, path: str
    ) -> dict[str, Any]:
        self._require_experiment(project_id, experiment_id)
        source = self._resolve_project_path(project_id, path, must_exist=True)
        scalars = _load_tensorboard_scalars(source)
        return {
            "source_path": self._relative(source),
            "source_hash": _stream_sha256(source),
            "tags": {tag: len(values) for tag, values in sorted(scalars.items())},
            "preview": {
                tag: [item.model_dump(mode="json") for item in values[:20]]
                for tag, values in sorted(scalars.items())
            },
        }

    def import_tensorboard(
        self,
        *,
        project_id: str,
        experiment_id: str,
        path: str,
        run_id: str,
        selected_tags: Sequence[str],
        confirmed: bool,
    ) -> Run:
        if not confirmed:
            raise ExperimentTrackingError("TensorBoard import requires explicit confirmation.")
        preview = self.preview_tensorboard(
            project_id=project_id, experiment_id=experiment_id, path=path
        )
        source = self._resolve_project_path(project_id, path, must_exist=True)
        scalars = _load_tensorboard_scalars(source)
        missing = sorted(set(selected_tags) - scalars.keys())
        if missing:
            raise ExperimentTrackingError(f"TensorBoard tags were not found: {', '.join(missing)}")
        observations = [item for tag in selected_tags for item in scalars[tag]]
        summaries = {tag: scalars[tag][-1].value for tag in selected_tags if scalars[tag]}
        if not summaries:
            raise ExperimentTrackingError("Select at least one non-empty scalar tag.")
        return self.create_imported_run(
            project_id=project_id,
            experiment_id=experiment_id,
            run_id=run_id,
            metrics=summaries,
            metric_series=observations,
            external_source=ExternalRunSource(
                provider="tensorboard",
                source_path=preview["source_path"],
                source_hash=preview["source_hash"],
            ),
        )

    def preview_wandb(
        self,
        *,
        reference: str,
        client: Any | None = None,
        history_metrics: Sequence[str] = (),
    ) -> list[dict[str, Any]]:
        api = client or _wandb_client()
        previews: list[dict[str, Any]] = []
        for remote in api.runs(reference):
            summary = _plain_mapping(getattr(remote, "summary", {}))
            config = _redact_mapping(_plain_mapping(getattr(remote, "config", {})))
            history = _wandb_history(remote, history_metrics)
            previews.append(
                {
                    "id": str(getattr(remote, "id", getattr(remote, "name", "unknown"))),
                    "name": str(getattr(remote, "name", "")) or None,
                    "url": str(getattr(remote, "url", "")) or None,
                    "state": str(getattr(remote, "state", "unknown")),
                    "summary": _safe_metric_mapping(summary),
                    "config": config,
                    "history": [item.model_dump(mode="json") for item in history],
                }
            )
        return previews

    def import_wandb(
        self,
        *,
        project_id: str,
        experiment_id: str,
        reference: str,
        external_run_id: str,
        run_id: str,
        confirmed: bool,
        history_metrics: Sequence[str] = (),
        client: Any | None = None,
    ) -> Run:
        if not confirmed:
            raise ExperimentTrackingError("W&B import requires explicit confirmation.")
        matches = [
            item
            for item in self.preview_wandb(
                reference=reference, client=client, history_metrics=history_metrics
            )
            if item["id"] == external_run_id
        ]
        if not matches:
            raise ExperimentTrackingError(f"W&B run was not found: {external_run_id}")
        item = matches[0]
        configuration = ConfigurationProvenance(config_snapshot={"wandb": item["config"]})
        return self.create_imported_run(
            project_id=project_id,
            experiment_id=experiment_id,
            run_id=run_id,
            name=item["name"],
            metrics=item["summary"],
            metric_series=[MetricObservation.model_validate(row) for row in item["history"]],
            configuration=configuration,
            external_source=ExternalRunSource(
                provider="wandb", external_id=item["id"], url=item["url"]
            ),
        )

    def preview_mlflow(
        self,
        *,
        experiment_ids: Sequence[str],
        tracking_uri: str | None = None,
        client: Any | None = None,
    ) -> list[dict[str, Any]]:
        api = client or _mlflow_client(tracking_uri)
        previews: list[dict[str, Any]] = []
        for remote in api.search_runs(experiment_ids=list(experiment_ids)):
            info = getattr(remote, "info", remote)
            data = getattr(remote, "data", remote)
            remote_id = str(getattr(info, "run_id", "unknown"))
            try:
                artifacts = [
                    {
                        "path": str(getattr(item, "path", "")),
                        "size_bytes": getattr(item, "file_size", None),
                        "directory": bool(getattr(item, "is_dir", False)),
                    }
                    for item in api.list_artifacts(remote_id)
                ]
            except (AttributeError, OSError, RuntimeError):
                artifacts = []
            previews.append(
                {
                    "id": remote_id,
                    "experiment_id": str(getattr(info, "experiment_id", "")),
                    "status": str(getattr(info, "status", "unknown")),
                    "artifact_uri": str(getattr(info, "artifact_uri", "")) or None,
                    "metrics": _safe_metric_mapping(_plain_mapping(getattr(data, "metrics", {}))),
                    "params": _redact_mapping(_plain_mapping(getattr(data, "params", {}))),
                    "tags": _redact_mapping(_plain_mapping(getattr(data, "tags", {}))),
                    "artifacts": artifacts,
                }
            )
        return previews

    def import_mlflow(
        self,
        *,
        project_id: str,
        experiment_id: str,
        external_experiment_ids: Sequence[str],
        external_run_id: str,
        run_id: str,
        confirmed: bool,
        tracking_uri: str | None = None,
        client: Any | None = None,
    ) -> Run:
        if not confirmed:
            raise ExperimentTrackingError("MLflow import requires explicit confirmation.")
        matches = [
            item
            for item in self.preview_mlflow(
                experiment_ids=external_experiment_ids,
                tracking_uri=tracking_uri,
                client=client,
            )
            if item["id"] == external_run_id
        ]
        if not matches:
            raise ExperimentTrackingError(f"MLflow run was not found: {external_run_id}")
        item = matches[0]
        return self.create_imported_run(
            project_id=project_id,
            experiment_id=experiment_id,
            run_id=run_id,
            metrics=item["metrics"],
            configuration=ConfigurationProvenance(
                config_snapshot={
                    "mlflow_params": item["params"],
                    "mlflow_tags": item["tags"],
                    "mlflow_artifacts": item["artifacts"],
                }
            ),
            external_source=ExternalRunSource(
                provider="mlflow",
                external_id=item["id"],
                url=item["artifact_uri"],
            ),
        )

    # ------------------------------------------------------------------
    # Slurm awareness

    def create_slurm_script(
        self,
        *,
        project_id: str,
        run_id: str,
        argv: Sequence[str],
        working_directory: str,
        options: dict[str, str] | None = None,
    ) -> dict[str, str]:
        clean_argv = _validate_argv(argv)
        working = self._resolve_project_path(
            project_id, working_directory, must_exist=True, directory=True
        )
        safe_options = _validate_slurm_options(options or {})
        run_dir = self._run_directory(project_id, run_id)
        script_path = run_dir / "submit.sbatch"
        stdout_path = run_dir / "logs" / "slurm-%j.out"
        stderr_path = run_dir / "logs" / "slurm-%j.err"
        lines = ["#!/bin/sh", "set -eu"]
        for name, value in sorted(safe_options.items()):
            lines.append(f"#SBATCH --{name}={value}")
        lines.extend(
            [
                f"#SBATCH --output={stdout_path}",
                f"#SBATCH --error={stderr_path}",
                f"cd {shlex.quote(str(working))}",
                shlex.join(clean_argv),
            ]
        )
        atomic_write_text(script_path, "\n".join(lines) + "\n")
        return {
            "script_path": self._relative(script_path),
            "command": shlex.join(["sbatch", str(script_path)]),
        }

    def submit_slurm(
        self,
        *,
        project_id: str,
        run_id: str,
        script_path: str,
        confirmed: bool,
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    ) -> Run:
        if not confirmed:
            raise ExperimentTrackingError("Slurm submission requires explicit confirmation.")
        sbatch = shutil.which("sbatch")
        if not sbatch:
            raise ExecutionUnavailableError("Slurm sbatch is not installed or not on PATH.")
        path = self._resolve_workspace_path(script_path, must_exist=True)
        expected = self._run_directory(project_id, run_id).resolve()
        try:
            path.resolve().relative_to(expected)
        except ValueError as exc:
            raise ExperimentTrackingError("Slurm script must belong to the selected run.") from exc
        completed = runner(
            [sbatch, "--parsable", str(path)],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        if completed.returncode != 0:
            raise ExperimentTrackingError(
                f"Slurm submission failed: {_bounded_text(completed.stderr, 1000)}"
            )
        job_id = completed.stdout.strip().split(";", maxsplit=1)[0]
        if not re.fullmatch(r"[0-9]+(?:_[0-9]+)?", job_id):
            raise ExperimentTrackingError("Slurm returned an unexpected job identifier.")
        run = self.get_run(project_id, run_id, reconcile=False)
        return self.save_run(
            project_id,
            run.model_copy(
                update={
                    "status": "queued",
                    "scheduler": SchedulerProvenance(
                        backend="slurm", scheduler="slurm", job_id=job_id
                    ),
                }
            ),
        )

    def slurm_status(
        self,
        job_id: str,
        *,
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    ) -> dict[str, str | None]:
        if not re.fullmatch(r"[0-9]+(?:_[0-9]+)?", job_id):
            raise ExperimentTrackingError("Invalid Slurm job identifier.")
        squeue = shutil.which("squeue")
        if not squeue:
            raise ExecutionUnavailableError("Slurm squeue is not installed or not on PATH.")
        completed = runner(
            [squeue, "--noheader", "--jobs", job_id, "--format", "%T|%P|%N"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        if completed.returncode != 0:
            raise ExperimentTrackingError(
                f"Slurm status failed: {_bounded_text(completed.stderr, 1000)}"
            )
        parts = completed.stdout.strip().split("|", maxsplit=2)
        return {
            "job_id": job_id,
            "state": parts[0] if parts and parts[0] else None,
            "queue": parts[1] if len(parts) > 1 else None,
            "node": parts[2] if len(parts) > 2 else None,
        }

    # ------------------------------------------------------------------
    # Groups, statistics, coverage, and durable analyses

    def create_group(
        self,
        *,
        project_id: str,
        group_id: str,
        name: str,
        run_ids: Sequence[str],
        purpose: str = "trials",
        matching_dimensions: Sequence[str] = (),
    ) -> RunGroup:
        _validate_run_id(group_id)
        runs = self._selected_runs(project_id, run_ids)
        if len(runs) != len(set(run_ids)):
            raise ExperimentTrackingError("Run groups may not contain duplicate run IDs.")
        allowed = {"dataset", "experiment", "method", "config_family"}
        unknown = set(matching_dimensions) - allowed
        if unknown:
            raise ExperimentTrackingError(
                f"Unsupported matching dimensions: {', '.join(sorted(unknown))}"
            )
        for dimension in matching_dimensions:
            values = {_run_dimension(run, dimension) for run in runs}
            if len(values) != 1:
                raise ExperimentTrackingError(
                    f"Runs are incompatible for matching dimension '{dimension}': {values}"
                )
        group = RunGroup(
            id=group_id,
            project_id=project_id,
            name=name,
            run_ids=list(run_ids),
            purpose=purpose,
            matching_dimensions=list(matching_dimensions),
        )
        path = self._groups_directory(project_id) / f"{group.id}.yaml"
        if path.exists():
            raise ExperimentTrackingError(f"Run group already exists: {group.id}")
        write_yaml(path, group.model_dump(mode="json"))
        for run in runs:
            self.save_run(project_id, run.model_copy(update={"group_id": group.id}))
        return group

    def list_groups(self, project_id: str) -> list[RunGroup]:
        return [
            validate_yaml_model(RunGroup, read_yaml_mapping(path), path=path)
            for path in sorted(self._groups_directory(project_id).glob("*.yaml"))
        ]

    def aggregate(self, project_id: str, *, run_ids: Sequence[str], metric: str) -> AggregateMetric:
        runs = self._selected_runs(project_id, run_ids)
        values: list[float] = []
        for run in runs:
            value = _metric_value(run, metric)
            if value is None:
                raise ExperimentTrackingError(f"Run {run.id} has no numeric metric '{metric}'.")
            values.append(value)
        if not values:
            raise ExperimentTrackingError("Aggregation requires at least one run.")
        mean = statistics.fmean(values)
        std = statistics.stdev(values) if len(values) > 1 else None
        confidence = None
        if len(values) >= 3 and std is not None:
            margin = 1.96 * std / math.sqrt(len(values))
            confidence = (mean - margin, mean + margin)
        return AggregateMetric(
            metric=metric,
            run_ids=[run.id for run in runs],
            values=values,
            count=len(values),
            mean=mean,
            standard_deviation=std,
            median=statistics.median(values),
            minimum=min(values),
            maximum=max(values),
            confidence_interval_95=confidence,
        )

    def compare(
        self,
        project_id: str,
        *,
        left_run_ids: Sequence[str],
        right_run_ids: Sequence[str],
        metric: str,
        paired: bool = False,
        assumptions: Sequence[str] = (),
    ) -> StatisticalComparison:
        left = self.aggregate(project_id, run_ids=left_run_ids, metric=metric)
        right = self.aggregate(project_id, run_ids=right_run_ids, metric=metric)
        if paired and len(left.values) != len(right.values):
            raise ExperimentTrackingError("Paired comparison requires equal group sizes.")
        difference = right.mean - left.mean
        relative = difference / abs(left.mean) if left.mean != 0 else None
        effect = _cohens_d(left.values, right.values, paired=paired)
        p_value: float | None = None
        test = "descriptive-only"
        sufficient = len(left.values) >= 3 and len(right.values) >= 3
        warning = None
        declared = list(assumptions)
        if paired:
            declared.append("Pairs are supplied in corresponding run order.")
            if len(left.values) <= 16 and len(left.values) >= 2:
                test = "exact paired sign-flip permutation"
                p_value = _paired_permutation_p(left.values, right.values)
        elif (
            len(left.values) + len(right.values) <= 12
            and min(len(left.values), len(right.values)) >= 2
        ):
            test = "exact unpaired permutation"
            p_value = _unpaired_permutation_p(left.values, right.values)
            declared.append("Runs are independent and exchangeable under the null.")
        if not sufficient:
            warning = "Insufficient sample size for a stable inferential conclusion."
        return StatisticalComparison(
            left_run_ids=list(left_run_ids),
            right_run_ids=list(right_run_ids),
            metric=metric,
            paired=paired,
            test=test,
            assumptions=declared,
            left_count=len(left.values),
            right_count=len(right.values),
            difference=difference,
            relative_difference=relative,
            effect_size=effect,
            p_value=p_value,
            sufficient_sample=sufficient,
            warning=warning,
        )

    def coverage(self, project_id: str, *, expected_seeds: Sequence[int] = ()) -> dict[str, Any]:
        project = self.projects.get(project_id)
        base = self.projects.path_for(project)
        baselines = _registry_ids(base / "experiments" / "baseline_registry.yaml", "baselines")
        ablations = _registry_ids(base / "experiments" / "ablation_matrix.yaml", "ablations")
        runs = self.list_runs(project_id)
        completed = [run for run in runs if run.status in {"completed", "imported"}]
        completed_baselines = {
            run.configuration.baseline_id
            for run in completed
            if run.configuration and run.configuration.baseline_id
        }
        completed_ablations = {
            run.configuration.ablation_id
            for run in completed
            if run.configuration and run.configuration.ablation_id
        }
        seed_matrix: dict[str, dict[str, Any]] = {}
        for run in completed:
            family = (
                run.configuration.config_family
                if run.configuration and run.configuration.config_family
                else run.group_id or run.experiment_id
            )
            item = seed_matrix.setdefault(family, {"completed": [], "missing": []})
            seed = run.configuration.seed if run.configuration else run.seed
            if seed is not None and seed not in item["completed"]:
                item["completed"].append(seed)
        for item in seed_matrix.values():
            item["completed"].sort()
            item["missing"] = sorted(set(expected_seeds) - set(item["completed"]))
        return {
            "project_id": project_id,
            "planned_baselines": sorted(baselines),
            "completed_baselines": sorted(completed_baselines),
            "missing_baselines": sorted(baselines - completed_baselines),
            "planned_ablations": sorted(ablations),
            "completed_ablations": sorted(completed_ablations),
            "missing_ablations": sorted(ablations - completed_ablations),
            "failed_runs": [run.id for run in runs if run.status == "failed"],
            "interrupted_runs": [run.id for run in runs if run.status == "interrupted"],
            "seed_coverage": seed_matrix,
        }

    def create_analysis(
        self,
        *,
        project_id: str,
        analysis_id: str,
        title: str,
        run_ids: Sequence[str],
        metric: str,
        filters: dict[str, Any] | None = None,
        grouping: Sequence[str] = (),
        aggregation: str = "descriptive",
        statistical_method: str | None = None,
        ordering: Sequence[str] = (),
        comparison_groups: tuple[Sequence[str], Sequence[str]] | None = None,
        paired: bool = False,
    ) -> AnalysisSpec:
        _validate_run_id(analysis_id)
        runs = self._selected_runs(project_id, run_ids)
        grouped = _group_runs(runs, grouping)
        aggregates = {
            key: self.aggregate(project_id, run_ids=[run.id for run in selected], metric=metric)
            for key, selected in grouped.items()
        }
        comparison = None
        if comparison_groups:
            comparison = self.compare(
                project_id,
                left_run_ids=comparison_groups[0],
                right_run_ids=comparison_groups[1],
                metric=metric,
                paired=paired,
                assumptions=[statistical_method] if statistical_method else [],
            )
        analysis = AnalysisSpec(
            id=analysis_id,
            project_id=project_id,
            title=title,
            run_ids=list(run_ids),
            metric=metric,
            filters=filters or {},
            grouping=list(grouping),
            aggregation=aggregation,
            statistical_method=statistical_method,
            ordering=list(ordering),
            aggregates=aggregates,
            comparison=comparison,
            source_fingerprint=_analysis_fingerprint(runs, metric),
        )
        write_yaml(
            self._analyses_directory(project_id) / f"{analysis.id}.yaml",
            analysis.model_dump(mode="json"),
        )
        return analysis

    def list_analyses(self, project_id: str, *, refresh_stale: bool = True) -> list[AnalysisSpec]:
        analyses: list[AnalysisSpec] = []
        for path in sorted(self._analyses_directory(project_id).glob("*.yaml")):
            item = validate_yaml_model(AnalysisSpec, read_yaml_mapping(path), path=path)
            if refresh_stale:
                runs = self._selected_runs(project_id, item.run_ids)
                current = _analysis_fingerprint(runs, item.metric)
                if current != item.source_fingerprint:
                    item = item.model_copy(
                        update={
                            "stale": True,
                            "stale_reasons": ["A source run or selected metric changed."],
                        }
                    )
                    write_yaml(path, item.model_dump(mode="json"))
            analyses.append(item)
        return analyses

    def get_analysis(self, project_id: str, analysis_id: str) -> AnalysisSpec:
        path = self._analyses_directory(project_id) / f"{analysis_id}.yaml"
        if not path.is_file():
            raise ExperimentTrackingError(f"Analysis not found: {analysis_id}")
        self.list_analyses(project_id)
        return validate_yaml_model(AnalysisSpec, read_yaml_mapping(path), path=path)

    def regenerate_analysis(self, project_id: str, analysis_id: str) -> AnalysisSpec:
        old = self.get_analysis(project_id, analysis_id)
        comparison_groups = None
        paired = False
        if old.comparison:
            comparison_groups = (old.comparison.left_run_ids, old.comparison.right_run_ids)
            paired = old.comparison.paired
        return self.create_analysis(
            project_id=project_id,
            analysis_id=old.id,
            title=old.title,
            run_ids=old.run_ids,
            metric=old.metric,
            filters=old.filters,
            grouping=old.grouping,
            aggregation=old.aggregation,
            statistical_method=old.statistical_method,
            ordering=old.ordering,
            comparison_groups=comparison_groups,
            paired=paired,
        )

    # ------------------------------------------------------------------
    # Reproducible table and figure output

    def generate_table(
        self, *, project_id: str, analysis_id: str, table_id: str, title: str
    ) -> TableRecord:
        analysis = self.get_analysis(project_id, analysis_id)
        if analysis.stale:
            raise ExperimentTrackingError("Regenerate the stale analysis before its table.")
        project = self.projects.get(project_id)
        output_dir = self.projects.path_for(project) / "tables"
        output_dir.mkdir(parents=True, exist_ok=True)
        rows: list[dict[str, Any]] = []
        provenance: dict[str, TableCellProvenance] = {}
        for index, (group, aggregate) in enumerate(analysis.aggregates.items()):
            row = {
                "group": group,
                "metric": aggregate.metric,
                "count": aggregate.count,
                "mean": aggregate.mean,
                "standard_deviation": aggregate.standard_deviation,
            }
            rows.append(row)
            for column in ("count", "mean", "standard_deviation"):
                provenance[f"{index}:{column}"] = TableCellProvenance(
                    value=row[column],
                    display="" if row[column] is None else _display_number(row[column]),
                    metric=aggregate.metric if column != "count" else None,
                    contributing_run_ids=aggregate.run_ids,
                    analysis_id=analysis.id,
                    source_fingerprint=analysis.source_fingerprint,
                )
        markdown = output_dir / f"{table_id}.md"
        csv_path = output_dir / f"{table_id}.csv"
        latex = output_dir / f"{table_id}.tex"
        columns = ["group", "metric", "count", "mean", "standard_deviation"]
        table = TableRecord(
            id=table_id,
            project_id=project_id,
            title=title,
            path=self._relative(markdown),
            source_run_ids=analysis.run_ids,
            columns=columns,
            rows=rows,
            cell_provenance=provenance,
            analysis_id=analysis.id,
            source_fingerprint=analysis.source_fingerprint,
            export_paths={
                "markdown": self._relative(markdown),
                "csv": self._relative(csv_path),
                "latex": self._relative(latex),
            },
        )
        atomic_write_text(markdown, _table_markdown(table) + "\n")
        atomic_write_text(csv_path, _table_csv(table))
        atomic_write_text(latex, _table_latex(table) + "\n")
        write_yaml(output_dir / f"{table_id}.yaml", table.model_dump(mode="json"))
        return table

    def generate_figure(
        self,
        *,
        project_id: str,
        analysis_id: str,
        figure_id: str,
        title: str,
        plot_type: str,
    ) -> FigureRecord:
        if plot_type not in {"line", "bar", "scatter", "errorbar"}:
            raise ExperimentTrackingError("Plot type must be line, bar, scatter, or errorbar.")
        analysis = self.get_analysis(project_id, analysis_id)
        if analysis.stale:
            raise ExperimentTrackingError("Regenerate the stale analysis before its figure.")
        try:
            matplotlib = importlib.import_module("matplotlib")
            matplotlib.use("Agg", force=True)
            pyplot = importlib.import_module("matplotlib.pyplot")
        except ModuleNotFoundError as exc:
            raise ExecutionUnavailableError(
                "Figure generation requires the optional matplotlib dependency."
            ) from exc
        project = self.projects.get(project_id)
        output_dir = self.projects.path_for(project) / "figures"
        output_dir.mkdir(parents=True, exist_ok=True)
        output = output_dir / f"{figure_id}.png"
        labels = list(analysis.aggregates)
        means = [analysis.aggregates[label].mean for label in labels]
        deviations = [analysis.aggregates[label].standard_deviation or 0.0 for label in labels]
        x = list(range(len(labels)))
        figure, axes = pyplot.subplots(figsize=(7.2, 4.2), constrained_layout=True)
        if plot_type == "bar":
            axes.bar(labels, means)
        elif plot_type == "line":
            axes.plot(x, means, marker="o")
            axes.set_xticks(x, labels)
        elif plot_type == "scatter":
            axes.scatter(x, means)
            axes.set_xticks(x, labels)
        else:
            axes.errorbar(x, means, yerr=deviations, fmt="o", capsize=4)
            axes.set_xticks(x, labels)
        axes.set_title(title)
        axes.set_ylabel(analysis.metric)
        axes.grid(axis="y", alpha=0.25)
        figure.savefig(output, dpi=160)
        pyplot.close(figure)
        digest = _stream_sha256(output)
        artifact = ArtifactRecord(
            id=f"artifact-{figure_id}",
            run_id=analysis.run_ids[0],
            path=self._relative(output),
            type="png",
            size_bytes=output.stat().st_size,
            sha256=digest,
            modified_at=datetime.fromtimestamp(output.stat().st_mtime, tz=timezone.utc),
            role="figure",
            media_type="image/png",
        )
        plotting_spec = {
            "plot_type": plot_type,
            "metric": analysis.metric,
            "groups": labels,
            "means": means,
            "standard_deviations": deviations,
        }
        record = FigureRecord(
            id=figure_id,
            project_id=project_id,
            title=title,
            path=self._relative(output),
            input_run_ids=analysis.run_ids,
            input_paths=[
                self._relative(self._analyses_directory(project_id) / f"{analysis.id}.yaml")
            ],
            analysis_id=analysis.id,
            plot_type=plot_type,
            plotting_spec=plotting_spec,
            data_fingerprint=analysis.source_fingerprint,
            generation_command="ExperimentTracker.generate_figure",
            output_artifact=artifact,
        )
        write_yaml(output_dir / f"{figure_id}.yaml", record.model_dump(mode="json"))
        return record

    def inspect_stale(self, project_id: str) -> dict[str, Any]:
        for run in self.list_runs(project_id):
            if not run.artifact_manifest:
                continue
            artifact_state = self.inspect_artifacts(project_id, run.id)
            changed = [item["path"] for item in artifact_state["artifacts"] if item["changed"]]
            if changed and not run.stale:
                self.save_run(
                    project_id,
                    run.model_copy(
                        update={
                            "stale": True,
                            "stale_reasons": [
                                f"Artifact changed or disappeared: {path}" for path in changed
                            ],
                        }
                    ),
                )
        analyses = self.list_analyses(project_id, refresh_stale=True)
        analysis_map = {item.id: item for item in analyses}
        project = self.projects.get(project_id)
        base = self.projects.path_for(project)
        tables: list[TableRecord] = []
        for path in sorted((base / "tables").glob("*.yaml")):
            table = validate_yaml_model(TableRecord, read_yaml_mapping(path), path=path)
            source = analysis_map.get(table.analysis_id or "")
            reasons: list[str] = []
            if source and (source.stale or table.source_fingerprint != source.source_fingerprint):
                reasons.append("Evidence changed — verification required.")
            stale = bool(reasons)
            if table.stale != stale or table.stale_reasons != reasons:
                table = table.model_copy(update={"stale": stale, "stale_reasons": reasons})
                write_yaml(path, table.model_dump(mode="json"))
            tables.append(table)
        figures: list[FigureRecord] = []
        for path in sorted((base / "figures").glob("*.yaml")):
            figure = validate_yaml_model(FigureRecord, read_yaml_mapping(path), path=path)
            source = analysis_map.get(figure.analysis_id or "")
            reasons = []
            if source and (source.stale or figure.data_fingerprint != source.source_fingerprint):
                reasons.append("Evidence changed — verification required.")
            if figure.output_artifact:
                try:
                    artifact_path = self._resolve_workspace_path(
                        figure.output_artifact.path, must_exist=True
                    )
                    if _stream_sha256(artifact_path) != figure.output_artifact.sha256:
                        reasons.append("Generated figure artifact changed on disk.")
                except FileNotFoundError:
                    reasons.append("Generated figure artifact is missing.")
            stale = bool(reasons)
            if figure.stale != stale or figure.stale_reasons != reasons:
                figure = figure.model_copy(update={"stale": stale, "stale_reasons": reasons})
                write_yaml(path, figure.model_dump(mode="json"))
            figures.append(figure)
        stale_tokens = (
            {item.id for item in analyses if item.stale}
            | {item.id for item in tables if item.stale}
            | {item.id for item in figures if item.stale}
        )
        raw_claim_hits = _find_references(base / "claims", stale_tokens)
        raw_claim_hits.extend(
            item
            for item in _find_references(self.workspace / "memory" / "claims", stale_tokens)
            if Path(item["path"]).stem in project.claims
        )
        claim_hits = [
            {
                **item,
                "claim_id": Path(item["path"]).stem,
                "path": self._relative(Path(item["path"])),
            }
            for item in raw_claim_hits
        ]
        draft_hits = [
            {**item, "path": self._relative(Path(item["path"]))}
            for item in _find_references(base / "draft", stale_tokens)
        ]
        return {
            "project_id": project_id,
            "analyses": [item.model_dump(mode="json") for item in analyses],
            "tables": [item.model_dump(mode="json") for item in tables],
            "figures": [item.model_dump(mode="json") for item in figures],
            "affected_claims": claim_hits,
            "affected_drafts": draft_hits,
            "warning": "Evidence changed — verification required." if stale_tokens else None,
        }

    def compare_runs(self, project_id: str, run_ids: Sequence[str]) -> dict[str, Any]:
        runs = self._selected_runs(project_id, run_ids)
        return {
            "run_ids": list(run_ids),
            "differences": {
                "commit": _distinct(run.git.head_sha if run.git else None for run in runs),
                "seed": _distinct(
                    run.configuration.seed if run.configuration else run.seed for run in runs
                ),
                "config": _distinct(
                    run.configuration.config_snapshot if run.configuration else {} for run in runs
                ),
                "environment": _distinct(
                    run.runtime_environment.python_version if run.runtime_environment else None
                    for run in runs
                ),
                "metrics": {run.id: run.metrics for run in runs},
                "artifacts": {run.id: run.artifacts for run in runs},
            },
        }

    def _selected_runs(self, project_id: str, run_ids: Sequence[str]) -> list[Run]:
        if not run_ids:
            raise ExperimentTrackingError("Select at least one run.")
        by_id = {run.id: run for run in self.list_runs(project_id)}
        missing = [run_id for run_id in run_ids if run_id not in by_id]
        if missing:
            raise ExperimentTrackingError(f"Runs were not found: {', '.join(missing)}")
        return [by_id[run_id] for run_id in run_ids]

    def _groups_directory(self, project_id: str) -> Path:
        project = self.projects.get(project_id)
        path = self.projects.path_for(project) / "experiments" / "groups"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _analyses_directory(self, project_id: str) -> Path:
        project = self.projects.get(project_id)
        path = self.projects.path_for(project) / "experiments" / "analyses"
        path.mkdir(parents=True, exist_ok=True)
        return path


def capture_git_provenance(working_directory: Path) -> GitProvenance | None:
    """Capture Git metadata read-only; return ``None`` outside a repository."""

    root = _git_output(working_directory, ["rev-parse", "--show-toplevel"])
    if not root:
        return None
    repository = Path(root.strip()).resolve()
    head = _git_output(repository, ["rev-parse", "HEAD"])
    branch = _git_output(repository, ["branch", "--show-current"])
    status = _git_output(repository, ["status", "--porcelain=v1"], limit=512 * 1024) or ""
    changed = [line[3:] for line in status.splitlines()[:MAX_CHANGED_FILES] if len(line) > 3]
    diff = _git_output(repository, ["diff", "--binary"], limit=10 * 1024 * 1024) or ""
    remote = _sanitize_remote(_git_output(repository, ["remote", "get-url", "origin"]))
    submodules_raw = _git_output(repository, ["submodule", "status", "--recursive"]) or ""
    submodules: dict[str, str] = {}
    for line in submodules_raw.splitlines():
        parts = line.lstrip(" +-U").split()
        if len(parts) >= 2:
            submodules[parts[1]] = parts[0]
    return GitProvenance(
        repository_root=str(repository),
        remote_url=remote,
        branch=branch.strip() if branch else None,
        head_sha=head.strip() if head else None,
        dirty=bool(status.strip()),
        changed_files=changed,
        diff_hash=hashlib.sha256(diff.encode()).hexdigest() if diff else None,
        submodules=submodules,
    )


def capture_runtime_environment() -> RuntimeEnvironmentProvenance:
    """Capture a bounded, best-effort CPU/GPU and Python environment snapshot."""

    packages: dict[str, str] = {}
    try:
        for distribution in importlib.metadata.distributions():
            name = distribution.metadata.get("Name")
            if name:
                packages[name] = distribution.version
    except (OSError, ValueError):
        packages = {}
    pytorch_version = None
    cuda_runtime = None
    cudnn_version = None
    try:
        torch = importlib.import_module("torch")
        pytorch_version = str(torch.__version__)
        cuda_runtime = str(torch.version.cuda) if torch.version.cuda else None
        cudnn = torch.backends.cudnn.version()
        cudnn_version = str(cudnn) if cudnn else None
    except (ImportError, AttributeError, RuntimeError):
        pass
    gpu_models: list[str] = []
    gpu_memory: list[int] = []
    cuda_driver = None
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            query = subprocess.run(  # noqa: S603
                [
                    nvidia_smi,
                    "--query-gpu=name,memory.total,driver_version",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            if query.returncode == 0:
                for line in query.stdout.splitlines():
                    parts = [part.strip() for part in line.split(",")]
                    if parts and parts[0]:
                        gpu_models.append(parts[0])
                    if len(parts) > 1 and parts[1].isdigit():
                        gpu_memory.append(int(parts[1]) * 1024 * 1024)
                    if len(parts) > 2:
                        cuda_driver = parts[2]
        except (OSError, subprocess.SubprocessError):
            pass
    total_ram = None
    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
        page_count = os.sysconf("SC_PHYS_PAGES")
        total_ram = int(page_size * page_count)
    except (AttributeError, OSError, ValueError):
        pass
    return RuntimeEnvironmentProvenance(
        python_version=platform.python_version(),
        operating_system=platform.platform(),
        architecture=platform.machine(),
        hostname=socket.gethostname(),
        conda_environment=os.environ.get("CONDA_DEFAULT_ENV"),
        python_packages=dict(sorted(packages.items(), key=lambda item: item[0].casefold())),
        pytorch_version=pytorch_version,
        cuda_runtime=cuda_runtime,
        cuda_driver=cuda_driver,
        cudnn_version=cudnn_version,
        gpu_models=gpu_models,
        gpu_count=len(gpu_models),
        gpu_memory_bytes=gpu_memory,
        cpu=platform.processor() or None,
        cpu_count=os.cpu_count(),
        total_ram_bytes=total_ram,
    )


def capture_scheduler_environment() -> SchedulerProvenance:
    if not os.environ.get("SLURM_JOB_ID"):
        return SchedulerProvenance()
    return SchedulerProvenance(
        backend="slurm",
        scheduler="slurm",
        job_id=os.environ.get("SLURM_JOB_ID"),
        queue=os.environ.get("SLURM_JOB_PARTITION"),
        node=os.environ.get("SLURMD_NODENAME") or os.environ.get("SLURM_NODELIST"),
        array_job_id=os.environ.get("SLURM_ARRAY_JOB_ID"),
    )


def _git_output(
    directory: Path, arguments: Sequence[str], *, limit: int = 1024 * 1024
) -> str | None:
    try:
        completed = subprocess.run(  # noqa: S603
            ["git", *arguments],
            cwd=directory,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout[:limit]


def _sanitize_remote(value: str | None) -> str | None:
    if not value:
        return None
    remote = value.strip()
    if "://" not in remote:
        return remote
    parsed = urlsplit(remote)
    hostname = parsed.hostname or ""
    if parsed.port:
        hostname = f"{hostname}:{parsed.port}"
    return urlunsplit((parsed.scheme, hostname, parsed.path, parsed.query, ""))


def _validate_run_id(run_id: str) -> None:
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise ExperimentTrackingError(
            "Identifiers must start with an alphanumeric character and use only ._- afterwards."
        )


def _validate_argv(argv: Sequence[str]) -> list[str]:
    clean = [str(item) for item in argv]
    if not clean or not clean[0].strip():
        raise ExperimentTrackingError("Execution requires a non-empty argv command.")
    if len(clean) > 256 or any("\x00" in item or len(item) > 16_384 for item in clean):
        raise ExperimentTrackingError("Command arguments exceed safe limits.")
    executable = Path(clean[0]).name.casefold()
    if executable in {"sh", "bash", "zsh", "dash", "fish", "cmd", "powershell", "pwsh"}:
        if any(item in {"-c", "/c", "-command", "--command"} for item in clean[1:]):
            raise ExperimentTrackingError(
                "Inline shell evaluation is not allowed; provide argv directly."
            )
    return clean


def _validated_environment(environment: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    actual: dict[str, str] = {}
    persisted: dict[str, str] = {}
    for key, value in environment.items():
        if not ENVIRONMENT_KEY_PATTERN.fullmatch(key) or "\x00" in value:
            raise ExperimentTrackingError(f"Invalid environment override: {key!r}")
        actual[key] = value
        persisted[key] = "<redacted>" if SECRET_KEY_PATTERN.search(key) else value
    return actual, persisted


def _redact_mapping(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): "<redacted>" if SECRET_KEY_PATTERN.search(str(key)) else _redact_mapping(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_mapping(item) for item in value]
    if isinstance(value, tuple):
        return [_redact_mapping(item) for item in value]
    return value


def _safe_metric_mapping(value: dict[str, Any]) -> dict[str, float]:
    safe: dict[str, float] = {}
    for key, item in value.items():
        if isinstance(item, bool):
            continue
        try:
            number = float(item)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            safe[str(key)] = number
    return safe


def _observations_from_data(
    raw: Any, *, mapping: dict[str, str] | None, source_path: str
) -> tuple[list[MetricObservation], dict[str, float]]:
    if isinstance(raw, dict) and isinstance(raw.get("run"), dict):
        raw = raw["run"]
    if isinstance(raw, dict) and isinstance(raw.get("metrics"), dict):
        metrics = _safe_metric_mapping(raw["metrics"])
        series_raw = raw.get("metric_series", [])
        observations = [
            MetricObservation.model_validate({**item, "source_path": source_path})
            for item in series_raw
            if isinstance(item, dict)
        ]
        if not observations:
            observations = [
                MetricObservation(name=name, value=value, source_path=source_path)
                for name, value in metrics.items()
            ]
        return observations, metrics
    rows = raw if isinstance(raw, list) else [raw]
    rows = [row for row in rows if isinstance(row, dict)]
    observations: list[MetricObservation] = []
    if mapping:
        metric_column = mapping.get("metric") or mapping.get("name")
        value_column = mapping.get("value")
        fixed_metric = mapping.get("metric_name")
        if not value_column or (not metric_column and not fixed_metric):
            raise ExperimentTrackingError(
                "Explicit mapping requires value and either metric/name or metric_name."
            )
        for row in rows:
            name = str(row.get(metric_column, "")) if metric_column else str(fixed_metric)
            number = _finite_number(row.get(value_column))
            if not name or number is None:
                continue
            timestamp = _parse_timestamp(row.get(mapping.get("timestamp", "")))
            observations.append(
                MetricObservation(
                    name=name,
                    value=number,
                    step=_optional_int(row.get(mapping.get("step", ""))),
                    epoch=_finite_number(row.get(mapping.get("epoch", ""))),
                    split=_optional_text(row.get(mapping.get("split", ""))),
                    dataset=_optional_text(row.get(mapping.get("dataset", ""))),
                    task=_optional_text(row.get(mapping.get("task", ""))),
                    timestamp=timestamp,
                    unit=mapping.get("unit"),
                    source_path=source_path,
                )
            )
    else:
        for row in rows:
            if {"name", "value"} <= row.keys() or {"metric", "value"} <= row.keys():
                name = str(row.get("name", row.get("metric", "")))
                number = _finite_number(row.get("value"))
                if name and number is not None:
                    observations.append(
                        MetricObservation(
                            name=name,
                            value=number,
                            step=_optional_int(row.get("step")),
                            epoch=_finite_number(row.get("epoch")),
                            split=_optional_text(row.get("split")),
                            dataset=_optional_text(row.get("dataset")),
                            task=_optional_text(row.get("task")),
                            timestamp=_parse_timestamp(
                                row.get("timestamp") or row.get("wall_time")
                            ),
                            unit=_optional_text(row.get("unit")),
                            source_path=source_path,
                        )
                    )
                continue
            ignored = {
                "step",
                "epoch",
                "split",
                "dataset",
                "task",
                "timestamp",
                "wall_time",
                "seed",
            }
            numeric = {
                str(key): number
                for key, value in row.items()
                if key not in ignored and (number := _finite_number(value)) is not None
            }
            for name, number in numeric.items():
                observations.append(
                    MetricObservation(
                        name=name,
                        value=number,
                        step=_optional_int(row.get("step")),
                        epoch=_finite_number(row.get("epoch")),
                        split=_optional_text(row.get("split")),
                        dataset=_optional_text(row.get("dataset")),
                        task=_optional_text(row.get("task")),
                        timestamp=_parse_timestamp(row.get("timestamp") or row.get("wall_time")),
                        source_path=source_path,
                    )
                )
    summaries: dict[str, float] = {}
    for observation in observations:
        summaries[observation.name] = observation.value
    return observations, summaries


def _metric_file_columns(path: Path) -> list[str]:
    suffix = path.suffix.casefold()
    if suffix == ".csv":
        with path.open(newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle).fieldnames or [])
    try:
        if suffix in {".yaml", ".yml"}:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        elif suffix == ".json":
            raw = json.loads(path.read_text(encoding="utf-8"))
        elif suffix == ".jsonl":
            raw = json.loads(
                next(line for line in path.read_text(encoding="utf-8").splitlines() if line)
            )
        else:
            return []
    except (OSError, ValueError, StopIteration, yaml.YAMLError):
        return []
    if isinstance(raw, list) and raw:
        raw = raw[0]
    return sorted(str(key) for key in raw) if isinstance(raw, dict) else []


def _load_tensorboard_scalars(path: Path) -> dict[str, list[MetricObservation]]:
    try:
        accumulator_module = importlib.import_module(
            "tensorboard.backend.event_processing.event_accumulator"
        )
    except ModuleNotFoundError as exc:
        raise ExecutionUnavailableError(
            "TensorBoard ingestion requires the optional tensorboard dependency."
        ) from exc
    accumulator = accumulator_module.EventAccumulator(
        str(path), size_guidance={accumulator_module.SCALARS: 0}
    )
    accumulator.Reload()
    scalars: dict[str, list[MetricObservation]] = {}
    for tag in accumulator.Tags().get("scalars", []):
        for event in accumulator.Scalars(tag):
            number = float(event.value)
            if math.isfinite(number):
                scalars.setdefault(tag, []).append(
                    MetricObservation(
                        name=tag,
                        value=number,
                        step=max(0, int(event.step)),
                        timestamp=datetime.fromtimestamp(event.wall_time, tz=timezone.utc),
                        source_path=str(path),
                    )
                )
    return scalars


def _wandb_client() -> Any:
    try:
        wandb = importlib.import_module("wandb")
    except ModuleNotFoundError as exc:
        raise ExecutionUnavailableError("W&B import requires the optional wandb package.") from exc
    return wandb.Api()


def _wandb_history(remote: Any, metrics: Sequence[str]) -> list[MetricObservation]:
    if not metrics:
        return []
    observations: list[MetricObservation] = []
    history = remote.scan_history(keys=[*metrics, "_step", "_timestamp"])
    for row in history:
        for metric in metrics:
            number = _finite_number(row.get(metric))
            if number is not None:
                observations.append(
                    MetricObservation(
                        name=metric,
                        value=number,
                        step=_optional_int(row.get("_step")),
                        timestamp=_parse_timestamp(row.get("_timestamp")),
                    )
                )
    return observations


def _mlflow_client(tracking_uri: str | None) -> Any:
    try:
        mlflow = importlib.import_module("mlflow")
        client_module = importlib.import_module("mlflow.tracking")
    except ModuleNotFoundError as exc:
        raise ExecutionUnavailableError(
            "MLflow import requires the optional mlflow package."
        ) from exc
    if tracking_uri:
        mlflow.set_tracking_uri(tracking_uri)
    return client_module.MlflowClient()


def _plain_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    try:
        return dict(value)
    except (TypeError, ValueError):
        return {}


def _stream_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _artifact_role(path: Path) -> str:
    name = path.name.casefold()
    if path.suffix.casefold() in {".ckpt", ".pt", ".pth", ".safetensors"}:
        return "checkpoint"
    if "metric" in name:
        return "metrics"
    if "predict" in name:
        return "predictions"
    if path.suffix.casefold() in {".log", ".out", ".err"}:
        return "logs"
    if path.suffix.casefold() in {".png", ".jpg", ".jpeg", ".svg", ".pdf"}:
        return "figure"
    if path.suffix.casefold() in {".csv", ".tsv", ".tex"}:
        return "table"
    if path.suffix.casefold() in {".yaml", ".yml", ".toml", ".json"} and "config" in name:
        return "config"
    return "other"


def _tail_text(path: Path, *, max_bytes: int) -> tuple[list[str], bool]:
    size = path.stat().st_size
    with path.open("rb") as handle:
        if size > max_bytes:
            handle.seek(size - max_bytes)
            handle.readline()
        data = handle.read(max_bytes)
    return data.decode("utf-8", errors="replace").splitlines(), size > max_bytes


def _pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _run_fingerprint(run: Run) -> str:
    payload = {
        "id": run.id,
        "experiment_id": run.experiment_id,
        "metrics": run.metrics,
        "metric_series": [item.model_dump(mode="json") for item in run.metric_series],
        "artifacts": [{"path": item.path, "sha256": item.sha256} for item in run.artifact_manifest],
        "git": run.git.model_dump(mode="json") if run.git else None,
        "configuration": run.configuration.model_dump(mode="json") if run.configuration else None,
        "stale": run.stale,
        "stale_reasons": run.stale_reasons,
    }
    return _payload_hash(payload)


def _analysis_fingerprint(runs: Sequence[Run], metric: str) -> str:
    return _payload_hash(
        {
            "metric": metric,
            "runs": [
                {
                    "id": run.id,
                    "value": _metric_value(run, metric),
                    "series": [
                        item.model_dump(mode="json")
                        for item in run.metric_series
                        if item.name == metric
                    ],
                    "record": run.record_fingerprint,
                }
                for run in runs
            ],
        }
    )


def _metric_value(run: Run, metric: str) -> float | None:
    matching = [item.value for item in run.metric_series if item.name == metric]
    if matching:
        return matching[-1]
    return _finite_number(run.metrics.get(metric))


def _run_dimension(run: Run, dimension: str) -> Any:
    config = run.configuration
    if dimension == "dataset":
        return tuple(config.dataset_ids) if config else ()
    if dimension == "experiment":
        return run.experiment_id
    if dimension == "method":
        return config.model_id if config else None
    if dimension == "config_family":
        return config.config_family if config else None
    return None


def _group_runs(runs: Sequence[Run], grouping: Sequence[str]) -> dict[str, list[Run]]:
    if not grouping:
        return {"all": list(runs)}
    supported = {"group_id", "seed", "dataset", "model", "baseline", "ablation", "config_family"}
    unknown = set(grouping) - supported
    if unknown:
        raise ExperimentTrackingError(f"Unsupported grouping: {', '.join(sorted(unknown))}")
    grouped: dict[str, list[Run]] = {}
    for run in runs:
        config = run.configuration
        values: list[str] = []
        for key in grouping:
            value: Any
            if key == "group_id":
                value = run.group_id
            elif key == "seed":
                value = config.seed if config else run.seed
            elif key == "dataset":
                value = ",".join(config.dataset_ids) if config else None
            elif key == "model":
                value = config.model_id if config else None
            elif key == "baseline":
                value = config.baseline_id if config else None
            elif key == "ablation":
                value = config.ablation_id if config else None
            else:
                value = config.config_family if config else None
            values.append(f"{key}={value if value is not None else 'unknown'}")
        grouped.setdefault("; ".join(values), []).append(run)
    return grouped


def _cohens_d(left: Sequence[float], right: Sequence[float], *, paired: bool) -> float | None:
    if paired:
        differences = [right_value - left_value for left_value, right_value in zip(left, right)]
        if len(differences) < 2:
            return None
        deviation = statistics.stdev(differences)
        return statistics.fmean(differences) / deviation if deviation else None
    if len(left) < 2 or len(right) < 2:
        return None
    pooled_variance = (
        (len(left) - 1) * statistics.variance(left) + (len(right) - 1) * statistics.variance(right)
    ) / (len(left) + len(right) - 2)
    return (
        (statistics.fmean(right) - statistics.fmean(left)) / math.sqrt(pooled_variance)
        if pooled_variance > 0
        else None
    )


def _paired_permutation_p(left: Sequence[float], right: Sequence[float]) -> float:
    differences = [right_value - left_value for left_value, right_value in zip(left, right)]
    observed = abs(statistics.fmean(differences))
    outcomes = [
        abs(statistics.fmean(sign * value for sign, value in zip(signs, differences)))
        for signs in itertools.product((-1, 1), repeat=len(differences))
    ]
    return sum(value >= observed - 1e-15 for value in outcomes) / len(outcomes)


def _unpaired_permutation_p(left: Sequence[float], right: Sequence[float]) -> float:
    pooled = list(left) + list(right)
    observed = abs(statistics.fmean(right) - statistics.fmean(left))
    values: list[float] = []
    for indices in itertools.combinations(range(len(pooled)), len(left)):
        selected = set(indices)
        permuted_left = [value for index, value in enumerate(pooled) if index in selected]
        permuted_right = [value for index, value in enumerate(pooled) if index not in selected]
        values.append(abs(statistics.fmean(permuted_right) - statistics.fmean(permuted_left)))
    return sum(value >= observed - 1e-15 for value in values) / len(values)


def _registry_ids(path: Path, key: str) -> set[str]:
    data = read_yaml_mapping(path)
    values = data.get(key, [])
    return {str(item.get("id")) for item in values if isinstance(item, dict) and item.get("id")}


def _table_markdown(table: TableRecord) -> str:
    lines = [f"# {table.title}", "", "> Every result cell retains exact run provenance.", ""]
    lines.append("| " + " | ".join(table.columns) + " |")
    lines.append("| " + " | ".join("---" for _ in table.columns) + " |")
    for row in table.rows:
        lines.append(
            "| " + " | ".join(_display_number(row.get(column)) for column in table.columns) + " |"
        )
    return "\n".join(lines)


def _table_csv(table: TableRecord) -> str:
    import io

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=table.columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(table.rows)
    return buffer.getvalue()


def _table_latex(table: TableRecord) -> str:
    columns = "l" * len(table.columns)

    def escape(value: Any) -> str:
        return str(value).replace("_", r"\_").replace("%", r"\%")

    lines = [f"\\begin{{tabular}}{{{columns}}}", r"\hline"]
    lines.append(" & ".join(escape(column) for column in table.columns) + r" \\")
    lines.append(r"\hline")
    for row in table.rows:
        lines.append(
            " & ".join(escape(_display_number(row.get(column))) for column in table.columns)
            + r" \\"
        )
    lines.extend([r"\hline", r"\end{tabular}"])
    return "\n".join(lines)


def _display_number(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def _find_references(directory: Path, tokens: set[str]) -> list[dict[str, str]]:
    if not directory.exists() or not tokens:
        return []
    hits: list[dict[str, str]] = []
    for path in directory.rglob("*"):
        if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for token in sorted(tokens):
            if token in text:
                hits.append({"path": str(path), "source_id": token})
    return hits


def _validate_slurm_options(options: dict[str, str]) -> dict[str, str]:
    allowed = {
        "job-name",
        "partition",
        "time",
        "nodes",
        "ntasks",
        "cpus-per-task",
        "mem",
        "gres",
        "array",
    }
    clean: dict[str, str] = {}
    for key, value in options.items():
        if key not in allowed or not value or any(character in value for character in "\r\n\x00"):
            raise ExperimentTrackingError(f"Invalid Slurm option: {key}")
        clean[key] = str(value)
    return clean


def _bounded_text(value: str, limit: int) -> str:
    return value[:limit].strip()


def _append_note(existing: str | None, message: str) -> str:
    return f"{existing}\n{message}" if existing else message


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _optional_int(value: Any) -> int | None:
    number = _finite_number(value)
    if number is None or number < 0 or not number.is_integer():
        return None
    return int(number)


def _optional_text(value: Any) -> str | None:
    return str(value) if value not in {None, ""} else None


def _parse_timestamp(value: Any) -> datetime | None:
    if value in {None, ""}:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    number = _finite_number(value)
    if number is not None:
        try:
            return datetime.fromtimestamp(number, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _distinct(values: Iterable[Any]) -> list[Any]:
    unique: list[Any] = []
    fingerprints: set[str] = set()
    for value in values:
        fingerprint = json.dumps(value, sort_keys=True, default=str)
        if fingerprint not in fingerprints:
            fingerprints.add(fingerprint)
            unique.append(value)
    return unique


def _payload_hash(value: Any) -> str:
    serialized = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode()).hexdigest()
