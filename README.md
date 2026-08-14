# ResearchInfra

ResearchInfra is an alpha-stage, AI-native research operating system for
managing the full lifecycle of AI research in a local, file-first workspace.

It is designed for researchers and AI agents to work over the same durable
project state: papers, ideas, projects, experiments, baselines, runs, claims,
drafts, submissions, skills, and agent tasks. The local ResearchInfra Workbench
makes that state usable in a browser without turning it into a SaaS product, a
chatbot dashboard, or a second source of truth.

## Principles

- **File-first:** store research state in Markdown, YAML, JSON, LaTeX, and
  BibTeX whenever possible.
- **Agent-agnostic:** keep Codex, Claude Code, OpenHands, OpenClaw, API models,
  and local models behind adapter interfaces.
- **Evidence-grounded:** link claims and drafts to papers, experiments,
  figures, tables, and run records.
- **Human-in-the-loop:** assist researchers while keeping review, approval, and
  accountability explicit.
- **Open-source quality:** prefer typed Python, tests, readable docs, lightweight
  dependencies, and stable extension points.

## What v1 Provides

- `researchinfra ui` for a local Workspace Launcher, or
  `researchinfra ui --workspace PATH` for direct launch into the React/FastAPI
  Workbench. The application includes onboarding, an Import Hub, dashboard,
  inbox, library, projects, claims, evidence graph, agents, search, settings,
  and safe draft editing.
- Preview-first imports for PDFs, Markdown, text, HTML, BibTeX, RIS, CSL JSON,
  Zotero JSON, arXiv, DOI, and safe HTTP(S) URLs, backed by durable import
  batches and workspace-managed source files.
- Durable exact-quote evidence spans under `memory/evidence/`, conservative
  claim relationships, and rebuildable lexical/semantic indexes under the
  ignored `.researchinfra/cache/` directory. Search supports keyword, semantic,
  and Reciprocal Rank Fusion hybrid retrieval with provenance-preserving filters.
- A grounded Research Assistant, human-reviewed claim evidence suggestions,
  draft candidate-claim extraction, conservative numeric checks, and
  evidence-cited literature comparisons. Model output never becomes canonical
  evidence or a claim without an explicit user action.
- `researchinfra init <workspace>` to create a local workspace.
- Source registry commands for adding, listing, and inspecting local files and URLs.
- Feed and inbox commands for discovering sources before promotion.
- Document extraction commands for reading local PDFs, Markdown/text files, and
  lightweight HTML sources into file-first document records.
- Skill commands for listing, inspecting, creating, and dry-running reusable
  research workflows.
- Paper reading modes for skim, deep, idea, reviewer, reproduce, and
  related-work passes, with notes saved under `memory/readings/`.
- Project creation from ideas, Paper Cards, readings, or manual names, with
  project-local context, experiment, draft, agent, and review directories.
- Experiment planning registries, draft outline/section scaffolds, and agent
  task specs that preserve evidence and human approval gates.
- A reproducible experiment workbench with guarded local debugging, remote-first
  OpenSSH/Slurm execution, durable Git/config/environment provenance, bounded
  logs, artifact manifests, structured metrics, seed aggregation, conservative
  comparisons, and analysis-grounded tables and figures.
- Model provider registry commands for listing providers, setting task-specific
  defaults, and checking readiness without printing secrets.
- Result, table, figure, and claim registries that trace values back to run IDs
  and warn when evidence is missing.
- An [evidence-constrained paper workspace](docs/paper-workspace.md) with
  section navigation, reviewed grounded patches, claim/citation/asset
  provenance, review/rebuttal tracking, snapshots, anonymity checks,
  fixed-command LaTeX builds, and allowlisted submission packages.
- A durable [research agent runtime](docs/agents.md) with dependency-aware task
  scheduling, bounded context bundles, attempt history, event streams,
  verification, hash-bound approvals, isolated Git worktrees, and structured
  research handoffs.
