# ResearchInfra Workbench

The Workbench is a local research interface over the same files and Python
services used by the CLI. No API key is needed for workspace creation, import,
extraction, indexing, evidence, projects, or claims.

## Launch and first run

From the `researchinfra` Conda environment, start the launcher or open a known
workspace directly:

```bash
researchinfra ui
researchinfra ui --workspace /path/to/research-workspace
```

Launcher mode accepts an explicitly entered path, validates existing
workspaces, creates new workspaces, remembers the 12 most recent choices in the
operating-system configuration directory, and can remove a recent entry without
deleting its workspace. It never scans the home directory or returns arbitrary
directory listings. **Switch workspace** returns to the launcher.

The launcher and local paths are disabled outside loopback. A remote bind needs
both `--allow-remote` and an explicit `--workspace`; recent paths and workspace
switching are then unavailable.

A new or effectively empty workspace shows adaptive onboarding:

1. Import research material.
2. Inspect extracted text.
3. Save exact evidence.
4. Create a project.
5. Connect evidence to a claim.

The steps derive from canonical workspace state and do not create sample
research. Onboarding can be dismissed and reopened from Settings; that display
preference lives in local application preferences, not scientific records.

## Import Hub

Import follows **Select → Preview → Resolve → Import → Results**.

- **Files and folders:** PDF, Markdown, plain text, HTML, BibTeX, RIS, CSL JSON,
  and common Zotero JSON exports. Drag-and-drop and multiple selection work in
  all supported browsers; folder selection uses `webkitdirectory` as a
  progressive enhancement.
- **Bibliography:** upload an export or paste BibTeX, RIS, CSL JSON, or Zotero
  JSON. Unknown original fields are retained as structured provenance while
  external attachment paths are reduced to basenames. The live Zotero database
  is not read.
- **arXiv:** paste one or more IDs, abstract URLs, or PDF URLs. Metadata comes
  from the official Atom endpoint and a bounded PDF download is selected by
  default; metadata-only import is also supported.
- **DOI:** paste one or more DOI values or URLs. Metadata comes from Crossref.
  DOI-only papers are valid; ResearchInfra does not bypass paywalls or scrape
  publisher login pages.
- **URL:** HTTP and HTTPS only. Embedded credentials, `file://`, malformed URLs,
  unsupported schemes, excessive redirects, and oversized responses are
  rejected.

Preview does not mutate the canonical source registry. It shows normalized
metadata, warnings, attachment availability, duplicate confidence, matching
source, and match reasons. Candidates can be deselected, edited, tagged, linked
to a project, skipped, merged conservatively, or imported separately. Merge
fills missing values and unions tags/provenance; replacing an existing nonempty
field requires explicit field selection.

After commit, per-item states describe copying, registration, extraction,
indexing, completion, warnings, failures, or cancellation—there is no invented
percentage. Results link directly to the source or extracted Library document.
Recent, failed, and interrupted batches remain available for inspection and
retry.

## Durable storage and recovery

Uploads stream into ignored `.researchinfra/import-staging/` files while
SHA-256 and size limits are computed. Successful content is atomically promoted
to `sources/files/<hash-prefix>/<hash>-<sanitized-name>`; identical bytes reuse
the managed file, unrelated collisions never overwrite each other, and partial
files are removed. Imported source files are canonical and are not ignored.

Batch records under `imports/batches/` store safe descriptors, hashes,
identifiers, decisions, status, results, warnings, and retry state. They do not
store contents, credentials, API keys, or full external paths. On restart,
unfinished processing is marked interrupted and can be retried idempotently.
Bibliography input files are preserved with the batch.

Metadata-only imports create inspectable source records without a broken PDF
viewer. Imported attachments use the existing extractor. Source metadata,
provenance, and extracted text enter the disposable SQLite/FTS index after the
batch, so Library and Search update without restarting.

## Evidence workflow and safety

In Library → Documents, select exact extracted text and save it as evidence,
optionally linked to a project. In Projects → Claims, attach the saved span and
run the conservative checker. The quote and stable evidence reference appear
in the Claim–Evidence Workbench and Evidence Graph. Import never asserts that a
paper or claim is scientifically correct.

