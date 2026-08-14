# CLI

The CLI entry point is `researchinfra`.

## Help

```bash
researchinfra --help
```

## Initialize Workspace

```bash
researchinfra init my-research
```

Options:

- `--name <name>` sets the workspace display name.
- `--force` adds only missing starter files and directories. It preserves the
  existing workspace config, model defaults, backend config, and user-edited
  files.
- `--reinitialize --yes` explicitly replaces generated configuration and
  starter files while retaining research artifacts. Use it only after reviewing
  the files that will be reset.

The command writes `.researchinfra/workspace.yaml`, starter directory guides,
built-in skill metadata, venue templates, and disabled backend configuration when they
are missing.

## Workbench

Open the local Workspace Launcher, or launch a validated workspace directly:

```bash
researchinfra ui
researchinfra ui --workspace /tmp/ri-demo
```

The default loopback server supports launcher recents and switching. A
non-loopback `--host` requires both `--allow-remote` and `--workspace`, and
disables launcher paths and switching.

## Reproducible runs and results

Local execution is an explicit debugging action and uses argv after `--`:

```bash
researchinfra run start --workspace /tmp/ri-demo --project project-demo \
  --experiment experiment-demo --cwd . --run-id run-debug --wait --yes -- \
  python train.py --seed 1
researchinfra run status run-debug --workspace /tmp/ri-demo --project project-demo
researchinfra run logs run-debug --workspace /tmp/ri-demo --project project-demo
researchinfra run import metrics.jsonl --run-id run-imported \
  --workspace /tmp/ri-demo --project project-demo --experiment experiment-demo --yes
researchinfra run compare run-debug run-imported --workspace /tmp/ri-demo --project project-demo
researchinfra result analyze --workspace /tmp/ri-demo --project project-demo \
  --id analysis-score --title "Seed scores" --metric score --run run-debug
researchinfra result table --workspace /tmp/ri-demo --project project-demo \
  --analysis analysis-score --id table-score --title "Seed scores"
researchinfra result figure --workspace /tmp/ri-demo --project project-demo \
  --analysis analysis-score --id figure-score --title "Seed scores" --type errorbar
```

Run launch records Git, configuration, Conda/Python/hardware provenance, stdout,
stderr, metrics, and artifacts. JSON, JSONL, CSV, YAML, TensorBoard, W&B, and
MLflow adapters are also available through the typed API and Workbench; remote
services are optional and credentials are never stored in workspace records.

## Remote execution

Profiles are OS-user preferences. Prefer an SSH config alias so ProxyJump,
agents, keychains, and hardware keys continue to work:

```bash
researchinfra remote profile-add --id lab --name "GPU lab" --host gpu-lab \
  --scheduler slurm --repository-root /home/me/project \
  --conda-environment project-exp --partition gpu --gres gpu:a100:1
researchinfra remote test lab --workspace /tmp/ri-demo
researchinfra remote inspect lab --workspace /tmp/ri-demo --project project-demo
researchinfra remote submit --profile lab --workspace /tmp/ri-demo \
  --project project-demo --experiment experiment-demo --run-id run-a100 --yes -- \
  python train.py --seed 1
researchinfra remote status run-a100 --workspace /tmp/ri-demo --project project-demo
researchinfra remote logs run-a100 --workspace /tmp/ri-demo --project project-demo
researchinfra remote artifacts run-a100 --workspace /tmp/ri-demo --project project-demo
researchinfra remote fetch run-a100 artifact-run-a100-remote-0001 \
  --workspace /tmp/ri-demo --project project-demo --yes
```

`remote status` is restart-safe. Slurm commands run on the login node over SSH,
not on the local workstation. ResearchInfra never synchronizes Git or downloads
all checkpoints automatically; metric refresh and artifact fetch name the exact
remote path or artifact.

## Imports

Import commands share the preview, duplicate, storage, extraction, batch, and
indexing services used by the Workbench. Without `--yes`, they print a preview
and do not commit canonical sources. `--dry-run` is an explicit preview alias;
`--json` returns the typed batch record.

