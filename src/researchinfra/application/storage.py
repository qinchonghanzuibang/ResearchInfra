"""Workspace-bound file access, concurrency checks, and mutation auditing."""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from researchinfra.workspace_files import atomic_write_text, content_hash


class UnsafeWorkspacePathError(ValueError):
    """Raised when a browser-supplied path leaves the workspace boundary."""


class EditConflictError(RuntimeError):
    """Raised when optimistic concurrency detects an external edit."""


class UnsupportedEditableFileError(ValueError):
    """Raised when a requested file is not an approved draft format."""


EDITABLE_SUFFIXES = {".md", ".markdown", ".tex", ".bib"}


class SafeWorkspacePaths:
    """Resolve only workspace-relative paths without symlink escape."""

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = Path(workspace).expanduser().resolve()

    def resolve(
        self,
        relative_path: str,
        *,
        must_exist: bool = False,
        allowed_suffixes: set[str] | None = None,
    ) -> Path:
        candidate = Path(relative_path)
        if not relative_path.strip() or candidate.is_absolute() or ".." in candidate.parts:
            raise UnsafeWorkspacePathError("Path must be a safe workspace-relative path.")
        resolved = (self.workspace / candidate).resolve(strict=False)
        try:
            resolved.relative_to(self.workspace)
        except ValueError as exc:
            raise UnsafeWorkspacePathError("Path escapes the workspace boundary.") from exc
        if must_exist and not resolved.is_file():
            raise FileNotFoundError(f"Workspace file not found: {relative_path}")
        if allowed_suffixes is not None and resolved.suffix.lower() not in allowed_suffixes:
            raise UnsupportedEditableFileError(
                f"Unsupported file type: {resolved.suffix or '(none)'}"
            )
        return resolved

    def relative(self, path: Path) -> str:
        return str(path.resolve().relative_to(self.workspace))


@dataclass(frozen=True)
class EditableFile:
    """Text plus its optimistic-concurrency token."""

    path: str
    content: str
    content_hash: str


class AuditLog:
    """Append metadata-only records for GUI mutations."""

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.path = self.workspace / ".researchinfra" / "audit.jsonl"

    def record(
        self,
        *,
        object_type: str,
        object_id: str,
        relative_path: str,
        old_hash: str | None,
        new_hash: str | None,
        operation: str,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "operation_id": str(uuid.uuid4()),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "object_type": object_type,
            "object_id": object_id,
            "relative_path": relative_path,
            "old_hash": old_hash,
            "new_hash": new_hash,
            "operation": operation,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return entry

    def recent(self, *, limit: int = 50) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        entries: list[dict[str, Any]] = []
        for line in lines[-limit:]:
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                entries.append(value)
        return list(reversed(entries))


class EditableFileService:
    """Read and safely update approved Markdown, LaTeX, and BibTeX files."""

    def __init__(self, workspace: str | Path, audit: AuditLog | None = None) -> None:
        self.paths = SafeWorkspacePaths(workspace)
        self.audit = audit or AuditLog(workspace)

    def read(self, relative_path: str) -> EditableFile:
        path = self.paths.resolve(
            relative_path,
            must_exist=True,
            allowed_suffixes=EDITABLE_SUFFIXES,
        )
        content = path.read_text(encoding="utf-8")
        return EditableFile(relative_path, content, content_hash(content))

    def write(
        self,
        relative_path: str,
        content: str,
        *,
        expected_hash: str,
        object_type: str = "draft",
        object_id: str | None = None,
    ) -> EditableFile:
        path = self.paths.resolve(
            relative_path,
            must_exist=True,
            allowed_suffixes=EDITABLE_SUFFIXES,
        )
        existing = path.read_text(encoding="utf-8")
        old_hash = content_hash(existing)
        if old_hash != expected_hash:
            raise EditConflictError(
                "The file changed outside the workbench. Reload it before saving your edits."
            )
        atomic_write_text(path, content)
        new_hash = content_hash(content)
        self.audit.record(
            object_type=object_type,
            object_id=object_id or path.stem,
            relative_path=self.paths.relative(path),
            old_hash=old_hash,
            new_hash=new_hash,
            operation="update",
        )
        return EditableFile(relative_path, content, new_hash)