- Optional OpenAI-compatible model calls through environment variables.
- Paper Card and Idea Card generation as Markdown plus YAML metadata.
- Pydantic schemas for core research objects:
  `WorkspaceConfig`, `Paper`, `Claim`, `Idea`, `Project`, `Experiment`, `Run`,
  `Draft`, `Review`, `AgentTask`, `ModelProviderConfig`, and
  `AgentBackendConfig`.
- A file-first workspace layout for sources, memory, projects, experiments,
  runs, figures, tables, drafts, submissions, skills, agents, templates, and
  docs.
- Real capability-reporting backends for manual and shell workflows, installed
  Codex and Claude Code CLIs, and explicitly configured API, OpenHands, and
  OpenClaw endpoints. Unconfigured integrations report unavailable honestly.
- Model provider interfaces with placeholder adapters for OpenAI-compatible
  APIs, LiteLLM, Ollama, Anthropic, OpenRouter, and vLLM.
- Skill directory conventions for reading, ideation, experiment planning,
  writing, reviewing, LaTeX, and submission support.
- Venue template placeholders for ACL, NeurIPS, ICLR, ICML, and arXiv.
- Example workspaces for data-centric MLLM research, VLA/world-model research,
  and the complete v1 loop.

## Quickstart

ResearchInfra requires Python 3.10 or newer; Python 3.12 is recommended. The
canonical maintainer setup uses the included Conda environment, which also owns
the Node.js and uv toolchains used by the Workbench:

```bash
conda env create -f environment.yml
conda activate researchinfra
uv pip install --python "$CONDA_PREFIX/bin/python" -e ".[dev,ui]"
npm --prefix web install
```

For an existing checkout environment:

```bash
conda env update -n researchinfra -f environment.yml --prune
conda activate researchinfra
uv pip install --python "$CONDA_PREFIX/bin/python" -e ".[dev,ui]"
npm --prefix web install
```

Do not run these maintainer commands in Conda `base`. ResearchInfra remains a
standards-compliant Python package that pip or uv can install in other isolated
environments, but no project `.venv` is required or recommended here.

After activating `researchinfra`, initialize a workspace and run the CLI:

```bash
researchinfra --help
python -m researchinfra --help
researchinfra init my-research
researchinfra project create \
  --workspace my-research \
  --name "Grounded Evaluation Study"

researchinfra experiment plan \
  --project project-grounded-evaluation-study \
  --workspace my-research
researchinfra experiment add-run \
  --project project-grounded-evaluation-study \
  --workspace my-research \
  --experiment experiment-grounded-evaluation-study-001 \
  --metric smoke_check=passed

researchinfra result summarize \
  --project project-grounded-evaluation-study \
  --workspace my-research
researchinfra table create \
  --project project-grounded-evaluation-study \
  --workspace my-research \
  --from-runs
researchinfra claim check \
  --project project-grounded-evaluation-study \
  --workspace my-research \
  --dry-run
researchinfra paper init \
  --project project-grounded-evaluation-study \
  --workspace my-research \
  --venue arxiv
researchinfra paper check \
  --project project-grounded-evaluation-study \
  --workspace my-research \
  --venue arxiv
```

Project state lives under `projects/<project-slug>/`. Experiment files are
written under `experiments/`, results under `results/`, tables under `tables/`,
figures under `figures/`, claim reports under `claims/`, paper files under
`paper/`, submissions under `submissions/`, and agent records under `agents/`.
Metrics enter the workspace only through explicit run records such as
`researchinfra experiment add-run --metric name=value`; the `smoke_check`
example above is a workflow check, not a scientific result.

ResearchInfra does not require a specific LLM provider. The default workspace
contains disabled provider placeholders and a manual backend. Inspect them with:

```bash
researchinfra model list --workspace my-research
researchinfra model set-default \
  --workspace my-research \
  --task reading \
  --provider openai-compatible \
  --model gpt-4o-mini
researchinfra model test --workspace my-research --task reading
```