Drafts use content hashes. If another process changes a draft after it opens,
save returns a conflict instead of overwriting the edit. The normal workspace
API accepts only contained workspace-relative references, resolves symlinks,
and never serves arbitrary local files. Global search uses the disposable
`.researchinfra/cache/index.sqlite3`; deleting it loses no canonical state.

## Semantic evidence and grounded assistance

Search offers Keyword, Semantic, and Hybrid modes with project, source, object,
author, year, and tag filters. When no embedding provider is configured, Hybrid
falls back visibly to Keyword; it never labels lexical results as semantic.
Result cards show exact excerpts, canonical paths, source/document context, and
debuggable ranks.

The Research Assistant retrieves workspace evidence before composing an answer.
Every rendered citation resolves to a retrieved unit, and insufficient evidence
is an explicit answer state. Follow-up questions can reuse prior questions for
retrieval, but chat text is not scientific evidence. A cited source, document,
or saved span can be attached to a selected managed claim as a human-reviewed
relationship.

Projects → Claims provides **Find evidence** suggestions. Supporting,
contradictory, and unclear labels are triage hints only: attachment does not
change the conservative support state. Projects → Paper can extract candidate
claims with exact source spans; the user may edit, reject, or accept each one.
Only acceptance writes a canonical Claim. Library document multi-select builds
an evidence-cited comparison matrix and leaves unavailable cells as
`Insufficient evidence`. Settings reports lexical/semantic readiness and offers
separate rebuild actions without displaying credentials.

## Agent Workspace

Agents is a complete orchestration workbench rather than a chat surface. Queue
shows dependency and readiness state; DAG visualizes task edges and offers a
keyboard-accessible task selector; Approval Inbox collects hash-bound execution,
patch, writing, experiment, and claim gates; History preserves every attempt.

The task composer exposes project, task type, backend, dependencies, bounded
context selection, repository or remote-experiment scope, verification command,
attempt budget, expected output, visible approval defaults, and reusable coding
or repository-analysis templates. Templates only prefill a reviewed task
specification. The inspector
shows the exact context fingerprint and provenance, backend readiness, current
attempt, bounded redacted logs, durable events, verification results, patch
summary/diff, and structured outputs. Live Execution listens to SSE and falls
back to periodic refresh, so reloading the page does not lose the canonical
attempt state.

Start, cancel, retry, accept, reject, request revision, create a handoff, and
specialized paper/experiment/claim actions all call the typed `/api/v1` runtime
routes. No UI action promotes agent output directly: verified generic output
still requires acceptance, coding diffs require a matching reviewed hash,
writing uses the Paper Workspace patch service, experiments use the existing
experiment tracker, and accepted claim candidates begin as hypotheses. Agent
mutations and execution are disabled for non-loopback bindings.

## Experiment workbench

Projects → Experiments is organized into overview, runs, launch, import,
compare, analysis, and coverage views. The run table exposes status, backend,
seed, Git commit/dirty state, host/GPU, duration, and current metrics. The run
inspector exposes command, config, environment, scheduler/lineage, bounded logs,
metric series, and local or remote artifact state.

Remote launch is the primary path. Create a secret-free SSH or Slurm profile in
Settings, test it, inspect local/remote Git and the remote Conda environment,
then explicitly confirm the reviewed argv and target. Refreshing status, logs,
metrics, or artifacts is always explicit; selected artifacts up to 100 MiB can
be materialized locally, while checkpoints remain remote by default. A local
debug launch has the same explicit confirmation and project path containment.

Analysis and Coverage expose exact selected runs, aggregation sample sizes,
comparison assumptions, missing baseline/ablation runs, incomplete seeds, and
failures. Results generates provenance-bearing tables and figures. Stale
callouts appear in Experiments, Results, Claims, and Paper when source evidence
changes; no draft number is updated automatically.

## Paper, reviews, and submission

Projects → Paper provides section navigation, a safe editor and preview,
reviewable grounded patches, claim verification, citation insertion,
provenance-bearing table/figure insertion, and consolidated checks. Projects →
Reviews previews untrusted manual feedback before accepted concerns become
canonical, then links concerns to sections, claims, experiments, evidence,
plans, and responses. Projects → Submission manages explicit identity/phase
transitions, builds, fingerprinted snapshots, revision history, and allowlisted
packages. See the [paper workspace guide](paper-workspace.md).
