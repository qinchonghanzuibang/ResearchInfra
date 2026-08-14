"""Minimal complete ResearchInfra checker plugin."""

from typing import Any

from researchinfra.extensions import ExtensionDiagnostic, ExtensionManifest, PluginBundle


class ExampleChecker:
    """Deterministic read-only checker used in the extension author guide."""

    def readiness(self, _config: dict[str, Any]) -> ExtensionDiagnostic:
        return ExtensionDiagnostic(status="ready", message="Example checker is ready.")

    def check(self, record: dict[str, Any], _config: dict[str, Any]) -> ExtensionDiagnostic:
        has_id = bool(str(record.get("id", "")).strip())
        return ExtensionDiagnostic(
            status="ready" if has_id else "warning",
            message="Stable id present." if has_id else "Record is missing a stable id.",
            details={"has_id": has_id},
        )


def plugin() -> PluginBundle:
    """Return the installed entry-point payload."""

    return PluginBundle(
        manifest=ExtensionManifest(
            id="example-checker",
            name="Example checker",
            version="1.0.0",
            extension_types=("checker",),
            capabilities=("read-only", "diagnostics"),
            config_schema={
                "type": "object",
                "properties": {"strict": {"type": "boolean"}},
                "additionalProperties": False,
            },
            description="Minimal complete extension authoring sample.",
        ),
        extensions={"checker": ExampleChecker()},
    )
