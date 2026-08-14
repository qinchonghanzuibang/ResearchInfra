"""Workspace migration, diagnosis, backup/restore, and generated performance fixtures."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from researchinfra import __version__
from researchinfra.application.services import ResearchWorkbench
from researchinfra.extensions import ExtensionManager
from researchinfra.indexing import WorkspaceIndex
from researchinfra.model_registry import ModelRegistry
from researchinfra.remote_execution import RemoteProfileStore
from researchinfra.schemas import WorkspaceConfig
from researchinfra.workspace import SUPPORTED_SCHEMA_VERSION, init_workspace, require_workspace
from researchinfra.workspace_files import atomic_write_text, read_yaml_mapping, write_yaml

CURRENT_SCHEMA_VERSION = SUPPORTED_SCHEMA_VERSION
MAX_ARCHIVE_FILES = 100_000
MAX_ARCHIVE_BYTES = 20 * 1024**3
_MIGRATION_MARKER = ".researchinfra/migration-state.json"
_CACHE_PREFIX = ".researchinfra/cache/"
_SECRET_NAMES = {
    ".env",
    "id_rsa",
    "id_ed25519",
    "credentials",
    "credentials.json",
    "secrets.yaml",
    "secrets.yml",
}


class LifecycleError(RuntimeError):
    """A safe lifecycle or portability error."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _version(value: str) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in value.split("."))
    except ValueError as exc:
        raise LifecycleError(f"Malformed workspace schema version: {value}") from exc


