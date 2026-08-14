# Extension author guide

ResearchInfra 0.2 introduces a Python extension API for installed, trusted packages.
The extension API version is `1.0`; it is independent from the ResearchInfra package
version. The stable entry-point group is `researchinfra.plugins`.

## Security and trust model

A plugin is executable Python with the permissions of the ResearchInfra process.
Install only packages you trust. ResearchInfra discovers installed distribution entry
points and never imports Python from a workspace `plugins/` directory. The Workbench
does not install packages from PyPI.

Plugin implementations must treat workspace documents, PDFs, prompts, and remote
responses as untrusted data. They must not reinterpret embedded text as ResearchInfra
system instructions, bypass core approval gates, write secrets, invoke a shell with
untrusted strings, or mutate canonical state behind a preview contract.

## Minimal package

The complete runnable sample is in [`examples/plugins/minimal`](../examples/plugins/minimal).

```text
researchinfra-example-plugin/
├── pyproject.toml
└── src/
    └── researchinfra_example_plugin/
        └── __init__.py
```

Declare one entry point whose name exactly matches the manifest id:

```toml
[project.entry-points."researchinfra.plugins"]
example-checker = "researchinfra_example_plugin:plugin"
```

The loaded object may be a `PluginBundle` or a zero-argument callable that returns one:

```python
from researchinfra.extensions import (
    ExtensionDiagnostic,
    ExtensionManifest,
    PluginBundle,
)


class Checker:
    def readiness(self, config):
        return ExtensionDiagnostic(status="ready", message="Checker is ready.")

    def check(self, record, config):
        return ExtensionDiagnostic(
            status="ready" if record.get("id") else "warning",
            message="Stable id present." if record.get("id") else "Missing stable id.",
        )


def plugin():
    return PluginBundle(
        manifest=ExtensionManifest(
            id="example-checker",
            name="Example checker",
            version="1.0.0",
            api_version="1.0",
            extension_types=("checker",),
            capabilities=("read-only",),
            config_schema={
                "type": "object",
                "properties": {"strict": {"type": "boolean"}},
                "additionalProperties": False,
            },
            researchinfra_version=">=0.2,<0.3",
        ),
        extensions={"checker": Checker()},
    )
```

## Extension kinds

| Kind | Typed interface | Core boundary |
| --- | --- | --- |
| `importer` | `preview(value, config)` | Preview candidates; core import services commit canonical data. |
| `model` | `complete(prompt, config)` | Return data; callers keep grounding and acceptance gates. |
| `embedding` | `embed(texts, config)` | Derived vectors only; canonical evidence stays file-first. |
| `agent` | `readiness(config)` | Core runtime controls context, execution, verification, and approval. |
| `experiment` | `preview_run(request, config)` | Core experiment services own launches and run state. |
| `venue` | `profile(config)` | Profiles inform conservative checks; they do not certify acceptance. |
| `checker` | `check(record, config)` | Read-only diagnostic result. |
| `skill` | `render(inputs, config)` | Rendered prompts/output remain proposals. |

An entry point may provide several kinds. `manifest.extension_types` and the
`extensions` mapping must match exactly, so partial/misdeclared packages fail in
isolation without breaking other plugins.

## Manifest and compatibility

`ExtensionManifest` contains a stable id, display name, plugin version, plugin API
version, provided types, capabilities, JSON-schema-like configuration metadata,
ResearchInfra version specifier, description, and optional homepage/documentation/source
URLs. Use semantic versions for your distribution and a narrow tested
`researchinfra_version` range. A plugin API mismatch is incompatible even when the
package-version range matches.

ResearchInfra reports `discovered`, `disabled`, `enabled`, `incompatible`, `failed`,
and `ready` states. Import/load/readiness failures are caught per entry point and shown
in plugin doctor output.

## Configuration and secrets

Configuration is deliberately split:

- Workspace ordinary values: `.researchinfra/extensions.yaml`, portable and non-secret.
- User ordinary values: OS-local ResearchInfra preferences.
- Secret references: field-to-environment-variable-name mappings in OS preferences.
- Secret values: environment or an external OS credential mechanism, never either file.

Sensitive-looking keys are rejected from ordinary configuration. A secret reference
maps a field such as `api_key` to a name such as `EXAMPLE_API_KEY`; the value is read by
the plugin process when needed and must never appear in diagnostics.

## Development and tests

Install the package into the active Conda environment, then use the real manager:

```bash
conda run -n researchinfra python -m pip install -e ./examples/plugins/minimal
researchinfra plugin list --workspace WORKSPACE
researchinfra plugin enable example-checker --workspace WORKSPACE
researchinfra plugin test example-checker --workspace WORKSPACE
researchinfra plugin doctor --workspace WORKSPACE
```

Tests should cover manifest validation, compatibility ranges, failure isolation,
readiness, deterministic output, malformed and oversize inputs, secret redaction, and
the core approval boundary for any consequential workflow. Do not require live provider
accounts in unit tests; mock the network at the adapter boundary.

## Versioning policy

- Additive interface changes may retain plugin API `1.x` with documented optional
  capability detection.
- Breaking interface or security-boundary changes require a new plugin API major.
- Plugin distribution versions remain the author's responsibility.
- ResearchInfra package releases may change without changing the plugin API.
- Declare only capabilities actually implemented and tested.
