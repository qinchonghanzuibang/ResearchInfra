# Changelog

All notable changes to ResearchInfra will be documented here.

The project follows Conventional Commits and aims to keep schema and workspace
layout changes explicit.

## Unreleased

No unreleased changes yet.

## 0.2.0 - 2026-08-14

- Prevent workspace watcher teardown failures when migration cleanup removes a
  transient file during index fingerprinting.
- Enforce Conventional Commit compatible PR titles so future squash-merge
  subjects remain release-safe.
- Add a typed extension SDK with an independently versioned 1.0 plugin API,
  installed entry-point discovery, compatibility and failure isolation, separate
  non-secret configuration scopes, CLI/Workbench management, and deterministic
  importer/model+embedding/checker/venue reference plugins.
- Add executable OpenAI-compatible, Anthropic, OpenRouter, Ollama, vLLM, and
  LiteLLM adapters with explicit chat, structured output, embeddings, streaming,
  and usage capability metadata.
- Add a local stdio MCP server with stable bounded resources, paginated canonical
  object reads, hybrid search, proposal-only mutations, path/size validation, and
  preserved human approval and experiment-execution boundaries.
- Add ordered workspace schema migration with preview, backup, reports,
  idempotence, newer-version protection, and interrupted-operation recovery.
- Add a read-only workspace doctor, hash-manifested portable backup/restore with
  traversal and secret exclusions, generated large-workspace benchmark harness,
  direct contained project lookup, batched agent-state reads, bounded Evidence Graph
  queries, and scalable collection rendering.
- Add a fully gated GitHub Release workflow with wheel/sdist inspection,
  checksums, and GitHub Release assets; PyPI publication remains unconfigured
  until external Trusted Publishing is available.

- Add a durable research-agent runtime with backward-compatible typed DAG
  tasks, dependency scheduling, bounded provenance-bearing context bundles,
  immutable attempt history, restart reconciliation, cancellation, retries,
  budgets, compact events/SSE, structured handoffs, and metadata-only auditing.
- Add real capability-reporting Codex and Claude Code CLI adapters, explicit
  endpoint-based API/OpenHands/OpenClaw adapters, reviewed argv-only shell
  execution, deterministic test injection, honest readiness, bounded/redacted
  logs and environments, and non-loopback execution denial.
- Add clean-repository Git worktree isolation, deterministic task branches,
  first-class binary-safe patch artifacts, declared verification, stale-hash
  rejection, protected-branch policies, and explicit keep-branch/create-commit/
  non-protected-feature-merge integration.
- Add agent proposal boundaries for Paper Workspace patches, experiment
  launches, and claim candidates; typed agent API and CLI lifecycles; evidence
  graph provenance; and an Agents workbench with Queue, DAG, Task Inspector,
  Live Execution, Patch Review, Approval Inbox, and History.
- Add an evidence-constrained Paper workspace with stable section navigation,
  optimistic file editing, reviewable grounded patches, claim/draft mappings,
  conservative related-work suggestions, citation insertion, and paper-aware
  table and figure occurrences.
- Add consolidated paper checks, fixed-command local LaTeX builds, versioned
  venue profiles, explicit anonymity and lifecycle transitions, fingerprinted
  snapshots, and allowlisted submission packages.
- Add preview-first reviewer-feedback import, canonical concern tracking,
  experiment/claim/section/revision linkages, rebuttal state, camera-ready
  author review, and Paper/Reviews/Submission browser and CLI workflows.
- Add a remote-server-first reproducible experiment layer with secret-free OS
  user profiles, system OpenSSH, remote Slurm, durable manifests, restart-safe
  reconciliation, local/remote Git comparison, remote Conda/GPU provenance,
  bounded logs, and selective metric/artifact synchronization.
- Add backward-compatible rich Run provenance, guarded local debugging,
  JSON/JSONL/CSV/YAML/TensorBoard/W&B/MLflow import, artifact mutation checks,
  explicit run grouping, aggregation and conservative comparisons, coverage
  matrices, durable analyses, cell-level table provenance, reproducible figures,
  and downstream stale-evidence warnings.

- Add the local Workspace Launcher with recent workspaces, create/open/switch
  flows, OS-native preferences, and remote-binding restrictions.
- Add adaptive first-run onboarding and useful empty states without fabricating
  papers, claims, metrics, experiments, or other scientific content.
- Add the preview-first Import Hub and shared CLI/domain service for PDFs,
  Markdown, text, HTML, BibTeX, RIS, CSL/Zotero JSON, arXiv, DOI, and HTTP(S)
  URLs, including deterministic duplicate resolution and metadata correction.
- Add streaming workspace-managed source storage, durable resumable import
  batches, extraction/index integration, metadata-only sources, safe audit
  records, and provenance with external path redaction.
- Add real Chromium Playwright workflows, visual viewport/theme coverage, axe
  accessibility gates, and CI failure artifacts.
- Add the local ResearchInfra Workbench with a FastAPI/Uvicorn backend and a
  bundled React/TypeScript/Vite frontend.
- Add durable exact-quote evidence spans, claim attachment workflows, the
  evidence graph, safe draft editing, explicit paper packaging and agent
  execution confirmations, and metadata-only mutation auditing.
- Add a disposable SQLite/FTS workspace index with external-edit refresh and
  fallback search when FTS5 is unavailable.
- Add Conda-first Python/Node/uv development, frontend and backend tests,
  production asset packaging, and end-to-end wheel/server CI smoke coverage.

## 0.1.0 - 2026-06-19

- Redact provider failure details so upstream responses cannot echo credentials
  into CLI errors.
- Make `init --force` additive, preserve existing workspace configuration, and
  require `--reinitialize --yes` for explicit starter-file resets.
- Report malformed workspace YAML with file paths and repair guidance instead
  of Python tracebacks.
- Harden public-alpha release behavior: validate workspaces before command
  execution, reject empty/path-like CLI inputs, and render validation failures
  without tracebacks.
- Route model-invoking workflows through task defaults, and report placeholder
  providers as non-executable until concrete adapters exist.
- Add module execution support, package build verification, canonical project
  URLs, practical reporting guidance, and copy-safe demo walkthrough wording.
- Initialize the file-first ResearchInfra foundation.
- Add typed schemas for core research objects.
- Add CLI workspace initialization.
- Add placeholder agent backend and model provider interfaces.
- Add workspace-local skill metadata, overrides, and built-in paper reading modes.
- Add saved paper reading notes under `memory/readings/`.
- Add project, experiment, draft, and agent task workflow commands.
- Add model provider registry commands for task defaults and readiness checks.
- Add project-local result, metric, table, figure, and claim evidence registries.
- Add paper initialization, checks, LaTeX build hooks, and submission packaging.
- Add manual and shell-safe agent execution bridge with task result files.
- Add the `examples/v1-loop` dry-run demo workspace.
- Add docs, examples, tests, and open-source project metadata.