```bash
researchinfra import files paper.pdf notes.md --workspace /tmp/ri-demo --dry-run
researchinfra import bibliography zotero.json --workspace /tmp/ri-demo --yes
researchinfra import arxiv 2401.01234 2402.05678v2 \
  --workspace /tmp/ri-demo --metadata-only --yes
researchinfra import doi 10.1000/example --workspace /tmp/ri-demo --yes
researchinfra import url https://example.org/paper \
  --workspace /tmp/ri-demo --yes
researchinfra import status --workspace /tmp/ri-demo
researchinfra import status import-... --workspace /tmp/ri-demo --json
researchinfra import retry import-... --workspace /tmp/ri-demo --yes
researchinfra import retry import-... --candidate candidate-... \
  --workspace /tmp/ri-demo --yes
```

File import accepts PDF, Markdown, text, HTML, BibTeX, RIS, CSL JSON, and common
Zotero JSON exports. arXiv downloads a bounded PDF unless `--metadata-only` is
passed. DOI is metadata-only by default; `--download-pdf` permits a legitimate
open PDF link supplied by structured metadata. URL is metadata-only unless
`--download` is passed. The CLI never bypasses publisher access controls.

Batch YAML is written under `imports/batches/`; managed files are copied under
`sources/files/`. Retry is restart-safe and does not duplicate completed source
registration.

## Sources

Add a URL or local file:

```bash
researchinfra source add https://arxiv.org/abs/1234.5678 \
  --workspace /tmp/ri-demo \
  --type paper \
  --title "Demo Paper" \
  --tags demo,arxiv
```

List and inspect sources:

```bash
researchinfra source list --workspace /tmp/ri-demo
researchinfra source show src-... --workspace /tmp/ri-demo
```

Source records are stored in `.researchinfra/sources.yaml`.

Enrich a source with lightweight metadata when a local enricher is available:

```bash
researchinfra source enrich src-... --workspace /tmp/ri-demo
```

For arXiv URLs, enrichment can add an arXiv external id and PDF URL without
downloading the PDF. If the arXiv API is reachable, it may also add title,
authors, abstract, and published date.

Extract source content into a local document record:

```bash
researchinfra source extract src-... --workspace /tmp/ri-demo
researchinfra source extract src-... --workspace /tmp/ri-demo --force
```

Extraction stores text and YAML metadata under `memory/documents/`.

## Documents

List extracted documents:

```bash
researchinfra document list --workspace /tmp/ri-demo
```

Show document text or a specific section:

```bash
researchinfra document show doc-... --workspace /tmp/ri-demo
researchinfra document show doc-... --workspace /tmp/ri-demo --section page-1
```

Inspect chunks:

```bash
researchinfra document chunks doc-... --workspace /tmp/ri-demo --limit 5
```

## Retrieval and grounded questions

The CLI uses the same disposable retrieval service as the Workbench:

```bash
researchinfra search "robustness evidence" --workspace /tmp/ri-demo --mode hybrid
researchinfra search "dataset" --workspace /tmp/ri-demo --mode keyword --tag benchmark --json
researchinfra semantic-index status --workspace /tmp/ri-demo
researchinfra semantic-index rebuild --workspace /tmp/ri-demo --lexical-only
researchinfra semantic-index rebuild --workspace /tmp/ri-demo
researchinfra ask "What evidence supports the thesis?" \
  --workspace /tmp/ri-demo --project project-demo --mode hybrid
```

Keyword search requires no model. Semantic rebuild requires a configured
embedding default; OpenAI-compatible and Ollama embedding endpoints are
supported. `ask` validates citations against retrieved workspace units and
reports insufficient evidence instead of silently using outside facts.

## Feeds

Add an arXiv feed:

```bash
researchinfra feed add \
  --workspace /tmp/ri-demo \
  --type arxiv \
  --name "MLLM papers" \
  --query 'cat:cs.CV AND "multimodal"'
```

Add an RSS feed:

```bash
researchinfra feed add \
  --workspace /tmp/ri-demo \
  --type rss \
  --name "Lab blog" \
  --url https://example.com/feed.xml
```

