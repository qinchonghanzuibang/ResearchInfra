"""Installed plugin discovery, compatibility, preferences, and failure isolation."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from researchinfra import __version__
from researchinfra.application.preferences import ApplicationPreferences
from researchinfra.extensions.api import (
    ENTRY_POINT_GROUP,
    EXTENSION_API_VERSION,
    ExtensionDiagnostic,
    PluginBundle,
)
from researchinfra.models.adapters import redact_sensitive_text
from researchinfra.workspace_files import read_yaml_mapping, write_yaml

_SENSITIVE_KEY = re.compile(r"(?i)(secret|password|token|api[_-]?key|credential|private[_-]?key)")


class ExtensionManagerError(RuntimeError):
    """Raised for a safe, user-facing extension management failure."""


@dataclass(frozen=True)
class _Candidate:
    name: str
    value: str
    distribution: str
    loader: Any


class ExtensionManager:
    """Manage installed entry-point plugins without importing workspace Python."""

    def __init__(
        self,
        workspace: str | Path,
        *,
        preferences_dir: str | Path | None = None,
        candidates: Iterable[Any] | None = None,
    ) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.preferences = ApplicationPreferences(preferences_dir)
        self.workspace_config_path = self.workspace / ".researchinfra" / "extensions.yaml"
        self._candidates = list(candidates) if candidates is not None else None

    def list(self) -> list[dict[str, Any]]:
        """Return bounded, non-secret state for every discovered plugin."""

        preferences = self.preferences.extension_preferences()
        rows: list[dict[str, Any]] = []
        for candidate in self._entry_points():
            preference = preferences.get(candidate.name)
            enabled = bool(preference and preference.get("enabled", False))
            base = {
                "id": candidate.name,
                "entry_point": candidate.value,
                "distribution": candidate.distribution,
                "enabled": enabled,
                "trusted_code": True,
            }
            try:
                bundle = self._load(candidate)
                compatible, compatibility = self._compatibility(bundle)
                state = (
                    "incompatible"
                    if not compatible
                    else "enabled"
                    if enabled
                    else "disabled"
                    if preference is not None
                    else "discovered"
                )
                rows.append(
                    {
                        **base,
                        **bundle.manifest.model_dump(mode="json"),
                        "state": state,
                        "compatibility": compatibility,
                        "readiness": "not tested" if enabled else "disabled",
                        "configuration": self.configuration(candidate.name),
                    }
                )
            except Exception as exc:  # noqa: BLE001 - plugin failures must be isolated
                rows.append(
                    {
                        **base,
                        "name": candidate.name,
                        "version": "unknown",
                        "api_version": "unknown",
                        "extension_types": [],
                        "capabilities": [],
                        "config_schema": {},
                        "state": "failed",
                        "compatibility": "load failed",
                        "readiness": self._safe_error(exc),
                    }
                )
        return rows

    def show(self, plugin_id: str) -> dict[str, Any]:
        """Return one plugin or fail without loading unrelated candidates."""

        self._id(plugin_id)
        row = next((item for item in self.list() if item["id"] == plugin_id), None)
        if row is None:
            raise ExtensionManagerError(f"Installed plugin not found: {plugin_id}")
        return row

    def enable(self, plugin_id: str) -> dict[str, Any]:
        """Enable a compatible installed plugin in OS-local preferences."""

        row = self.show(plugin_id)
        if row["state"] in {"failed", "incompatible"}:
            raise ExtensionManagerError(
                f"Plugin `{plugin_id}` cannot be enabled while {row['state']}."
            )
        self.preferences.set_extension_enabled(plugin_id, True)
        return self.show(plugin_id)

    def disable(self, plugin_id: str) -> dict[str, Any]:
        """Disable a plugin without uninstalling its distribution."""

        self.show(plugin_id)
        self.preferences.set_extension_enabled(plugin_id, False)
        return self.show(plugin_id)

    def configure(
        self,
        plugin_id: str,
        *,
        workspace: dict[str, Any] | None = None,
        user: dict[str, Any] | None = None,
        secret_environment: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Store ordinary workspace/user values separately from environment references."""

        self.show(plugin_id)
        workspace_values = dict(workspace or {})
        user_values = dict(user or {})
        environment = dict(secret_environment or {})
        self._reject_secret_values(workspace_values)
        self._reject_secret_values(user_values)
        for key, value in environment.items():
            if not _SENSITIVE_KEY.search(key) or not re.fullmatch(r"[A-Z][A-Z0-9_]{1,127}", value):
                raise ExtensionManagerError(
                    "Secret configuration must map a sensitive field name to an environment "
                    "variable name; secret values are never stored."
                )
        bundle = self._load(self._candidate(plugin_id))
        combined = {
            **workspace_values,
            **user_values,
            **{key: f"${{{name}}}" for key, name in environment.items()},
        }
        self._validate_schema(combined, bundle.manifest.config_schema)
        data = read_yaml_mapping(self.workspace_config_path)
        plugins = data.get("plugins", {})
        if not isinstance(plugins, dict):
            plugins = {}
        plugins[plugin_id] = {"config": workspace_values}
        write_yaml(self.workspace_config_path, {"plugins": plugins})
        self.preferences.set_extension_config(
            plugin_id, user=user_values, secret_environment=environment
        )
        return self.show(plugin_id)

    def test(self, plugin_id: str) -> dict[str, Any]:
        """Run a plugin-provided readiness hook under a failure boundary."""

        row = self.show(plugin_id)
        if row["state"] not in {"enabled", "ready"}:
            raise ExtensionManagerError(f"Plugin `{plugin_id}` is not enabled.")
        candidate = self._candidate(plugin_id)
        try:
            bundle = self._load(candidate)
            config = self.configuration(plugin_id)
            diagnostics: list[dict[str, Any]] = []
            for kind, implementation in bundle.extensions.items():
                hook = getattr(implementation, "readiness", None) or getattr(
                    implementation, "test", None
                )
                result = (
                    hook(config)
                    if callable(hook)
                    else ExtensionDiagnostic(
                        status="ready", message=f"{kind} contract loaded successfully."
                    )
                )
                if not isinstance(result, ExtensionDiagnostic):
                    result = ExtensionDiagnostic.model_validate(result)
                diagnostics.append({"kind": kind, **result.model_dump(mode="json")})
            overall = (
                "failed" if any(item["status"] == "failed" for item in diagnostics) else "ready"
            )
            return {**row, "state": overall, "readiness": diagnostics}
        except Exception as exc:  # noqa: BLE001 - never let a plugin crash the host
            return {**row, "state": "failed", "readiness": self._safe_error(exc)}

    def doctor(self) -> list[dict[str, Any]]:
        """Report plugin discovery, local-code, compatibility, and readiness issues."""

        findings: list[dict[str, Any]] = []
        for directory in (
            self.workspace / "plugins",
            self.workspace / ".researchinfra" / "plugins",
        ):
            if directory.exists() and any(directory.rglob("*.py")):
                findings.append(
                    {
                        "severity": "error",
                        "code": "workspace_python_disabled",
                        "message": "Workspace-local plugin Python is disabled and was not loaded.",
                    }
                )
        for row in self.list():
            if row["state"] in {"failed", "incompatible"}:
                findings.append(
                    {
                        "severity": "error",
                        "code": f"plugin_{row['state']}",
                        "message": f"{row['id']}: {row['readiness']}",
                    }
                )
            elif row["enabled"]:
                tested = self.test(row["id"])
                if tested["state"] != "ready":
                    findings.append(
                        {
                            "severity": "warning",
                            "code": "plugin_not_ready",
                            "message": f"{row['id']}: {tested['readiness']}",
                        }
                    )
        return findings

    def implementation(self, plugin_id: str, kind: str) -> Any:
        """Return one enabled, compatible implementation."""

        row = self.show(plugin_id)
        if not row["enabled"] or row["state"] == "incompatible":
            raise ExtensionManagerError(f"Plugin `{plugin_id}` is not enabled and compatible.")
        bundle = self._load(self._candidate(plugin_id))
        implementation = bundle.extensions.get(kind)  # type: ignore[arg-type]
        if implementation is None:
            raise ExtensionManagerError(f"Plugin `{plugin_id}` does not provide `{kind}`.")
        return implementation

    def configuration(self, plugin_id: str) -> dict[str, Any]:
        """Resolve ordinary values and only the names of secret environment variables."""

        workspace_data = read_yaml_mapping(self.workspace_config_path)
        plugin_data = workspace_data.get("plugins", {}).get(plugin_id, {})
        workspace_values = plugin_data.get("config", {}) if isinstance(plugin_data, dict) else {}
        user_data = self.preferences.extension_preferences().get(plugin_id, {})
        return {
            "workspace": workspace_values if isinstance(workspace_values, dict) else {},
            "user": user_data.get("config", {}) if isinstance(user_data, dict) else {},
            "secret_environment": user_data.get("secret_environment", {})
            if isinstance(user_data, dict)
            else {},
        }

    def _entry_points(self) -> list[_Candidate]:
        raw = self._candidates
        if raw is None:
            raw = list(metadata.entry_points(group=ENTRY_POINT_GROUP))
        candidates = []
        for item in raw:
            distribution = getattr(getattr(item, "dist", None), "name", None) or "unknown"
            candidates.append(
                _Candidate(
                    name=str(item.name),
                    value=str(getattr(item, "value", item.name)),
                    distribution=str(distribution),
                    loader=item.load,
                )
            )
        return sorted(candidates, key=lambda item: item.name)

    def _candidate(self, plugin_id: str) -> _Candidate:
        candidate = next((item for item in self._entry_points() if item.name == plugin_id), None)
        if candidate is None:
            raise ExtensionManagerError(f"Installed plugin not found: {plugin_id}")
        return candidate

    def _load(self, candidate: _Candidate) -> PluginBundle:
        loaded = candidate.loader()
        value = loaded() if callable(loaded) else loaded
        bundle = value if isinstance(value, PluginBundle) else PluginBundle.model_validate(value)
        if bundle.manifest.id != candidate.name:
            raise ExtensionManagerError(
                f"Entry-point id `{candidate.name}` does not match manifest id "
                f"`{bundle.manifest.id}`."
            )
        if set(bundle.extensions) != set(bundle.manifest.extension_types):
            raise ExtensionManagerError("Manifest extension types do not match implementations.")
        return bundle

    def _compatibility(self, bundle: PluginBundle) -> tuple[bool, str]:
        manifest = bundle.manifest
        if manifest.api_version != EXTENSION_API_VERSION:
            return False, (f"plugin API {manifest.api_version}; host API {EXTENSION_API_VERSION}")
        try:
            compatible = Version(__version__) in SpecifierSet(manifest.researchinfra_version)
        except (InvalidSpecifier, InvalidVersion) as exc:
            raise ExtensionManagerError(
                "Plugin has malformed version compatibility metadata."
            ) from exc
        return compatible, (
            f"ResearchInfra {__version__} satisfies {manifest.researchinfra_version}"
            if compatible
            else f"ResearchInfra {__version__} does not satisfy {manifest.researchinfra_version}"
        )

    def _reject_secret_values(self, values: dict[str, Any]) -> None:
        def contains_secret_key(value: Any) -> bool:
            if isinstance(value, dict):
                return any(
                    _SENSITIVE_KEY.search(str(key)) or contains_secret_key(item)
                    for key, item in value.items()
                )
            if isinstance(value, list):
                return any(contains_secret_key(item) for item in value)
            return False

        if contains_secret_key(values):
            raise ExtensionManagerError(
                "Secret-like configuration cannot be stored in workspace or user settings. "
                "Use secret_environment with an environment variable name."
            )

    def _validate_schema(
        self,
        value: Any,
        schema: dict[str, Any],
        *,
        path: str = "configuration",
    ) -> None:
        """Validate the practical JSON Schema subset used by extension manifests."""

        if not schema:
            return
        expected = schema.get("type")
        types: dict[str, type[Any] | tuple[type[Any], ...]] = {
            "object": dict,
            "array": list,
            "string": str,
            "integer": int,
            "number": (int, float),
            "boolean": bool,
            "null": type(None),
        }
        if isinstance(expected, str) and expected in types:
            expected_type = types[expected]
            valid = isinstance(value, expected_type)
            if expected in {"integer", "number"} and isinstance(value, bool):
                valid = False
            if not valid:
                raise ExtensionManagerError(f"{path} must have JSON Schema type `{expected}`.")
        choices = schema.get("enum")
        if isinstance(choices, list) and value not in choices:
            raise ExtensionManagerError(f"{path} must be one of the declared enum values.")
        if isinstance(value, dict):
            properties = schema.get("properties", {})
            if not isinstance(properties, dict):
                raise ExtensionManagerError("Plugin configuration schema properties are malformed.")
            required = schema.get("required", [])
            if isinstance(required, list):
                missing = [key for key in required if key not in value]
                if missing:
                    raise ExtensionManagerError(
                        f"{path} is missing required fields: {', '.join(map(str, missing))}."
                    )
            if schema.get("additionalProperties") is False:
                unknown = sorted(set(value) - set(properties))
                if unknown:
                    raise ExtensionManagerError(
                        f"{path} contains unsupported fields: {', '.join(unknown)}."
                    )
            for key, item in value.items():
                child = properties.get(key)
                if isinstance(child, dict):
                    self._validate_schema(item, child, path=f"{path}.{key}")
        if isinstance(value, list) and isinstance(schema.get("items"), dict):
            for index, item in enumerate(value):
                self._validate_schema(item, schema["items"], path=f"{path}[{index}]")

    @staticmethod
    def _safe_error(exc: Exception) -> str:
        return redact_sensitive_text(str(exc).replace("\n", " "))[:500] or type(exc).__name__

    @staticmethod
    def _id(value: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,63}", value):
            raise ExtensionManagerError("Plugin id is malformed.")
        return value

    def export_json(self) -> str:
        """Return the manager state for CLI/API callers."""

        return json.dumps(self.list(), indent=2, sort_keys=True)