Provider checks never print API keys.

Agent backends are configured separately from writing/retrieval model
providers. `researchinfra agent backend list --workspace my-research` reports
installed capabilities without claiming unavailable tools are ready. Create a
bounded task with `researchinfra agent create`, inspect its context and approval
gate, then run it with `researchinfra agent run ... --yes`. Agent success,
verification success, and human acceptance remain separate states; see the
[agent runtime guide](docs/agents.md).

Model defaults are used by model-invoking commands such as `researchinfra skill
run`, `paper read`, Paper Card creation, and Idea Card generation. In this alpha,
the executable runtime adapter is `openai-compatible`; LiteLLM, Ollama,
Anthropic, OpenRouter, and vLLM are visible configuration extension points and
report `can_execute: false` until concrete adapters are added. File-first
planning, claim, result, and submission commands remain provider-free.

Every workspace command validates `.researchinfra/workspace.yaml` before it
reads or writes research state. Run `researchinfra init <workspace>` first; a
typoed workspace path will fail rather than create a partial workspace.

### Reproducible and remote-first experiments

Canonical run state remains under each project in `experiments/`; remote GPU
checkpoints can remain on the server as hashed references. Remote profiles live
in OS user preferences and contain host aliases and paths, never keys,
passwords, tokens, or cloud credentials. The Workbench compares local and
remote Git state before submission and never synchronizes or commits code.

Direct SSH and remote Slurm jobs run independently after the local Workbench
closes. Reopening the project reconciles the durable scheduler job ID, remote
PID, manifest, logs, metrics, and artifact metadata. Local execution is
available as an explicitly confirmed debugging path. TensorBoard, W&B, MLflow,
JSON, JSONL, CSV, and YAML imports are previewed before canonical mutation;
W&B and MLflow remain optional external sources rather than sources of truth.

Analyses select exact run IDs and record fingerprints, grouping, aggregation,
and comparison assumptions. Generated Markdown/CSV/LaTeX tables retain
cell-level contributors; matplotlib line, bar, scatter, and error-bar figures
retain their recipe and output hash. When an input changes, downstream
analysis, table, figure, claim, and draft references are marked for review
instead of silently rewriting scientific prose.

### First No-API-Key Walkthrough

To inspect a complete evidence-first workspace without configuring a model,
copy the checked-in demo and run its local checks:

```bash
WORKSPACE="$(mktemp -d)/researchinfra-v1-loop"
cp -R examples/v1-loop "$WORKSPACE"
researchinfra result summarize --project project-evidence-loop --workspace "$WORKSPACE"
researchinfra claim check --project project-evidence-loop --workspace "$WORKSPACE" --dry-run
researchinfra paper check --project project-evidence-loop --workspace "$WORKSPACE" --venue arxiv
researchinfra agent run task-writing-0001 --project project-evidence-loop \
  --workspace "$WORKSPACE" --backend manual --dry-run
```

The demo records a smoke-check workflow artifact, not a scientific result. See
[examples/v1-loop](examples/v1-loop) for the complete source-to-agent sequence.

Open the checked-in demo directly in the local Workbench—no API key is needed:

```bash
researchinfra ui --workspace examples/v1-loop
```

### Start From an Empty Workspace

The main first-run path does not require an example workspace or provider:

```bash
researchinfra ui
```

In the local launcher, enter a new directory and choose **Create workspace**.
The onboarding panel leads to **Import**, where files can be dropped, selected
individually, or selected as a folder in browsers that support folder picking.
Bibliography exports can be uploaded as BibTeX, RIS, CSL JSON, or common Zotero
JSON; arXiv IDs, DOI values, and HTTP(S) URLs have dedicated inputs.