List and sync feeds:

```bash
researchinfra feed list --workspace /tmp/ri-demo
researchinfra feed sync --workspace /tmp/ri-demo --limit 5
researchinfra feed sync --workspace /tmp/ri-demo --feed feed-... --limit 5
```

Feed records are stored in `.researchinfra/feeds.yaml`.

## Inbox

Review discovered items before promoting them into the main source registry:

```bash
researchinfra inbox list --workspace /tmp/ri-demo
researchinfra inbox list --workspace /tmp/ri-demo --status new
researchinfra inbox show inbox-... --workspace /tmp/ri-demo
researchinfra inbox promote inbox-... --workspace /tmp/ri-demo
researchinfra inbox skip inbox-... --workspace /tmp/ri-demo
```

Inbox records are stored in `.researchinfra/inbox.yaml`. Promotion creates a
normal Source record; skipping keeps the item in the inbox with status
`skipped`.

## Skills

List reusable skills:

```bash
researchinfra skill list --workspace /tmp/ri-demo
researchinfra skill list --workspace /tmp/ri-demo --category reading
researchinfra skill show paper_card --workspace /tmp/ri-demo
researchinfra skill create my_reader --workspace /tmp/ri-demo --category reading
```

Dry-run a skill to inspect the prompt without calling a model:

```bash
researchinfra skill run paper_card \
  --workspace /tmp/ri-demo \
  --input src-... \
  --dry-run
```

Running without `--dry-run` uses the workspace default selected for the skill's task
tier. OpenAI-compatible, Anthropic, OpenRouter, Ollama, vLLM-compatible, and LiteLLM
adapters execute their documented protocols. Configure the selected provider through
ordinary workspace settings and environment credentials; ResearchInfra never silently
falls back to a different provider.

## Reading

Render or save reading notes for a paper source:

```bash
researchinfra paper read src-... --workspace /tmp/ri-demo --mode skim --dry-run
researchinfra paper read src-... --workspace /tmp/ri-demo --mode deep
```

Available modes are `skim`, `deep`, `idea`, `reviewer`, `reproduce`, and
`related_work`. Saved notes live under `memory/readings/<reading-id>/notes.md`
with sibling `metadata.yaml`. If no provider is configured, ResearchInfra saves
an explicit prompt-only artifact rather than inventing a reading.

## Models

List workspace providers and set task-specific defaults:

```bash
researchinfra model list --workspace /tmp/ri-demo
researchinfra model set-default \
  --workspace /tmp/ri-demo \
  --task reading \
  --provider openai-compatible \
  --model gpt-4o-mini
researchinfra model test --workspace /tmp/ri-demo --task reading
researchinfra model check --workspace /tmp/ri-demo
```

`model test` performs a local readiness check and prints setup instructions when
a provider is missing, uninstalled, or unconfigured. It never prints API key
values. Supported provider kinds are `openai-compatible`, `litellm`, `ollama`,
`anthropic`, `openrouter`, and `vllm`.

Model defaults are used by `skill run`, `paper read`, Paper Card creation, Idea Card
generation, assisted reasoning/writing, and semantic embeddings. `can_execute: true`
means the selected adapter has its required local configuration; it is not a network
availability guarantee.

OpenAI-compatible runtime calls use:

- `OPENAI_API_KEY`
- `OPENAI_BASE_URL` optional
- `OPENAI_MODEL` optional

## Extensions and operations

```bash
researchinfra plugin list --workspace /tmp/ri-demo
researchinfra plugin show reference-importer --workspace /tmp/ri-demo
researchinfra plugin enable reference-importer --workspace /tmp/ri-demo
researchinfra plugin configure reference-importer --workspace /tmp/ri-demo \
  --workspace-json '{"mode":"preview"}'
researchinfra plugin test reference-importer --workspace /tmp/ri-demo
researchinfra plugin doctor --workspace /tmp/ri-demo
researchinfra doctor --workspace /tmp/ri-demo
researchinfra migrate --workspace /tmp/ri-demo --preview
researchinfra backup --workspace /tmp/ri-demo --output /tmp/ri-demo.zip
researchinfra restore /tmp/ri-demo.zip --destination /tmp/ri-restored --preview
researchinfra mcp --workspace /tmp/ri-demo
```