class MigrationService:
    """Ordered, previewable, backup-first workspace schema migration."""

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.config_path = self.workspace / ".researchinfra" / "workspace.yaml"
        if not self.config_path.is_file():
            raise LifecycleError(f"Workspace config not found: {self.config_path}")
        self.marker_path = self.workspace / _MIGRATION_MARKER
        self.base = self.workspace / ".researchinfra" / "migrations"

    def preview(self) -> dict[str, Any]:
        """Describe the ordered plan without mutating any file."""

        data = read_yaml_mapping(self.config_path)
        current = str(data.get("schema_version", "0.1"))
        if _version(current) > _version(CURRENT_SCHEMA_VERSION):
            raise LifecycleError(
                f"Workspace schema {current} is newer than supported {CURRENT_SCHEMA_VERSION}."
            )
        steps = []
        cursor = current
        while cursor != CURRENT_SCHEMA_VERSION:
            if cursor == "0.1":
                steps.append(
                    {
                        "from": "0.1",
                        "to": "0.2",
                        "changes": [
                            "set current schema version",
                            "preserve all existing and unknown fields",
                            "initialize extension configuration only when later requested",
                        ],
                    }
                )
                cursor = "0.2"
            else:
                raise LifecycleError(f"No ordered migration is available from schema {cursor}.")
        return {
            "workspace": ".",
            "current_schema": current,
            "target_schema": CURRENT_SCHEMA_VERSION,
            "status": "current" if not steps else "migration_available",
            "steps": steps,
            "mutated": False,
            "unknown_fields_preserved": True,
        }

    def migrate(self) -> dict[str, Any]:
        """Apply the previewed plan using backup, marker, and atomic replacement."""

        if self.marker_path.exists():
            raise LifecycleError(
                "An interrupted migration marker exists. Run migration recovery before retrying."
            )
        preview = self.preview()
        if not preview["steps"]:
            return {**preview, "status": "already_current", "mutated": False}
        operation_id = (
            "migration-"
            + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            + f"-{uuid.uuid4().hex[:8]}"
        )
        operation_dir = self.base / operation_id
        operation_dir.mkdir(parents=True, exist_ok=False)
        backup_path = operation_dir / "workspace.yaml.before"
        shutil.copy2(self.config_path, backup_path)
        before_hash = _sha256(self.config_path)
        marker = {
            "operation_id": operation_id,
            "status": "in_progress",
            "from_schema": preview["current_schema"],
            "target_schema": CURRENT_SCHEMA_VERSION,
            "backup": str(backup_path.relative_to(self.workspace)),
            "before_hash": before_hash,
            "started_at": _now(),
        }
        atomic_write_text(self.marker_path, json.dumps(marker, indent=2) + "\n")
        data = read_yaml_mapping(self.config_path)
        data["schema_version"] = CURRENT_SCHEMA_VERSION
        write_yaml(self.config_path, data)
        after_hash = _sha256(self.config_path)
        report = {
            **preview,
            "operation_id": operation_id,
            "status": "completed",
            "mutated": True,
            "backup": str(backup_path.relative_to(self.workspace)),
            "before_hash": before_hash,
            "after_hash": after_hash,
            "completed_at": _now(),
        }
        atomic_write_text(operation_dir / "report.json", json.dumps(report, indent=2) + "\n")
        self.marker_path.unlink()
        return report

    def recover(self) -> dict[str, Any]:
        """Finish or roll back one interrupted migration without guessing."""

        if not self.marker_path.exists():
            return {"status": "no_recovery_needed", "mutated": False}
        try:
            marker = json.loads(self.marker_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise LifecycleError(
                "Migration marker is malformed; manual recovery is required."
            ) from exc
        backup = self.workspace / str(marker.get("backup", ""))
        if not backup.is_file():
            raise LifecycleError(
                "Migration backup is missing; no automatic recovery was attempted."
            )
        current = read_yaml_mapping(self.config_path)
        if str(current.get("schema_version")) == str(marker.get("target_schema")):
            WorkspaceConfig.model_validate(current)
            action = "finalized_completed_migration"
        else:
            shutil.copy2(backup, self.config_path)
            action = "restored_pre_migration_backup"
        self.marker_path.unlink()
        return {"status": "recovered", "action": action, "mutated": True}


class WorkspaceDoctor:
    """Read-only health checks over canonical and derived workspace state."""

    def __init__(self, workspace: str | Path, *, preferences_dir: str | Path | None = None) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        if not (self.workspace / ".researchinfra" / "workspace.yaml").is_file():
            raise LifecycleError(f"Workspace config not found: {self.workspace}")
        self.preferences_dir = preferences_dir

    def run(self) -> dict[str, Any]:
        findings: list[dict[str, Any]] = []

        def add(severity: str, code: str, message: str, repair: str | None = None) -> None:
            finding = {"severity": severity, "code": code, "message": message}
            if repair:
                finding["repair"] = repair
            findings.append(finding)

        config_path = self.workspace / ".researchinfra" / "workspace.yaml"
        try:
            raw_config = read_yaml_mapping(config_path)
            schema = str(raw_config.get("schema_version", "0.1"))
            if _version(schema) > _version(CURRENT_SCHEMA_VERSION):
                add(
                    "error",
                    "unsupported_schema",
                    f"Workspace schema {schema} is newer than supported {CURRENT_SCHEMA_VERSION}.",
                )
            elif schema != CURRENT_SCHEMA_VERSION:
                add(
                    "warning",
                    "migration_available",
                    (
                        f"Workspace schema {schema} can be previewed and migrated to "
                        f"{CURRENT_SCHEMA_VERSION}."
                    ),
                    "researchinfra migrate --preview, then researchinfra migrate --yes",
                )
            else:
                add("healthy", "schema_current", f"Workspace schema {schema} is current.")
        except Exception as exc:  # noqa: BLE001 - diagnosis continues after malformed state
            add("error", "workspace_config", _safe_error(exc))

        ids: dict[str, list[str]] = {}
        malformed = 0
        for path in self._canonical_yaml_files():
            try:
                data = yaml.safe_load(path.read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError) as exc:
                malformed += 1
                add(
                    "error",
                    "malformed_yaml",
                    f"{path.relative_to(self.workspace)}: {_safe_error(exc)}",
                )
                continue
            if isinstance(data, dict) and isinstance(data.get("id"), str):
                ids.setdefault(data["id"], []).append(str(path.relative_to(self.workspace)))
        for identifier, paths in sorted(ids.items()):
            if len(paths) > 1:
                add(
                    "error",
                    "duplicate_id",
                    f"Duplicate top-level id {identifier}: {', '.join(paths)}",
                )
        if not malformed:
            add("healthy", "yaml_valid", "Canonical YAML files parsed successfully.")

        try:
            workbench = ResearchWorkbench(
                self.workspace,
                user_config_dir=self.preferences_dir,
                reconcile_agents=False,
            )
            sources = {item.id: item for item in workbench.sources.list()}
            documents = workbench.documents.list()
            for document in documents:
                if document.source_id not in sources:
                    add(
                        "error",
                        "dangling_document_source",
                        f"{document.id} -> {document.source_id}",
                    )
                if not (self.workspace / document.text_path).is_file():
                    add("error", "missing_document_text", f"{document.id}: {document.text_path}")
            for evidence in workbench.evidence.list():
                if evidence.source_id not in sources:
                    add(
                        "error",
                        "dangling_evidence_source",
                        f"{evidence.id} -> {evidence.source_id}",
                    )
                if not any(item.id == evidence.document_id for item in documents):
                    add(
                        "error",
                        "dangling_evidence_document",
                        f"{evidence.id} -> {evidence.document_id}",
                    )
            for source in sources.values():
                if source.local and not (self.workspace / source.local.path).is_file():
                    add("warning", "missing_source_file", f"{source.id}: {source.local.path}")

            index = workbench.index.status()
            add(
                "healthy" if index.get("fresh") else "warning",
                "index_ready" if index.get("fresh") else "stale_index",
                f"Derived index state: {index.get('state')}; fresh={index.get('fresh')}.",
                None
                if index.get("fresh")
                else "researchinfra semantic-index rebuild --lexical-only",
            )
            semantic = _read_only_semantic_status(self.workspace)
            semantic_state = str(semantic.get("semantic_state"))
            add(
                "healthy"
                if semantic_state == "ready"
                else "unavailable"
                if semantic_state == "unavailable"
                else "warning",
                "semantic_cache",
                f"Semantic cache state: {semantic_state}.",
            )

            for provider in ModelRegistry(self.workspace).list()["providers"]:
                if provider["enabled"]:
                    add(
                        "healthy" if provider.get("configured") else "warning",
                        "provider_readiness",
                        f"{provider['id']}: {provider.get('readiness_message')}",
                    )
            for backend in workbench.agents.backend_readiness():
                if backend.available or backend.backend == "manual":
                    add(
                        "healthy" if backend.configured else "unavailable",
                        "agent_backend",
                        f"{backend.backend}: {backend.message}",
                    )
        except Exception as exc:  # noqa: BLE001
            add("error", "canonical_state", _safe_error(exc))

        for finding in ExtensionManager(
            self.workspace, preferences_dir=self.preferences_dir
        ).doctor():
            add(str(finding["severity"]), str(finding["code"]), str(finding["message"]))

        for profile in RemoteProfileStore(self.preferences_dir).list():
            if not profile.remote_repository_root.startswith("/"):
                add("warning", "remote_profile", f"{profile.id}: repository root is not absolute.")
            else:
                add("healthy", "remote_profile", f"{profile.id}: local syntax is valid.")

        for tool in ("latexmk", "pdflatex"):
            add(
                "healthy" if shutil.which(tool) else "unavailable",
                f"tool_{tool}",
                f"{tool} {'is available' if shutil.which(tool) else 'was not found'}.",
            )
        try:
            result = subprocess.run(
                ["git", "-C", str(self.workspace), "status", "--short"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            add(
                "healthy" if result.returncode == 0 else "unavailable",
                "git_readiness",
                "Git repository is readable."
                if result.returncode == 0
                else "Workspace is not inside a readable Git repository.",
            )
        except (OSError, subprocess.TimeoutExpired):
            add("unavailable", "git_readiness", "Git readiness could not be determined.")

        if (self.workspace / _MIGRATION_MARKER).exists():
            add(
                "error",
                "interrupted_migration",
                "An interrupted migration requires explicit recovery.",
                "researchinfra migrate --recover",
            )
        counts = {severity: 0 for severity in ("healthy", "warning", "error", "unavailable")}
        for finding in findings:
            counts[str(finding["severity"])] += 1
        overall = "error" if counts["error"] else "warning" if counts["warning"] else "healthy"
        return {"status": overall, "counts": counts, "findings": findings, "mutated": False}

    def _canonical_yaml_files(self) -> list[Path]:
        return [
            path
            for path in sorted(self.workspace.rglob("*.yaml"))
            if _CACHE_PREFIX not in path.relative_to(self.workspace).as_posix()
        ]


class WorkspaceBackup:
    """Create and restore verified portable workspace archives."""

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = require_workspace(workspace)

    def create(
        self,
        output: str | Path,
        *,
        include_pdfs: bool = False,
        include_artifacts: bool = False,
    ) -> dict[str, Any]:
        output_path = Path(output).expanduser().resolve()
        if output_path.exists():
            raise LifecycleError(f"Backup output already exists: {output_path}")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        for abandoned in output_path.parent.glob(f".{output_path.name}.*.partial"):
            if abandoned.is_file():
                abandoned.unlink()
        temporary = output_path.with_name(f".{output_path.name}.{uuid.uuid4().hex}.partial")
        files: list[dict[str, Any]] = []
        excluded: dict[str, int] = {
            "cache": 0,
            "secrets": 0,
            "pdfs": 0,
            "artifacts": 0,
            "symlinks": 0,
        }
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for path in sorted(self.workspace.rglob("*")):
                    if not path.is_file():
                        continue
                    if path.resolve() == temporary:
                        continue
                    relative = path.relative_to(self.workspace).as_posix()
                    reason = self._excluded(
                        path,
                        relative,
                        include_pdfs=include_pdfs,
                        include_artifacts=include_artifacts,
                    )
                    if reason:
                        excluded[reason] += 1
                        continue
                    sha256 = _sha256(path)
                    size = path.stat().st_size
                    archive.write(path, f"workspace/{relative}")
                    files.append({"path": relative, "sha256": sha256, "size_bytes": size})
                manifest = {
                    "format": "researchinfra-workspace-backup",
                    "format_version": 1,
                    "researchinfra_version": __version__,
                    "schema_version": str(
                        read_yaml_mapping(self.workspace / ".researchinfra" / "workspace.yaml").get(
                            "schema_version", "unknown"
                        )
                    ),
                    "created_at": _now(),
                    "files": files,
                    "included_classes": [
                        "canonical_workspace",
                        *(["workspace_pdfs"] if include_pdfs else []),
                        *(["materialized_artifacts"] if include_artifacts else []),
                    ],
                    "excluded_classes": [
                        "derived_caches",
                        "environment_secrets",
                        "ssh_keys",
                        "conda_environments",
                        *([] if include_pdfs else ["workspace_pdfs"]),
                        *([] if include_artifacts else ["large_artifacts_and_checkpoints"]),
                    ],
                    "excluded_counts": excluded,
                }
                archive.writestr(
                    "manifest.json", json.dumps(manifest, indent=2, sort_keys=True) + "\n"
                )
            os.replace(temporary, output_path)
        finally:
            temporary.unlink(missing_ok=True)
        return {**manifest, "archive": str(output_path), "archive_sha256": _sha256(output_path)}

    @staticmethod
    def inspect(archive_path: str | Path, destination: str | Path | None = None) -> dict[str, Any]:
        path = Path(archive_path).expanduser().resolve()
        manifest, _members = _validated_archive(path)
        conflicts = []
        if destination is not None:
            root = Path(destination).expanduser().resolve()
            for item in manifest["files"]:
                target = root / str(item["path"])
                if target.exists():
                    conflicts.append(str(item["path"]))
        schema = str(manifest.get("schema_version", "0"))
        return {
            "status": "conflicts" if conflicts else "ready",
            "archive": str(path),
            "file_count": len(manifest["files"]),
            "schema_version": schema,
            "schema_supported": _version(schema) <= _version(CURRENT_SCHEMA_VERSION),
            "conflicts": conflicts[:1000],
            "conflict_count": len(conflicts),
            "requires_explicit_overwrite": bool(conflicts),
            "mutated": False,
        }

    @staticmethod
    def restore(
        archive_path: str | Path,
        destination: str | Path,
        *,
        overwrite: bool = False,
        migrate: bool = False,
    ) -> dict[str, Any]:
        archive = Path(archive_path).expanduser().resolve()
        target = Path(destination).expanduser().resolve()
        preview = WorkspaceBackup.inspect(archive, target)
        if not preview["schema_supported"]:
            raise LifecycleError(
                f"Backup schema {preview['schema_version']} is newer than supported "
                f"{CURRENT_SCHEMA_VERSION}."
            )
        if preview["conflicts"] and not overwrite:
            raise LifecycleError("Restore conflicts require explicit overwrite confirmation.")
        if target.is_file():
            raise LifecycleError("Restore destination must be a directory path.")
        if target.exists() and any(target.iterdir()) and not overwrite:
            raise LifecycleError("Restore destination is not empty; no merge was attempted.")
        manifest, _members = _validated_archive(archive)
        parent = target.parent
        parent.mkdir(parents=True, exist_ok=True)
        staging: Path | None = Path(tempfile.mkdtemp(prefix=f".{target.name}.restore-", dir=parent))
        previous: Path | None = None
        try:
            with zipfile.ZipFile(archive) as value:
                for item in manifest["files"]:
                    relative = PurePosixPath(str(item["path"]))
                    member = f"workspace/{relative.as_posix()}"
                    destination_path = staging / relative.as_posix()
                    destination_path.parent.mkdir(parents=True, exist_ok=True)
                    with value.open(member) as source, destination_path.open("wb") as sink:
                        shutil.copyfileobj(source, sink)
                    if _sha256(destination_path) != item["sha256"]:
                        raise LifecycleError(f"Restored file hash mismatch: {relative}")
            if target.exists():
                previous = target.with_name(f".{target.name}.before-restore-{uuid.uuid4().hex[:8]}")
                os.replace(target, previous)
            os.replace(staging, target)
            staging = None
            migration = None
            if migrate and str(manifest["schema_version"]) != CURRENT_SCHEMA_VERSION:
                migration = MigrationService(target).migrate()
            return {
                "status": "restored",
                "destination": str(target),
                "file_count": len(manifest["files"]),
                "verified": True,
                "previous_destination": str(previous) if previous else None,
                "migration": migration,
            }
        except Exception:
            if previous and previous.exists() and not target.exists():
                os.replace(previous, target)
            raise
        finally:
            if staging is not None and staging.exists():
                shutil.rmtree(staging)

    @staticmethod
    def _excluded(
        path: Path,
        relative: str,
        *,
        include_pdfs: bool,
        include_artifacts: bool,
    ) -> str | None:
        parts = PurePosixPath(relative).parts
        lowered = path.name.lower()
        if path.is_symlink():
            return "symlinks"
        if relative.startswith(_CACHE_PREFIX) or "__pycache__" in parts or ".git" in parts:
            return "cache"
        if (
            lowered in _SECRET_NAMES
            or lowered.startswith(".env")
            or any(token in lowered for token in ("api-key", "api_key", "access-token"))
            or lowered.endswith((".pem", ".key", ".p12", ".pfx"))
        ):
            return "secrets"
        if not include_pdfs and path.suffix.lower() == ".pdf":
            return "pdfs"
        if not include_artifacts and any(
            part.lower()
            in {
                "artifacts",
                "checkpoints",
                "builds",
                "node_modules",
                "envs",
                "env",
                "venv",
                ".venv",
                "conda-meta",
                ".ssh",
            }
            for part in parts
        ):
            return "artifacts"
        return None


class SyntheticWorkspaceBenchmark:
    """Generate and time a deterministic, clearly test-only file-first workspace."""

    BASE_COUNTS = {
        "sources": 5_000,
        "documents": 500,
        "chunks": 50_000,
        "evidence": 3_000,
        "projects": 100,
        "experiments": 500,
        "runs": 5_000,
        "claims": 3_000,
        "agent_tasks": 1_000,
    }

    @classmethod
    def generate(cls, destination: str | Path, *, scale: float = 1.0) -> dict[str, Any]:
        if not 0.001 <= scale <= 1.0:
            raise LifecycleError("Benchmark scale must be between 0.001 and 1.0.")
        target = Path(destination).expanduser().resolve()
        init_workspace(target, name="Synthetic benchmark workspace")
        counts = {key: max(1, round(value * scale)) for key, value in cls.BASE_COUNTS.items()}
        created = "2026-01-01T00:00:00+00:00"
        sources = [
            {
                "id": f"src-bench-{index:05d}",
                "source_type": "paper",
                "target": f"https://example.invalid/paper/{index}",
                "title": f"Synthetic benchmark paper {index}",
                "abstract": f"Synthetic retrieval topic {index % 97} with benchmark marker.",
                "authors": [f"Author {index % 200}"],
                "year": 2020 + index % 7,
                "tags": ["synthetic", f"topic-{index % 25}"],
                "created_at": created,
                "updated_at": created,
            }
            for index in range(counts["sources"])
        ]
        atomic_write_text(
            target / ".researchinfra" / "sources.yaml",
            json.dumps({"sources": sources}, separators=(",", ":")) + "\n",
        )

        chunks_per_document = max(1, counts["chunks"] // counts["documents"])
        written_chunks = 0
        for index in range(counts["documents"]):
            document_id = f"doc-bench-{index:05d}"
            base = target / "memory" / "documents" / document_id
            base.mkdir(parents=True, exist_ok=True)
            chunk_count = min(chunks_per_document, counts["chunks"] - written_chunks)
            chunks = [
                {
                    "id": f"chunk-{index:05d}-{offset:04d}",
                    "section": "body",
                    "text": (
                        f"Synthetic chunk {offset} for topic {(index + offset) % 97} benchmark."
                    ),
                }
                for offset in range(chunk_count)
            ]
            written_chunks += chunk_count
            text = "\n".join(item["text"] for item in chunks)
            atomic_write_text(base / "text.md", text + "\n")
            atomic_write_text(
                base / "metadata.yaml",
                json.dumps(
                    {
                        "id": document_id,
                        "source_id": f"src-bench-{index % counts['sources']:05d}",
                        "title": f"Synthetic document {index}",
                        "content_type": "text",
                        "text_path": f"memory/documents/{document_id}/text.md",
                        "metadata_path": f"memory/documents/{document_id}/metadata.yaml",
                        "chunks": chunks,
                        "extraction_status": "succeeded",
                        "created_at": created,
                    },
                    separators=(",", ":"),
                )
                + "\n",
            )
        counts["chunks"] = written_chunks

        for index in range(counts["evidence"]):
            document = index % counts["documents"]
            record = {
                "id": f"evidence-bench-{index:05d}",
                "source_id": f"src-bench-{document % counts['sources']:05d}",
                "document_id": f"doc-bench-{document:05d}",
                "chunk_id": f"chunk-{document:05d}-{index % chunks_per_document:04d}",
                "quote": f"Synthetic evidence {index} for benchmark only.",
                "tags": ["synthetic"],
                "project_ids": [f"project-bench-{index % counts['projects']:03d}"],
                "created_at": created,
            }
            atomic_write_text(
                target / "memory" / "evidence" / f"{record['id']}.yaml",
                json.dumps(record, separators=(",", ":")) + "\n",
            )

        experiments_per_project = max(1, counts["experiments"] // counts["projects"])
        runs_per_project = max(1, counts["runs"] // counts["projects"])
        claims_per_project = max(1, counts["claims"] // counts["projects"])
        tasks_per_project = max(1, counts["agent_tasks"] // counts["projects"])
        for index in range(counts["projects"]):
            project_id = f"project-bench-{index:03d}"
            base = target / "projects" / f"bench-{index:03d}"
            (base / "experiments").mkdir(parents=True, exist_ok=True)
            (base / "claims").mkdir(parents=True, exist_ok=True)
            (base / "agents" / "tasks").mkdir(parents=True, exist_ok=True)
            experiment_ids = [
                f"experiment-bench-{index:03d}-{offset:03d}"
                for offset in range(experiments_per_project)
            ]
            claim_ids = [
                f"claim-bench-{index:03d}-{offset:04d}" for offset in range(claims_per_project)
            ]
            project = {
                "id": project_id,
                "title": f"Synthetic benchmark project {index}",
                "status": "active",
                "sources": [f"src-bench-{index % counts['sources']:05d}"],
                "claims": claim_ids,
                "experiments": experiment_ids,
                "created_at": created,
                "updated_at": created,
            }
            atomic_write_text(base / "project.yaml", json.dumps(project) + "\n")
            runs = [
                {
                    "id": f"run-bench-{index:03d}-{offset:05d}",
                    "project_id": project_id,
                    "experiment_id": experiment_ids[offset % len(experiment_ids)],
                    "status": "completed",
                    "seed": offset,
                    "metrics": {"accuracy": 0.5 + (offset % 50) / 100},
                    "created_at": created,
                    "finished_at": created,
                }
                for offset in range(runs_per_project)
            ]
            atomic_write_text(
                base / "experiments" / "run_registry.yaml",
                json.dumps({"project_id": project_id, "runs": runs}, separators=(",", ":")) + "\n",
            )
            atomic_write_text(
                base / "claims" / "claim_evidence.yaml",
                json.dumps(
                    {
                        "project_id": project_id,
                        "claims": [
                            {"id": item, "text": f"Synthetic claim {item}", "status": "missing"}
                            for item in claim_ids
                        ],
                    },
                    separators=(",", ":"),
                )
                + "\n",
            )
            for offset in range(tasks_per_project):
                task = {
                    "id": f"task-bench-{index:03d}-{offset:04d}",
                    "title": f"Synthetic benchmark task {offset}",
                    "task_type": "analysis",
                    "project_id": project_id,
                    "backend": "manual",
                    "status": "queued",
                    "created_at": created,
                    "updated_at": created,
                }
                atomic_write_text(
                    base / "agents" / "tasks" / f"{task['id']}.yaml",
                    json.dumps(task, separators=(",", ":")) + "\n",
                )
        return {
            "workspace": str(target),
            "counts": counts,
            "synthetic_test_only": True,
            "method": "Deterministic file-first JSON-as-YAML records; no binaries or network.",
        }

    @classmethod
    def run(cls, workspace: str | Path) -> dict[str, Any]:
        target = require_workspace(workspace)
        timings: dict[str, float] = {}

        def measured(name: str, operation: Any) -> Any:
            started = time.perf_counter()
            result = operation()
            timings[name] = round(time.perf_counter() - started, 6)
            return result

        workbench = measured("startup", lambda: ResearchWorkbench(target))
        index_status = measured("index_build", workbench.index.rebuild)
        measured("keyword_search", lambda: workbench.index.search("benchmark topic 42", limit=25))
        measured("semantic_cache_lookup", workbench.semantic.status)
        projects = measured("project_loading", workbench.projects.list)
        selected = projects[0].id if projects else None
        measured(
            "evidence_graph",
            lambda: workbench.evidence_graph(project_id=selected, limit=500),
        )
        measured("dashboard_summary", workbench.dashboard)
        measured("agent_queue_loading", workbench.list_agent_tasks)
        return {
            "workspace": str(target),
            "timings_seconds": timings,
            "index": index_status,
            "measured_at": _now(),
            "method": (
                "Wall-clock perf_counter timings on generated canonical files; one warm process, "
                "index build cold, remaining interactions after index build. "
                "Results are machine-specific."
            ),
            "synthetic_test_only": True,
        }


def _validated_archive(path: Path) -> tuple[dict[str, Any], list[str]]:
    if not path.is_file():
        raise LifecycleError(f"Backup archive not found: {path}")
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ARCHIVE_FILES:
                raise LifecycleError("Backup archive contains too many files.")
            if sum(item.file_size for item in infos) > MAX_ARCHIVE_BYTES:
                raise LifecycleError("Backup archive exceeds the extraction size boundary.")
            names = [item.filename for item in infos]
            if len(names) != len(set(names)):
                raise LifecycleError("Backup archive contains duplicate members.")
            if "manifest.json" not in names:
                raise LifecycleError("Backup manifest is missing.")
            for info in infos:
                name = PurePosixPath(info.filename)
                mode = info.external_attr >> 16
                if name.is_absolute() or ".." in name.parts or "\x00" in info.filename:
                    raise LifecycleError("Backup archive contains an unsafe traversal path.")
                if stat.S_ISLNK(mode):
                    raise LifecycleError("Backup archive symlinks are not supported.")
            manifest = json.loads(archive.read("manifest.json"))
            if (
                not isinstance(manifest, dict)
                or manifest.get("format") != "researchinfra-workspace-backup"
            ):
                raise LifecycleError("Backup manifest format is unsupported.")
            files = manifest.get("files")
            if not isinstance(files, list):
                raise LifecycleError("Backup manifest file list is malformed.")
            expected: set[str] = set()
            declared_paths: set[str] = set()
            for item in files:
                if not isinstance(item, dict):
                    raise LifecycleError("Backup manifest file entry is malformed.")
                relative = PurePosixPath(str(item.get("path", "")))
                sha256 = item.get("sha256")
                size = item.get("size_bytes")
                if (
                    relative.is_absolute()
                    or not relative.parts
                    or ".." in relative.parts
                    or "\x00" in relative.as_posix()
                ):
                    raise LifecycleError("Backup manifest contains an unsafe file path.")
                if not isinstance(sha256, str) or len(sha256) != 64:
                    raise LifecycleError("Backup manifest contains a malformed hash.")
                if not isinstance(size, int) or size < 0:
                    raise LifecycleError("Backup manifest contains a malformed file size.")
                value = relative.as_posix()
                if value in declared_paths:
                    raise LifecycleError("Backup manifest contains duplicate file paths.")
                declared_paths.add(value)
                expected.add(f"workspace/{value}")
            present = {name for name in names if name != "manifest.json"}
            if expected != present:
                raise LifecycleError("Backup manifest and archive members do not match.")
            for item in files:
                data = archive.read(f"workspace/{item['path']}")
                if len(data) != item["size_bytes"]:
                    raise LifecycleError(f"Backup size mismatch: {item.get('path')}")
                if hashlib.sha256(data).hexdigest() != item.get("sha256"):
                    raise LifecycleError(f"Backup hash mismatch: {item.get('path')}")
    except (zipfile.BadZipFile, json.JSONDecodeError, KeyError, OSError) as exc:
        if isinstance(exc, LifecycleError):
            raise
        raise LifecycleError("Backup archive or manifest is malformed.") from exc
    return manifest, names


def _read_only_semantic_status(workspace: Path) -> dict[str, Any]:
    """Inspect retrieval metadata without creating tables or repairing derived state."""

    path = workspace / ".researchinfra" / "cache" / "retrieval.sqlite3"
    if not path.is_file():
        return {"semantic_state": "unavailable", "lexical_fresh": False}
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as connection:
            metadata = {
                str(key): str(value)
                for key, value in connection.execute("SELECT key, value FROM metadata")
            }
            unit_count = int(connection.execute("SELECT count(*) FROM units").fetchone()[0])
            embedded = int(
                connection.execute("SELECT count(DISTINCT unit_id) FROM embeddings").fetchone()[0]
            )
    except sqlite3.DatabaseError:
        return {"semantic_state": "invalid", "lexical_fresh": False}
    lexical_fresh = (
        metadata.get("lexical_fingerprint") == WorkspaceIndex(workspace).workspace_fingerprint()
    )
    return {
        "semantic_state": (
            "missing"
            if unit_count and not embedded
            else "stale"
            if embedded < unit_count
            else "ready"
        ),
        "lexical_fresh": lexical_fresh,
        "unit_count": unit_count,
        "embedded_units": embedded,
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_error(exc: Exception) -> str:
    return str(exc).replace("\n", " ")[:500] or type(exc).__name__
