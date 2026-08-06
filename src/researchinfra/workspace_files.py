"""Safe helpers for user-editable workspace YAML files."""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from pathlib import Path
from typing import Any, TypeVar

import yaml
from pydantic import BaseModel, ValidationError


class WorkspaceDataError(RuntimeError):
    """Raised when a workspace data file cannot be safely used."""


ModelT = TypeVar("ModelT", bound=BaseModel)


def read_yaml_mapping(path: Path) -> dict[str, Any]:
    """Read a YAML mapping or raise a recovery-oriented workspace error."""

    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise WorkspaceDataError(_malformed_file_message(path)) from exc
    if not isinstance(data, dict):
        raise WorkspaceDataError(_malformed_file_message(path))
    return data


def validate_yaml_model(model_type: type[ModelT], data: object, *, path: Path) -> ModelT:
    """Validate one parsed YAML record while retaining its source path."""

    try:
        return model_type.model_validate(data)
    except ValidationError as exc:
        raise WorkspaceDataError(_malformed_file_message(path)) from exc


def validate_yaml_records(
    data: dict[str, Any], *, key: str, model_type: type[ModelT], path: Path
) -> list[ModelT]:
    """Validate a named YAML list of schema records."""

    records = data.get(key, [])
    if not isinstance(records, list):
        raise WorkspaceDataError(_malformed_file_message(path))
    return [validate_yaml_model(model_type, record, path=path) for record in records]


def write_yaml(path: Path, data: object, *, create_parents: bool = True) -> None:
    """Validate serialization and atomically replace a workspace YAML file."""

    try:
        if create_parents:
            path.parent.mkdir(parents=True, exist_ok=True)
        rendered = yaml.safe_dump(data, sort_keys=False)
        # Round-trip before touching the destination so unserializable or malformed
        # output can never replace a valid user file.
        yaml.safe_load(rendered)
        atomic_write_text(path, rendered, create_parents=create_parents)
    except (OSError, yaml.YAMLError) as exc:
        raise WorkspaceDataError(
            f"Could not write workspace YAML/config file: {path}. "
            "Check permissions and the path, then retry."
        ) from exc


def atomic_write_text(path: Path, content: str, *, create_parents: bool = True) -> None:
    """Write UTF-8 text through a same-directory temporary file and ``os.replace``."""

    if create_parents:
        path.parent.mkdir(parents=True, exist_ok=True)
    previous_mode: int | None = None
    if path.exists():
        previous_mode = stat.S_IMODE(path.stat().st_mode)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_name = handle.name
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if previous_mode is not None:
            os.chmod(temporary_name, previous_mode)
        os.replace(temporary_name, path)
        temporary_name = None
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError as exc:
        raise WorkspaceDataError(
            f"Could not atomically write workspace file: {path}. "
            "Check permissions and available disk space, then retry."
        ) from exc
    finally:
        if temporary_name is not None:
            try:
                Path(temporary_name).unlink(missing_ok=True)
            except OSError:
                pass


def content_hash(content: str | bytes) -> str:
    """Return the stable SHA-256 hash used for optimistic concurrency."""

    value = content.encode("utf-8") if isinstance(content, str) else content
    return hashlib.sha256(value).hexdigest()


def _malformed_file_message(path: Path) -> str:
    return (
        f"Malformed YAML/config file: {path}. Fix its YAML syntax, restore it from git, "
        "or move the file aside and retry."
    )