Plugins are installed trusted Python packages; the CLI never imports arbitrary Python
found in a workspace. Configuration stores ordinary values separately from secret
environment-variable references. Migration, restore, and consequential MCP operations
retain explicit preview or approval boundaries.

## Cards

Create a Paper Card:

```bash
researchinfra paper create-card src-... --workspace /tmp/ri-demo
researchinfra paper create-card src-... --workspace /tmp/ri-demo --use-content --dry-run
```

Generate an Idea Card from a Paper Card:

```bash
researchinfra idea generate --workspace /tmp/ri-demo --from-paper paper-...
```

Cards are Markdown files with YAML front matter plus sibling YAML metadata
files. Paper Cards live under `memory/papers/`; Idea Cards live under
`memory/ideas/`.

## Projects

Create a project from existing artifacts or a manual name:

```bash
researchinfra project create \
  --workspace /tmp/ri-demo \
  --name "Grounded Evaluation Study" \
  --from-idea idea-... \
  --from-paper paper-... \
  --from-reading reading-...
```

Inspect and link project context:

```bash
researchinfra project list --workspace /tmp/ri-demo
researchinfra project show project-grounded-evaluation-study --workspace /tmp/ri-demo
researchinfra project status project-grounded-evaluation-study --workspace /tmp/ri-demo
researchinfra project add-paper project-grounded-evaluation-study paper-... --workspace /tmp/ri-demo
researchinfra project add-reading project-grounded-evaluation-study reading-... --workspace /tmp/ri-demo
```

Projects live under `projects/<project-slug>/` with `project.yaml`, `README.md`,
`context/`, `experiments/`, `results/`, `tables/`, `figures/`, `claims/`,
`draft/`, `paper/`, `submissions/`, `agents/`, and `reviews/`.

## Experiments

Dry-run the skill-driven experiment prompt or write local planning artifacts:

```bash
researchinfra experiment plan \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --dry-run
researchinfra experiment plan \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo
researchinfra experiment list \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo
```

Planning writes `experiment_plan.md`, `baseline_registry.yaml`,
`ablation_matrix.yaml`, `run_registry.yaml`, and `claim_evidence.yaml` under the
project's `experiments/` directory. Add explicit, user-provided run metrics:

```bash
researchinfra experiment add-run \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --experiment experiment-grounded-evaluation-study-001 \
  --metric accuracy=0.5
```

ResearchInfra does not invent baselines, datasets, metrics, or results.

## Results, Tables, And Figures

Refresh and summarize run-grounded result registries:

```bash
researchinfra result list \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo
researchinfra result summarize \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo
```

Create a Markdown/YAML table from recorded runs:

```bash
researchinfra table create \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --from-runs
```

Create a figure registry placeholder linked to available run IDs:

```bash
researchinfra figure create \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --title "Evidence Flow"
```

These commands write under `projects/<project-slug>/results/`, `tables/`, and
`figures/`. Tables only use values already present in run records; the legacy
figure record created by this command does not generate a plot or visual claim.

For a generated figure, first create a durable analysis and then render a
provenance-bearing Matplotlib artifact:

```bash
researchinfra result analyze \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --id analysis-accuracy \
  --title "Accuracy analysis" \
  --metric accuracy \
  --run run-0001
researchinfra result figure \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --analysis analysis-accuracy \
  --id figure-accuracy \
  --title "Accuracy" \
  --type errorbar
```

The legacy `researchinfra figure create` path remains a placeholder for a
researcher-supplied visual; `researchinfra result figure` generates the plot
from canonical run-backed analysis data.

## Claims

List and check project claims:

```bash
researchinfra claim list \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo
researchinfra claim check \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --draft projects/grounded-evaluation-study/draft/outline.md \
  --dry-run
```

