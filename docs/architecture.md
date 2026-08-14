# Architecture

ResearchInfra is organized around durable local files and small Python
interfaces. The optional local Workbench is another interface over those same
services; the project still avoids cloud accounts, hosted collaboration,
authentication, and provider-specific assumptions.

## Layers

1. **Workspace files** hold the canonical state. Markdown, YAML, JSON, LaTeX,
   and BibTeX are preferred because humans and agents can inspect them directly.
2. **Schemas** define the typed contract for research objects. Pydantic models
   validate object shape before data is written to disk or passed to adapters.
3. **Workspace services** create and inspect local directory layouts, registries,
   and project-local artifacts.
4. **Registries** collect source-grounded and run-grounded state into durable
   YAML/Markdown files for results, tables, figures, claims, paper checks, and
   submissions.
5. **The agent runtime** owns durable task DAGs, context snapshots, attempts,
   events, scheduling, cancellation, retries, verification, approvals, patch
   review, and structured handoffs. It composes existing project, experiment,
   paper, claim, and evidence services instead of creating parallel sources of
   truth.
6. **Agent backends** expose capabilities and execute a bounded request. Manual,
   explicit-argv shell, installed Codex/Claude Code CLIs, and configured API,
   OpenHands, or OpenClaw endpoints share the same attempt contract.
7. **Model providers** route inference to provider adapters such as
   OpenAI-compatible APIs, LiteLLM, Ollama, Anthropic, OpenRouter, and vLLM.
8. **Skills** package reusable research workflows as local YAML metadata plus
   Markdown prompt templates that can be overridden per workspace.
9. **Application services** under `researchinfra.application` compose the
   existing domain registries for both browser queries and safe mutations.
10. **The versioned FastAPI layer** under `researchinfra.web` exposes those
   services to the bundled React application. It accepts only a validated
   workspace root and workspace-relative file references.
11. **The SQLite indexes** under `.researchinfra/cache/` are derived from canonical
    files, disposable, and rebuilt at startup or after external file changes.
    Retrieval units keep object, project, source, document, chunk, offset, and
    relative-path provenance. FTS5 provides lexical ranking; provider-scoped
    embeddings add semantic ranking; hybrid search uses Reciprocal Rank Fusion
    rather than mixing incomparable raw scores.
12. **Application preferences** use `platformdirs` for launcher recents and
    onboarding display state. They are local product preferences, not research
    evidence and not repository files.
13. **Import services** own analysis, normalization, duplicate decisions,
    streaming storage, durable work state, extraction, and index refresh. Both
    CLI and HTTP adapters invoke this layer directly.
14. **Experiment tracking** writes an atomic run registry plus per-run YAML,
    logs, config snapshots, metrics, artifact manifests, run groups, and
    analyses. Tables and figures depend on analysis fingerprints, so derived
    outputs can be checked for staleness.
15. **Execution backends** share one run/provenance contract. Local execution
    is a guarded debugging backend. The remote-first backend sends bounded JSON
    through the system OpenSSH client; a fixed remote agent invokes direct
    processes or Slurm with argv, writes a manifest, and returns structured
    status. SSH credentials remain in OpenSSH/agent/keychain state.
16. **The paper workspace** keeps Markdown, LaTeX, BibTeX, and `paper.yaml`
    canonical while recording section identities, evidence-constrained patch
    proposals, claim/draft mappings, citations, asset occurrences, reviews,
    revisions, checks, builds, and submission snapshots in project-local files.
    Generated packages are strict allowlists of fingerprinted source material;
    they never become an alternate source of truth.

## Workbench data flow

The browser calls `/api/v1`; routes validate typed Pydantic requests and invoke
application/domain services. Those services validate models and atomically
replace canonical YAML, Markdown, LaTeX, or BibTeX files. A metadata-only audit
record captures the operation and content hashes. The watcher then refreshes
the SQLite/FTS index. Deleting the index loses no research state.

Editable draft endpoints allow only approved workspace-relative suffixes,
resolve symlinks before access, and compare a SHA-256 content hash before save.
An external edit therefore returns HTTP 409 instead of being overwritten.
Saved document selections are exact-quote records in `memory/evidence/`; claim
links reference their stable IDs and never become “supported” merely by being
attached.

The Semantic Evidence Engine rebuilds `.researchinfra/cache/retrieval.sqlite3`
from canonical sources, document chunks, evidence, research cards, projects,
claims, drafts, and textual result artifacts. Embedding rows include provider,
model, dimensions, content hash, and timestamp. Missing or stale embeddings
never disable keyword search. Assistant generation receives retrieved units,
must return structured citation IDs, and is rejected if it cites an ID outside
    that retrieval context. Conversation context helps retrieval but is never
    treated as evidence.

