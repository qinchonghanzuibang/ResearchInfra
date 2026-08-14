from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from researchinfra.extensions import (
    EXTENSION_API_VERSION,
    ExtensionManager,
    ExtensionManagerError,
    ExtensionManifest,
    PluginBundle,
)
from researchinfra.extensions.reference import (
    checker_plugin,
    importer_plugin,
    model_plugin,
    venue_plugin,
)
from researchinfra.workspace import init_workspace


class FakeEntryPoint:
    def __init__(self, name: str, loader: Any) -> None:
        self.name = name
        self.value = f"fixture:{name}"
        self.dist = SimpleNamespace(name="fixture-distribution")
        self._loader = loader

    def load(self) -> Any:
        return self._loader


class ConfigurableImporter:
    def preview(self, value: str, config: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"id": value, "config": config}]

    def readiness(self, _config: dict[str, Any]) -> dict[str, str]:
        return {"status": "ready", "message": "Fixture is ready."}


def configurable_bundle(
    *, api_version: str = EXTENSION_API_VERSION, host_range: str = ">=0.2,<0.3"
) -> PluginBundle:
    return PluginBundle(
        manifest=ExtensionManifest(
            id="fixture-plugin",
            name="Fixture plugin",
            version="1.2.3",
            api_version=api_version,
            extension_types=("importer",),
            capabilities=("preview",),
            researchinfra_version=host_range,
            config_schema={
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["strict", "lenient"]},
                    "api_key": {"type": "string"},
                },
                "required": ["mode", "api_key"],
                "additionalProperties": False,
            },
        ),
        extensions={"importer": ConfigurableImporter()},
    )


@pytest.fixture
def workspace(tmp_path):  # type: ignore[no-untyped-def]
    return init_workspace(tmp_path / "workspace").path


def manager_for(workspace, tmp_path, *entries: FakeEntryPoint) -> ExtensionManager:  # type: ignore[no-untyped-def]
    return ExtensionManager(
        workspace,
        preferences_dir=tmp_path / "preferences",
        candidates=entries,
    )


def test_plugin_discovery_enable_disable_and_readiness(workspace, tmp_path) -> None:  # type: ignore[no-untyped-def]
    manager = manager_for(
        workspace,
        tmp_path,
        FakeEntryPoint("fixture-plugin", configurable_bundle),
    )

    discovered = manager.list()[0]
    assert discovered["state"] == "discovered"
    assert discovered["extension_types"] == ["importer"]
    assert discovered["capabilities"] == ["preview"]
    assert discovered["trusted_code"] is True

    assert manager.enable("fixture-plugin")["state"] == "enabled"
    assert manager.test("fixture-plugin")["state"] == "ready"
    implementation = manager.implementation("fixture-plugin", "importer")
    assert implementation.preview("record", {})[0]["id"] == "record"
    assert manager.disable("fixture-plugin")["state"] == "disabled"


def test_incompatible_and_failed_plugins_are_isolated_and_redacted(workspace, tmp_path) -> None:  # type: ignore[no-untyped-def]
    def broken() -> PluginBundle:
        raise RuntimeError("api_key=do-not-leak")

    manager = manager_for(
        workspace,
        tmp_path,
        FakeEntryPoint(
            "fixture-plugin",
            lambda: configurable_bundle(api_version="99.0"),
        ),
        FakeEntryPoint("broken-plugin", broken),
        FakeEntryPoint("reference-importer", importer_plugin),
    )
    rows = {item["id"]: item for item in manager.list()}

    assert rows["fixture-plugin"]["state"] == "incompatible"
    assert rows["broken-plugin"]["state"] == "failed"
    assert "do-not-leak" not in rows["broken-plugin"]["readiness"]
    assert "[REDACTED]" in rows["broken-plugin"]["readiness"]
    assert rows["reference-importer"]["state"] == "discovered"
    with pytest.raises(ExtensionManagerError, match="cannot be enabled"):
        manager.enable("fixture-plugin")


def test_typed_configuration_separates_workspace_user_and_secret_references(
    workspace, tmp_path
) -> None:  # type: ignore[no-untyped-def]
    manager = manager_for(
        workspace,
        tmp_path,
        FakeEntryPoint("fixture-plugin", configurable_bundle),
    )
    manager.configure(
        "fixture-plugin",
        workspace={"mode": "strict"},
        user={},
        secret_environment={"api_key": "FIXTURE_API_KEY"},
    )

    workspace_text = (workspace / ".researchinfra" / "extensions.yaml").read_text()
    preferences_text = (tmp_path / "preferences" / "preferences.json").read_text()
    assert "FIXTURE_API_KEY" not in workspace_text
    assert "do-not-leak" not in workspace_text + preferences_text
    assert yaml.safe_load(workspace_text)["plugins"]["fixture-plugin"]["config"] == {
        "mode": "strict"
    }
    resolved = manager.configuration("fixture-plugin")
    assert resolved["secret_environment"] == {"api_key": "FIXTURE_API_KEY"}
    assert "api_key" not in json.dumps(resolved["workspace"])

    with pytest.raises(ExtensionManagerError, match="Secret-like configuration"):
        manager.configure("fixture-plugin", workspace={"api_key": "literal-secret"})
    with pytest.raises(ExtensionManagerError, match="enum"):
        manager.configure(
            "fixture-plugin",
            workspace={"mode": "unsafe"},
            secret_environment={"api_key": "FIXTURE_API_KEY"},
        )
    with pytest.raises(ExtensionManagerError, match="Secret-like configuration"):
        manager.configure(
            "fixture-plugin",
            workspace={"nested": {"private_token": "literal"}},
        )


def test_workspace_python_is_reported_but_never_loaded(workspace, tmp_path) -> None:  # type: ignore[no-untyped-def]
    plugin_dir = workspace / "plugins"
    plugin_dir.mkdir()
    marker = workspace / "executed.txt"
    (plugin_dir / "malicious.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('executed')\n",
        encoding="utf-8",
    )
    manager = manager_for(workspace, tmp_path)

    findings = manager.doctor()

    assert any(item["code"] == "workspace_python_disabled" for item in findings)
    assert not marker.exists()


def test_reference_plugins_are_deterministic_and_cover_required_contracts() -> None:
    importer = importer_plugin()
    first = importer.extensions["importer"].preview("Paper title", {})
    second = importer.extensions["importer"].preview("Paper title", {})
    assert first == second

    models = model_plugin().extensions
    assert models["model"].complete("prompt", {}) == models["model"].complete("prompt", {})
    assert len(models["embedding"].embed(["one", "two"], {})) == 2
    assert checker_plugin().extensions["checker"].check({"id": "record"}, {}).status == "ready"
    assert venue_plugin().extensions["venue"].profile({})["anonymous"] is True