Every import is analyzed before it changes the source registry. Review parsed
metadata, warnings, attachments, and deterministic duplicate matches; correct
fields, add tags or a project, then choose skip, conservative metadata merge,
or import separately. Imported files are copied into
`sources/files/<hash-prefix>/`, extracted text is written through the existing
document pipeline, and search is refreshed after the batch. DOI-only and other
metadata-only papers remain valid, inspectable Library sources.

Interrupted batches are marked resumable on restart and can be retried from the
Import Hub. Canonical batch records live in `imports/batches/`; temporary upload
staging and the SQLite index remain disposable. Equivalent provider-free CLI
flows use the same service:

```bash
researchinfra import files paper.pdf notes.md --workspace my-research --dry-run
researchinfra import bibliography library.bib --workspace my-research --yes
researchinfra import arxiv 2401.01234 --workspace my-research --metadata-only --yes
researchinfra import doi 10.1000/example --workspace my-research --yes
researchinfra import url https://example.org/paper --workspace my-research --yes
researchinfra import status --workspace my-research
```

The server binds to `127.0.0.1` by default. The UI and API read the canonical
workspace files; SQLite is only a disposable search index. See
[docs/ui.md](docs/ui.md) for the evidence workflow and security model.

## Architecture

ResearchInfra separates durable research state from execution.

- **Schemas** define stable, typed objects that can be serialized into
  human-readable files.
- **Workspace initialization** creates a predictable local directory structure
  with starter documentation and placeholders.
- **Registries** preserve papers, readings, projects, runs, metrics, tables,
  figures, claims, drafts, paper checks, submissions, and agent runtime records
  as local files.
- **Agent runtime** schedules durable DAG tasks, builds explicit context,
  records attempts/events, isolates coding work, verifies proposed output, and
  requires human acceptance before canonical mutation.
- **Agent backends** execute reviewed tasks through a human handoff, explicit
  argv, installed Codex/Claude Code CLI, or a configured structured API.
- **Model providers** describe how model inference can be supplied by OpenAI
  compatible APIs, local runtimes, routers, or other providers.
- **Skills** describe repeatable research workflows that agents may use under
  human review.

See [docs/architecture.md](docs/architecture.md) for the longer design.

## Examples

- [examples/data-centric-mllm](examples/data-centric-mllm) shows a workspace for
  studying data quality, coverage, and evaluation design for multimodal LLMs.
- [examples/vla-world-model](examples/vla-world-model) shows a workspace for
  vision-language-action and world-model research planning.
- [examples/v1-loop](examples/v1-loop) shows the complete dry-run v1 loop from
  source notes through claim checks, paper checks, and an agent task result.

All examples are intentionally evidence-light. They show structure, not fake
scientific results.

## Development

See [docs/development.md](docs/development.md) for the Conda-first maintainer
workflow and frontend commands.

```bash
conda activate researchinfra
uv pip install --python "$CONDA_PREFIX/bin/python" -e ".[dev,ui]"
npm --prefix web install
python -m pytest
npm --prefix web run test -- --run
```

Common commands are also available through `make`:

```bash
make install-dev
make test
make lint
make format
```

The Python package keeps its core dependencies small; the `ui` extra adds the
local server and watcher:

- `pydantic` for typed schemas and validation.
- `pypdf` for lightweight local PDF text extraction.
- `PyYAML` for human-readable workspace configuration.
- `FastAPI`, `Uvicorn`, and `watchfiles` for the optional local Workbench.
- `pytest` and `ruff` as optional development dependencies.

## Roadmap

- Stronger domain-tuned evidence classification and numeric-unit parsing.
- Additional provider adapters and local command backends where they add real capability.
- Versioned importers for official venue templates and requirement profiles.
- Deeper cross-document reproducibility checks and manuscript-level statistics.

ResearchInfra should grow as a dependable research substrate, not as a monolith.
The v1 goal is a clear foundation for trustworthy ingestion, writing,
experiment tracking, and reviewed agent execution.