Paper mutations use the same containment, symlink, optimistic-hash, and atomic
replace boundaries as draft editing. Assisted writing returns a bounded patch
whose grounding IDs must already exist in the workspace; only an explicit
accept action changes prose. Missing, ambiguous, numeric, or stale evidence is
preserved as a visible verification state. Citation, table, and figure
occurrences point back to canonical sources or experiment artifacts.

Reviewer text is previewed as untrusted input before selected concerns become
canonical. Concerns can link to sections, claims, experiments, and accepted
revisions. Submission phase changes are explicit state transitions. Snapshots
fingerprint the reviewed boundary and Git commit, while packaging applies a
fixed allowlist and excludes credentials, caches, repository internals, and
unsafe paths. LaTeX builds use fixed argv and are disabled by the API on remote
bindings.

Agent routes and CLI commands invoke the same `AgentRuntimeService`. The
runtime selects exact canonical objects and workspace-relative files into a
fingerprinted context bundle, then creates a new attempt. Coding attempts run
on deterministic branches in operating-system temporary Git worktrees;
non-coding attempts use the project directory. Backend output is recorded as a
proposal, declared verification produces a separate report, and consequential
patch, paper, experiment, or claim mutations require a payload-hash-bound human
decision. SSE is a view over durable JSONL events, not the source of execution
state. Restart reconciliation marks uncertain attempts interrupted and blocks
the task for inspection.

## Import data flow

The launcher selects one validated workspace for the application facade. A
multipart upload is streamed into `.researchinfra/import-staging/<batch-id>/`
while enforcing item, file, batch, and remote limits and computing SHA-256.
Bibliographic inputs are parsed into typed candidates; arXiv and DOI use
structured endpoints. Analyze writes an `imports/batches/<batch-id>.yaml`
preview but does not register a source.

At commit, the single in-process worker frequently persists item state. It
atomically promotes attachments into content-addressed `sources/files/`, writes
the canonical source registry and safe audit metadata, extracts supported
documents, and performs one derived-index refresh after batch work. A restart
marks nonterminal work interrupted. Retry reuses recorded source IDs and file
hashes, so completed registration and copying are idempotent.

Duplicate detection is deterministic: identical SHA-256, normalized DOI, and
normalized arXiv IDs are high-confidence; normalized title with compatible year
and overlapping authors is only a possible match. The user chooses skip,
conservative merge, or distinct import. Raw bibliographic fields are retained,
but host-specific absolute attachment paths are redacted before persistence.

## Design Boundaries

ResearchInfra tracks research state. It does not claim scientific conclusions,
invent missing results, or run provider-specific automation without an adapter.
Claims should be tied to evidence links, and agent tasks should keep human
approval explicit.

The HTTP process binds to loopback by default. There is no authentication layer,
so remote binding requires the explicit CLI guard and an explicit workspace.
Launcher mode, switching, recents, and local path responses are disabled for
remote binding. Normal API responses use workspace-relative paths, redact
provider details, and never return credential values.

Execution and remote-profile routes are disabled on non-loopback bindings.
Launch, cancellation, and artifact materialization require explicit
confirmation; project paths are resolved against approved roots including
symlinks; environment secrets and Git remote credentials are redacted; log
reads and remote transfers are bounded. Git capture is read-only and never
commits, pushes, or synchronizes source.

Agent execution is deliberately bounded. Shell tasks execute only reviewed
`safe_commands` as explicit argv and never through a shell. Installed Codex and
Claude Code CLIs run only when enabled; API-style backends require an explicit
endpoint and store only credential environment-variable names. Coding changes
remain isolated until diff review. Agent-reported completion never becomes
verified evidence, accepted prose, a launched experiment, a canonical claim,
or integrated code without the corresponding service boundary and approval.
Unsafe paths, refs, dependency cycles, stale hashes, cross-task approvals,
secret-like context, and non-loopback execution are rejected.

## Extension platform and MCP boundary

Installed Python distributions extend the product through the independently
versioned `researchinfra.plugins` entry-point API. Importers, model/embedding
providers, agent and experiment backends, venue packs, checkers, and skill packs
declare a manifest, typed configuration schema, compatibility range, and honest
capabilities. Loading is isolated per entry point. Enable switches and user settings
stay in OS preferences; ordinary workspace settings may use
`.researchinfra/extensions.yaml`; credential values remain in environment/external
credential systems. Workspace-local Python is never imported automatically.

The stdio MCP adapter is another application-service client, not an alternate data
layer. Reads are object-scoped and bounded. Scientifically consequential writes create
reviewable tasks or patches and retain the core claim, paper, agent, experiment, path,
and remote-execution approval gates. See [Extensions](extensions.md) and [MCP](mcp.md).
