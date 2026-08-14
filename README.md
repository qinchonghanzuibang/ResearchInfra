# ResearchInfra

ResearchInfra is a local, file-first research workbench for evidence, experiments,
papers, and human-reviewed agents. Researchers and automation share the same
inspectable Markdown, YAML, JSON, LaTeX, and BibTeX state; the browser workbench is
a view and workflow layer, not a second source of truth.

ResearchInfra 0.2.0 is a public alpha. It is useful for real local workflows, but it
does not certify scientific correctness, venue compliance, model output, or remote
execution results.

## Why it exists

- Evidence should remain traceable from an exact excerpt through a claim and into a
  paper section.
- Experiment results should retain command, Git, configuration, environment, run,
  metric, table, and figure provenance.
- Agent output should be a proposal until verification and explicit acceptance.
- Local research state should remain portable and usable without a hosted service or
  model-provider account.
- Extensions should add capability through a versioned contract instead of patching
  core internals.

## Product surfaces

The React/FastAPI Workbench includes a workspace launcher and onboarding, preview-first
Import Hub, Library, semantic evidence search, projects, experiment/run analysis,
claims, paper/review/submission workflows, Agent Workspace, Evidence Graph, installed
plugin manager, workspace doctor, migrations, and verified backup/restore.

The CLI exposes the same file-first services. A local stdio MCP server gives Codex,
Claude Code, and other compatible clients bounded object reads and proposal-only
mutations without arbitrary filesystem access.

## Install for development

Python 3.10+ is supported; Python 3.12 is recommended. Maintainers use the included
Conda environment. Do not use Conda `base`, and no project `.venv` is required.

```bash
conda env create -f environment.yml
conda activate researchinfra
python -m pip install -e ".[dev,ui]"
npm --prefix web install
```

Update an existing environment with:

```bash
conda env update -n researchinfra -f environment.yml --prune
conda activate researchinfra
python -m pip install -e ".[dev,ui]"
```

## Five-minute walkthrough

```bash
researchinfra init my-research
researchinfra ui --workspace my-research
```

In the Workbench:

1. Preview and import a PDF, notes file, bibliography, arXiv ID, DOI, or safe URL.
2. Inspect extracted text and save an exact evidence span.
3. Create a project and a falsifiable claim, then attach reviewed evidence.
4. Plan an experiment or record/import a real run with provenance.
5. Initialize the paper workspace and create a bounded patch proposal.
6. Run Settings → Workspace doctor, then create a portable verified backup.

No model provider is required for this workflow. Retrieval falls back to the lexical
index when embeddings are unavailable, and manual agent tasks remain usable.

Useful CLI checks:

```bash
researchinfra doctor --workspace my-research
researchinfra plugin list --workspace my-research
researchinfra migrate --workspace my-research --preview
researchinfra backup --workspace my-research --output my-research.rinfra.zip
researchinfra mcp --workspace my-research
```

## What 0.2.0 includes

- Preview-first imports with durable resumable batches and deterministic duplicate
  review.
- Exact-quote evidence, conservative claim relationships, grounded assistance, and
  keyword/semantic/hybrid search over disposable indexes.
- Remote-first OpenSSH and Slurm experiments, guarded local debugging, rich run
  provenance, imported tracking data, comparisons, analyses, tables, and figures.
- Evidence-constrained paper drafting, citations, reviewer concerns, anonymity and
  venue checks, submission snapshots, and allowlisted packages.
- A durable agent runtime with task DAGs, bounded contexts, immutable attempts,
  verification, hash-bound approval gates, isolated coding worktrees, and handoffs.
- Executable OpenAI-compatible, Anthropic, OpenRouter, Ollama, vLLM-compatible, and
  LiteLLM provider adapters with explicit chat/structured/embedding/streaming/usage
  capability reporting.
- A typed extension SDK (`researchinfra.plugins` entry points) for importers, model and
  embedding providers, agent and experiment backends, venues, checkers, and skills.
- A stdio MCP server with paginated reads, stable resources, hybrid search, and
  proposal tools that reuse normal approval boundaries.
- Ordered schema migration with preview/backup/report/recovery, read-only doctor,
  verified portable backup/restore, generated large-workspace benchmarks, and bounded
  GUI collection rendering.

## Architecture

```text
Workbench / CLI / MCP clients
             |
      typed application services
             |
 schemas + registries + approval gates
             |
 canonical workspace files          installed extension entry points
             |
 disposable indexes/caches          OS-local preferences + environment secrets
```

Canonical scientific state stays inside the workspace. Derived SQLite indexes can be
deleted and rebuilt. User conveniences, plugin enable switches, and remote profiles
live in OS-local preferences. Secret values are read from the environment or external
credential systems and are never written to workspace configuration. Installed plugin
distributions are trusted code; workspace-local Python plugins are disabled.

See [architecture](docs/architecture.md), [workspace schemas](docs/schemas.md),
[Workbench](docs/ui.md), [agent runtime](docs/agents.md), [paper workspace](docs/paper-workspace.md),
[extension author guide](docs/extensions.md), [MCP integration](docs/mcp.md), and
[operations and performance](docs/operations.md).

## Extension ecosystem

ResearchInfra discovers installed distributions through the
`researchinfra.plugins` Python entry-point group. The plugin API is currently `1.0`
and is versioned independently from the ResearchInfra package. Four deterministic
reference plugins ship as executable authoring examples but are disabled until a user
enables them.

Install third-party plugins only from sources you trust, inside the active environment:

```bash
conda run -n researchinfra python -m pip install PACKAGE
researchinfra plugin list --workspace my-research
researchinfra plugin enable PLUGIN_ID --workspace my-research
researchinfra plugin test PLUGIN_ID --workspace my-research
```

The Workbench intentionally does not install packages from PyPI in the browser.

## Development and release gates

```bash
conda run -n researchinfra python -m ruff check .
conda run -n researchinfra python -m ruff format --check .
conda run -n researchinfra python -m pytest
conda run -n researchinfra npm --prefix web run lint
conda run -n researchinfra npm --prefix web run test -- --run
conda run -n researchinfra npm --prefix web run build
conda run -n researchinfra npm --prefix web run test:e2e
conda run -n researchinfra python -m build
```

The GitHub Release workflow repeats the supported-Python, frontend, Chromium/visual,
and packaging gates, inspects the wheel, generates SHA-256 checksums, and attaches the
wheel and sdist to a GitHub Release. PyPI Trusted Publishing is deliberately absent
until repository maintainers configure it externally.

## Examples

- [data-centric MLLM](examples/data-centric-mllm)
- [VLA/world-model research](examples/vla-world-model)
- [complete evidence-first loop](examples/v1-loop)
- [minimal installed plugin](examples/plugins/minimal)

Examples demonstrate structure and test fixtures, not scientific findings.

## Honest limitations and roadmap

- Provider compatibility still depends on each upstream endpoint and model; capability
  metadata is an adapter contract, not a guarantee that a remote service is online.
- Venue profiles and submission checks are conservative helpers, not official venue
  certification.
- Semantic retrieval quality depends on the configured embedding model; keyword search
  remains the provider-free baseline.
- MCP clients are external trust boundaries. ResearchInfra rejects path-like IDs,
  oversize input, unsafe patch paths, and direct execution, but users must still review
  proposals and client permissions.
- Large-workspace timings are machine-specific synthetic benchmarks, never performance
  claims for a particular research corpus.
- Future work includes deeper domain-specific evidence classification, official
  versioned venue importers, broader reproducibility checks, and carefully measured
  incremental loading improvements.
