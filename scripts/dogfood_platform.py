#!/usr/bin/env python3
"""Exercise the complete 0.2 platform from a built wheel in disposable state."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wheel", required=True, help="Built ResearchInfra wheel to install.")
    parser.add_argument("--benchmark-scale", type=float, default=1.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    wheel = Path(args.wheel).expanduser().resolve()
    if not wheel.is_file():
        raise SystemExit(f"Wheel not found: {wheel}")
    steps: list[dict[str, object]] = []

    def passed(number: int, name: str, **details: object) -> None:
        if number != len(steps) + 1:
            raise AssertionError(f"Dogfood step sequence error: {number}")
        steps.append({"step": number, "name": name, "status": "passed", **details})

    with tempfile.TemporaryDirectory(prefix="researchinfra-platform-dogfood-") as root_value:
        root = Path(root_value)
        target = root / "wheel-target"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-deps",
                "--target",
                str(target),
                str(wheel),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        sys.path.insert(0, str(target))
        from fastapi.testclient import TestClient
        from mcp import Client

        import researchinfra
        from researchinfra.application.services import ResearchWorkbench
        from researchinfra.extensions import ExtensionManager
        from researchinfra.indexing import WorkspaceIndex
        from researchinfra.lifecycle import (
            MigrationService,
            SyntheticWorkspaceBenchmark,
            WorkspaceBackup,
            WorkspaceDoctor,
        )
        from researchinfra.mcp_server import MCPBoundaryError, ResearchInfraMCP, create_mcp_server
        from researchinfra.web.app import create_app
        from researchinfra.workspace import init_workspace
        from researchinfra.workspace_files import write_yaml

        assert Path(researchinfra.__file__).resolve().is_relative_to(target.resolve())
        passed(1, "install wheel into temporary target", version=researchinfra.__version__)

        workspace = init_workspace(root / "workspace", name="Platform dogfood").path
        workbench = ResearchWorkbench(workspace)
        project = workbench.create_project(name="Extension Platform Dogfood")
        workbench.experiments.plan(project.id)
        project = workbench.projects.get(project.id)
        run = workbench.create_run(project.id, project.experiments[0], {"accuracy": 0.75})
        claim = workbench.create_claim(project.id, text="The dogfood run records accuracy 0.75.")
        workbench.paper.initialize(project.id)
        passed(2, "create workspace", project_id=project.id)

        preferences = root / "preferences"
        manager = ExtensionManager(workspace, preferences_dir=preferences)
        plugin_ids = {item["id"] for item in manager.list()}
        assert {
            "reference-importer",
            "reference-models",
            "reference-checker",
            "reference-venue",
        } <= plugin_ids
        passed(3, "discover reference plugins", plugins=sorted(plugin_ids))

        manager.enable("reference-importer")
        manager.disable("reference-importer")
        manager.enable("reference-importer")
        assert manager.test("reference-importer")["state"] == "ready"
        passed(4, "disable and enable plugin")

        importer = manager.implementation("reference-importer", "importer")
        assert importer.preview("Dogfood paper", {})[0]["status"] == "preview"
        passed(5, "exercise importer plugin")

        manager.enable("reference-models")
        models = manager.implementation("reference-models", "model")
        assert models.complete("dogfood", {})["text"].startswith("reference:")
        assert manager.implementation("reference-models", "embedding").embed(["dogfood"], {})
        passed(6, "exercise deterministic provider plugin")

        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(target)
        process = subprocess.Popen(
            [sys.executable, "-m", "researchinfra", "mcp", "--workspace", str(workspace)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment,
        )
        time.sleep(0.35)
        if process.poll() is not None:
            raise AssertionError(process.stderr.read().decode("utf-8", errors="replace"))
        process.terminate()
        process.wait(timeout=5)
        passed(7, "start MCP stdio server")

        async def mcp_calls() -> tuple[dict[str, object], dict[str, object]]:
            async with Client(create_mcp_server(workspace)) as client:
                summary = await client.read_resource("researchinfra://workspace/summary")
                search = await client.call_tool(
                    "search_workspace", {"query": "accuracy", "project_id": project.id}
                )
                assert summary.contents
                return search.structured_content, (
                    await client.call_tool(
                        "get_object",
                        {"kind": "runs", "object_id": run.id, "project_id": project.id},
                    )
                ).structured_content

        search_payload, run_payload = asyncio.run(mcp_calls())
        assert run_payload["item"]["id"] == run.id
        passed(8, "call MCP read tools")
        assert search_payload["total"] >= 1
        passed(9, "perform MCP hybrid search", result_count=search_payload["total"])

        facade = ResearchInfraMCP(workspace)
        assert facade.get_object("claims", claim.id, project_id=project.id)
        assert facade.get_object("runs", run.id, project_id=project.id)
        assert facade.list_objects("paper_sections", project_id=project.id)["total"] >= 1
        passed(10, "inspect claim run and paper objects")

        try:
            facade.get_object("sources", "../../etc/passwd")
        except MCPBoundaryError:
            pass
        else:
            raise AssertionError("Unsafe MCP object identifier was accepted")
        passed(11, "reject unsafe filesystem access")

        proposal = facade.propose_task(
            project.id,
            title="Review dogfood claim",
            task_type="claim",
            instruction="Review only; do not mutate canonical state.",
            inputs={"claim_id": claim.id},
        )
        passed(12, "create MCP proposal mutation", task_id=proposal["task"]["id"])
        assert proposal["approval_required"] and not proposal["executed"]
        passed(13, "verify MCP approval boundary")

        old = init_workspace(root / "old-workspace", name="Old fixture").path
        old_config_path = old / ".researchinfra" / "workspace.yaml"
        old_config = json.loads(
            json.dumps(__import__("yaml").safe_load(old_config_path.read_text()))
        )
        old_config["schema_version"] = "0.1"
        old_config["unknown_fixture"] = {"preserve": True}
        write_yaml(old_config_path, old_config)
        passed(14, "create old-version workspace fixture")

        migration = MigrationService(old)
        assert migration.preview()["steps"]
        passed(15, "preview migration")
        report = migration.migrate()
        passed(16, "apply ordered migration", operation_id=report["operation_id"])
        migrated_config = __import__("yaml").safe_load(old_config_path.read_text())
        assert migrated_config["unknown_fixture"] == {"preserve": True}
        assert hashlib.sha256(old_config_path.read_bytes()).hexdigest() == report["after_hash"]
        passed(17, "verify migrated hashes and state")

        archive = root / "workspace.zip"
        backup_manifest = WorkspaceBackup(workspace).create(archive)
        passed(18, "backup workspace", files=len(backup_manifest["files"]))
        restored = root / "restored"
        restore = WorkspaceBackup.restore(archive, restored)
        assert restore["verified"]
        passed(19, "restore workspace")
        inspect = WorkspaceBackup.inspect(archive, restored)
        assert inspect["conflict_count"] == len(backup_manifest["files"])
        passed(20, "verify backup manifest", archive_sha256=backup_manifest["archive_sha256"])

        cache = restored / ".researchinfra" / "cache"
        shutil.rmtree(cache, ignore_errors=True)
        assert not cache.exists()
        passed(21, "delete derived caches")
        WorkspaceIndex(restored).rebuild()
        assert WorkspaceIndex(restored).status()["state"] == "ready"
        passed(22, "rebuild derived index")

        doctor = WorkspaceDoctor(restored, preferences_dir=preferences).run()
        assert doctor["mutated"] is False
        passed(23, "run read-only workspace doctor", status=doctor["status"])

        benchmark_workspace = root / "benchmark"
        generated = SyntheticWorkspaceBenchmark.generate(
            benchmark_workspace, scale=args.benchmark_scale
        )
        passed(24, "generate synthetic benchmark workspace", counts=generated["counts"])
        benchmark = SyntheticWorkspaceBenchmark.run(benchmark_workspace)
        passed(25, "benchmark core interactions", timings=benchmark["timings_seconds"])

        with TestClient(
            create_app(restored, preferences_dir=preferences, execution_enabled=True)
        ) as client:
            assert client.get("/api/v1/sources").status_code == 200
            graph = client.get("/api/v1/evidence-graph", params={"limit": 50}).json()
            assert len(graph["nodes"]) <= 50
            assert client.get("/api/v1/settings").status_code == 200
        passed(26, "exercise bounded large-list GUI API behavior")

        interrupted = init_workspace(root / "interrupted", name="Interrupted fixture").path
        interrupted_config = interrupted / ".researchinfra" / "workspace.yaml"
        data = __import__("yaml").safe_load(interrupted_config.read_text())
        data["schema_version"] = "0.1"
        write_yaml(interrupted_config, data)
        interrupted_service = MigrationService(interrupted)
        recovery_backup = interrupted / ".researchinfra" / "migrations" / "crash" / "before.yaml"
        recovery_backup.parent.mkdir(parents=True)
        shutil.copy2(interrupted_config, recovery_backup)
        interrupted_service.marker_path.write_text(
            json.dumps(
                {
                    "target_schema": "0.2",
                    "backup": recovery_backup.relative_to(interrupted).as_posix(),
                }
            ),
            encoding="utf-8",
        )
        assert interrupted_service.recover()["status"] == "recovered"
        assert not interrupted_service.marker_path.exists()
        passed(27, "simulate interruption and explicit recovery")

    print(json.dumps({"status": "passed", "steps": steps}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
