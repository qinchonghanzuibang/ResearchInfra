from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from pathlib import Path

import pytest
import yaml

from researchinfra.indexing import WorkspaceIndex
from researchinfra.lifecycle import (
    CURRENT_SCHEMA_VERSION,
    LifecycleError,
    MigrationService,
    SyntheticWorkspaceBenchmark,
    WorkspaceBackup,
    WorkspaceDoctor,
)
from researchinfra.workspace import init_workspace
from researchinfra.workspace_files import write_yaml


def file_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def old_workspace(tmp_path: Path) -> Path:
    workspace = init_workspace(tmp_path / "workspace").path
    config_path = workspace / ".researchinfra" / "workspace.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    config["schema_version"] = "0.1"
    config["future_unknown_field"] = {"must": "survive"}
    write_yaml(config_path, config)
    return workspace


def test_migration_preview_order_backup_unknown_fields_and_idempotence(tmp_path: Path) -> None:
    workspace = old_workspace(tmp_path)
    service = MigrationService(workspace)
    before = file_hashes(workspace)

    preview = service.preview()

    assert preview["steps"] == [
        {
            "from": "0.1",
            "to": "0.2",
            "changes": [
                "set current schema version",
                "preserve all existing and unknown fields",
                "initialize extension configuration only when later requested",
            ],
        }
    ]
    assert file_hashes(workspace) == before

    report = service.migrate()
    config = yaml.safe_load(
        (workspace / ".researchinfra" / "workspace.yaml").read_text(encoding="utf-8")
    )
    assert report["status"] == "completed"
    assert report["before_hash"] != report["after_hash"]
    assert (workspace / report["backup"]).is_file()
    assert config["schema_version"] == CURRENT_SCHEMA_VERSION
    assert config["future_unknown_field"] == {"must": "survive"}
    assert service.migrate()["status"] == "already_current"


def test_migration_newer_schema_and_interrupted_recovery(tmp_path: Path) -> None:
    workspace = old_workspace(tmp_path)
    service = MigrationService(workspace)
    config_path = workspace / ".researchinfra" / "workspace.yaml"
    backup = workspace / ".researchinfra" / "migrations" / "fixture" / "workspace.yaml.before"
    backup.parent.mkdir(parents=True)
    shutil.copy2(config_path, backup)
    marker = {
        "target_schema": CURRENT_SCHEMA_VERSION,
        "backup": backup.relative_to(workspace).as_posix(),
    }
    service.marker_path.write_text(json.dumps(marker), encoding="utf-8")
    changed = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    changed["name"] = "partially changed"
    write_yaml(config_path, changed)

    recovered = service.recover()

    assert recovered["action"] == "restored_pre_migration_backup"
    assert yaml.safe_load(config_path.read_text(encoding="utf-8"))["name"] != ("partially changed")
    assert not service.marker_path.exists()

    newer = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    newer["schema_version"] = "99.0"
    write_yaml(config_path, newer)
    with pytest.raises(LifecycleError, match="newer than supported"):
        service.preview()


def test_doctor_is_read_only_and_reports_real_severities(tmp_path: Path) -> None:
    workspace = init_workspace(tmp_path / "workspace").path
    malformed = workspace / "memory" / "claims" / "malformed.yaml"
    malformed.write_text("id: [unterminated", encoding="utf-8")
    before = file_hashes(workspace)

    result = WorkspaceDoctor(workspace, preferences_dir=tmp_path / "preferences").run()

    assert result["mutated"] is False
    assert result["status"] == "error"
    assert any(item["code"] == "malformed_yaml" for item in result["findings"])
    assert any(item["code"] == "schema_current" for item in result["findings"])
    assert any(item["code"] == "agent_backend" for item in result["findings"])
    assert not any(item["code"] == "canonical_state" for item in result["findings"])
    assert any(item["severity"] == "unavailable" for item in result["findings"])
    assert file_hashes(workspace) == before


def test_backup_manifest_exclusions_restore_conflicts_and_verification(tmp_path: Path) -> None:
    workspace = init_workspace(tmp_path / "workspace").path
    (workspace / "notes.md").write_text("canonical", encoding="utf-8")
    cache = workspace / ".researchinfra" / "cache" / "index.sqlite3"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"derived")
    (workspace / ".env.local").write_text("TOKEN=secret", encoding="utf-8")
    (workspace / "paper.pdf").write_bytes(b"pdf")
    artifact = workspace / "artifacts" / "checkpoint.bin"
    artifact.parent.mkdir()
    artifact.write_bytes(b"large")
    link = workspace / "linked-note.md"
    link.symlink_to(workspace / "notes.md")
    archive = tmp_path / "workspace.rinfra.zip"

    manifest = WorkspaceBackup(workspace).create(archive)

    paths = {item["path"] for item in manifest["files"]}
    assert "notes.md" in paths
    assert ".researchinfra/cache/index.sqlite3" not in paths
    assert ".env.local" not in paths
    assert "paper.pdf" not in paths
    assert "artifacts/checkpoint.bin" not in paths
    assert "linked-note.md" not in paths
    assert manifest["excluded_counts"] == {
        "cache": 1,
        "secrets": 1,
        "pdfs": 1,
        "artifacts": 1,
        "symlinks": 1,
    }
    preview = WorkspaceBackup.inspect(archive, tmp_path / "restored")
    assert preview["file_count"] == len(manifest["files"])
    assert preview["schema_supported"] is True

    restored = tmp_path / "restored"
    result = WorkspaceBackup.restore(archive, restored)
    assert result["verified"] is True
    assert (restored / "notes.md").read_text(encoding="utf-8") == "canonical"
    assert not (restored / ".env.local").exists()
    assert file_hashes(restored) == {item["path"]: item["sha256"] for item in manifest["files"]}
    with pytest.raises(LifecycleError, match="conflicts"):
        WorkspaceBackup.restore(archive, restored)