Without `--dry-run`, claim checks write `claims/claim_report.md` and
`claims/claim_evidence.yaml`, plus a project experiment evidence map. The check
warns about unsupported claims, comparison overclaims, missing baselines,
missing OOD/ablation evidence, and result claims without run IDs.

## Drafts

Render or write evidence-gated draft scaffolds:

```bash
researchinfra draft outline \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --venue acl \
  --dry-run
researchinfra draft section \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --section limitations
```

Draft outputs live under `projects/<project-slug>/draft/` and include warnings
for missing evidence and missing experiments.

## Paper And Submission

Initialize, check, build, and package project-local paper files:

```bash
researchinfra paper init \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --venue arxiv
researchinfra paper check \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --venue arxiv
researchinfra paper build \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --venue arxiv
researchinfra paper package \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --venue arxiv \
  --arxiv
researchinfra paper snapshot \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --phase anonymous_submission \
  --yes
researchinfra submission check \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo
researchinfra submission package \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --phase camera_ready \
  --yes
researchinfra review import \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --reviewer "Reviewer 1" \
  --file projects/grounded-evaluation-study/reviews/reviewer-1.md
researchinfra review status \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo
```

Supported placeholders are `acl`, `iclr`, `neurips`, `icml`, and `arxiv`.
Checks look for missing sections, missing citations, broken references, missing
results, unsupported claims, anonymous/camera-ready metadata issues, and local
LaTeX tools. Build fails gracefully with setup instructions if `latexmk` or
`pdflatex` is unavailable. Snapshot and package creation require explicit
confirmation. Review import previews untrusted text by default; `--accept-all`
makes all previewed concerns canonical only after inspection. See the
[paper workspace guide](paper-workspace.md) for lifecycle and security details.

## Agent Tasks

Create a durable, human-gated task directly from the CLI:

```bash
researchinfra agent create \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --type coding \
  --title "Implement the reviewed parser" \
  --backend codex \
  --repository repositories/study \
  --depends-on task-literature-0001 \
  --context-file projects/project-grounded-evaluation-study/project.yaml \
  --verify "python -m pytest tests/test_parser.py"
researchinfra agent list \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo
researchinfra agent show TASK_ID \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo
researchinfra agent run TASK_ID \
  --project project-grounded-evaluation-study \
  --workspace /tmp/ri-demo \
  --backend codex \
  --yes
researchinfra agent logs ATTEMPT_ID \
  --project project-grounded-evaluation-study --workspace /tmp/ri-demo
researchinfra agent diff PATCH_ID \
  --project project-grounded-evaluation-study --workspace /tmp/ri-demo
researchinfra agent verify TASK_ID \
  --project project-grounded-evaluation-study --workspace /tmp/ri-demo
researchinfra agent approve APPROVAL_ID \
  --project project-grounded-evaluation-study --workspace /tmp/ri-demo \
  --hash SHA256 --yes
researchinfra agent retry TASK_ID \
  --project project-grounded-evaluation-study --workspace /tmp/ri-demo --yes
researchinfra agent cancel TASK_ID \
  --project project-grounded-evaluation-study --workspace /tmp/ri-demo
```

`agent plan --goal ... --file plan.yaml` validates and prints a proposed DAG
without creating or launching tasks. `agent backend list` and `agent backend
test BACKEND` report executable, configuration, version, and declared
capabilities. Installed and enabled Codex/Claude Code CLIs execute through real
adapters; OpenHands, OpenClaw, and generic API backends require an explicit
supported endpoint. Credentials remain owned by the CLI or named environment
variables and are never printed or persisted.

Task, attempt, context, event, log, patch, verification, approval, and handoff
records live under `projects/<project-slug>/agents/`. The shell backend executes
only task-declared commands as explicit argv after approval; no shell is
invoked. Agent output remains proposed until declared verification and human
acceptance. Coding patches stay on isolated task branches until their exact
diff hash is accepted. The legacy `agent task create/list/show` and manual
dry-run form remain available for existing scripts. See the
[agent runtime guide](agents.md) for the complete lifecycle and trust model.
