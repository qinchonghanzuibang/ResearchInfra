"""Deterministic installed reference plugins used by authors and contract tests."""

from __future__ import annotations

import hashlib
import math
from typing import Any

from researchinfra.extensions.api import (
    ExtensionDiagnostic,
    ExtensionManifest,
    PluginBundle,
)


class _Ready:
    def readiness(self, _config: dict[str, Any]) -> ExtensionDiagnostic:
        return ExtensionDiagnostic(status="ready", message="Deterministic reference is ready.")


class ReferenceImporter(_Ready):
    def preview(self, value: str, _config: dict[str, Any]) -> list[dict[str, Any]]:
        title = value.strip()
        return [
            {
                "id": "reference-" + hashlib.sha256(title.encode()).hexdigest()[:12],
                "title": title,
                "source_type": "note",
                "target": f"reference://{title}",
                "status": "preview",
            }
        ]


class ReferenceModels(_Ready):
    def complete(self, prompt: str, _config: dict[str, Any]) -> dict[str, Any]:
        return {
            "text": f"reference:{hashlib.sha256(prompt.encode()).hexdigest()[:16]}",
            "usage": {"input_chars": len(prompt), "output_chars": 26},
        }

    def embed(self, texts: list[str], _config: dict[str, Any]) -> list[list[float]]:
        vectors = []
        for text in texts:
            digest = hashlib.sha256(text.encode()).digest()
            vector = [float(digest[index]) / 255.0 for index in range(8)]
            norm = math.sqrt(sum(value * value for value in vector)) or 1.0
            vectors.append([value / norm for value in vector])
        return vectors


class ReferenceChecker(_Ready):
    def check(self, record: dict[str, Any], _config: dict[str, Any]) -> ExtensionDiagnostic:
        identifier = str(record.get("id", "")).strip()
        return ExtensionDiagnostic(
            status="ready" if identifier else "warning",
            message="Record has a stable id." if identifier else "Record is missing an id.",
            details={"has_id": bool(identifier)},
        )


class ReferenceVenue(_Ready):
    def profile(self, _config: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": "reference-venue",
            "name": "Reference Venue",
            "submission_formats": ["pdf"],
            "anonymous": True,
            "page_limit": 8,
        }


def importer_plugin() -> PluginBundle:
    return PluginBundle(
        manifest=ExtensionManifest(
            id="reference-importer",
            name="Reference importer",
            version="1.0.0",
            extension_types=("importer",),
            capabilities=("preview", "deterministic"),
            config_schema={
                "type": "object",
                "properties": {"mode": {"type": "string", "enum": ["preview"]}},
                "additionalProperties": False,
            },
            description="Safe preview-only importer SDK reference.",
        ),
        extensions={"importer": ReferenceImporter()},
    )


def model_plugin() -> PluginBundle:
    implementation = ReferenceModels()
    return PluginBundle(
        manifest=ExtensionManifest(
            id="reference-models",
            name="Reference model and embedding provider",
            version="1.0.0",
            extension_types=("model", "embedding"),
            capabilities=("chat", "structured", "embeddings", "usage"),
            description="Deterministic no-network model and embedding SDK reference.",
        ),
        extensions={"model": implementation, "embedding": implementation},
    )


def checker_plugin() -> PluginBundle:
    return PluginBundle(
        manifest=ExtensionManifest(
            id="reference-checker",
            name="Reference checker",
            version="1.0.0",
            extension_types=("checker",),
            capabilities=("read-only", "diagnostics"),
            description="Deterministic read-only checker SDK reference.",
        ),
        extensions={"checker": ReferenceChecker()},
    )


def venue_plugin() -> PluginBundle:
    return PluginBundle(
        manifest=ExtensionManifest(
            id="reference-venue",
            name="Reference venue",
            version="1.0.0",
            extension_types=("venue",),
            capabilities=("submission-profile", "anonymity"),
            description="Minimal complete venue extension SDK reference.",
        ),
        extensions={"venue": ReferenceVenue()},
    )