def test_backup_include_options_and_abandoned_partial_recovery(tmp_path: Path) -> None:
    workspace = init_workspace(tmp_path / "workspace").path
    (workspace / "paper.pdf").write_bytes(b"pdf")
    artifact = workspace / "artifacts" / "result.json"
    artifact.parent.mkdir()
    artifact.write_text("{}", encoding="utf-8")
    archive = tmp_path / "portable.zip"
    abandoned = tmp_path / ".portable.zip.interrupted.partial"
    abandoned.write_bytes(b"uncertain")

    manifest = WorkspaceBackup(workspace).create(archive, include_pdfs=True, include_artifacts=True)

    assert not abandoned.exists()
    assert {"paper.pdf", "artifacts/result.json"} <= {item["path"] for item in manifest["files"]}


def test_archive_traversal_duplicate_and_newer_schema_are_rejected(tmp_path: Path) -> None:
    traversal = tmp_path / "traversal.zip"
    manifest = {
        "format": "researchinfra-workspace-backup",
        "format_version": 1,
        "schema_version": CURRENT_SCHEMA_VERSION,
        "files": [
            {
                "path": "/absolute.txt",
                "sha256": hashlib.sha256(b"bad").hexdigest(),
                "size_bytes": 3,
            }
        ],
    }
    with zipfile.ZipFile(traversal, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("workspace//absolute.txt", b"bad")
    with pytest.raises(LifecycleError, match="unsafe"):
        WorkspaceBackup.inspect(traversal)

    workspace = init_workspace(tmp_path / "newer").path
    config = workspace / ".researchinfra" / "workspace.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data["schema_version"] = "99.0"
    write_yaml(config, data)
    archive_path = tmp_path / "newer.zip"
    payload = config.read_bytes()
    newer_manifest = {
        "format": "researchinfra-workspace-backup",
        "format_version": 1,
        "schema_version": "99.0",
        "files": [
            {
                "path": ".researchinfra/workspace.yaml",
                "sha256": hashlib.sha256(payload).hexdigest(),
                "size_bytes": len(payload),
            }
        ],
    }
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("manifest.json", json.dumps(newer_manifest))
        archive.writestr("workspace/.researchinfra/workspace.yaml", payload)
    assert WorkspaceBackup.inspect(archive_path)["schema_supported"] is False
    with pytest.raises(LifecycleError, match="newer than supported"):
        WorkspaceBackup.restore(archive_path, tmp_path / "unsupported-restore")


def test_scaled_benchmark_generates_realistic_categories_and_measures_interactions(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "benchmark"
    generated = SyntheticWorkspaceBenchmark.generate(workspace, scale=0.001)

    assert generated["synthetic_test_only"] is True
    assert generated["counts"] == {
        "sources": 5,
        "documents": 1,
        "chunks": 50,
        "evidence": 3,
        "projects": 1,
        "experiments": 1,
        "runs": 5,
        "claims": 3,
        "agent_tasks": 1,
    }
    measured = SyntheticWorkspaceBenchmark.run(workspace)
    assert set(measured["timings_seconds"]) == {
        "startup",
        "index_build",
        "keyword_search",
        "semantic_cache_lookup",
        "project_loading",
        "evidence_graph",
        "dashboard_summary",
        "agent_queue_loading",
    }
    assert all(value >= 0 for value in measured["timings_seconds"].values())
    assert measured["synthetic_test_only"] is True


def test_interrupted_index_rebuild_preserves_previous_cache(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    workspace = init_workspace(tmp_path / "workspace").path
    (workspace / "notes.md").write_text("first", encoding="utf-8")
    index = WorkspaceIndex(workspace)
    index.rebuild()
    before = index.path.read_bytes()

    def fail_entries():  # type: ignore[no-untyped-def]
        raise RuntimeError("simulated process interruption")

    monkeypatch.setattr(index, "_entries", fail_entries)
    with pytest.raises(RuntimeError, match="interruption"):
        index.rebuild()

    assert index.path.read_bytes() == before
    assert not list(index.cache_dir.glob(".index.*.sqlite3"))


def test_workspace_fingerprint_tolerates_file_removed_after_enumeration(
    tmp_path: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    workspace = init_workspace(tmp_path / "workspace").path
    transient = workspace / ".researchinfra" / "migration-state.json"
    transient.write_text("{}\n", encoding="utf-8")
    index = WorkspaceIndex(workspace)
    monkeypatch.setattr(index, "_canonical_files", lambda: [transient])

    transient.unlink()

    expected = hashlib.sha256()
    expected.update(b".researchinfra/migration-state.json")
    expected.update(b"<missing>")
    assert index.workspace_fingerprint() == expected.hexdigest()
