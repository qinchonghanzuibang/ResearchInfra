# Research Agent Runtime

ResearchInfra provides a durable, local-first orchestration layer for bounded
research tasks. It is agent-agnostic, but it is no longer only an adapter
scaffold: the runtime schedules dependency-aware tasks, creates immutable
context bundles, records attempts and events, invokes configured backends,
verifies outputs, and places consequential changes behind human approval.

An agent reporting success, verification passing, and a researcher accepting
the result are three different states. ResearchInfra never collapses them into
one “completed” flag.

## Runtime records

Each project stores inspectable records under `projects/<slug>/agents/`:

```text
agents/
  tasks/          Task specifications and current state
  attempts/       One immutable-history record per execution attempt
  contexts/       Bounded context bundles with hashes and provenance
  events/         Compact JSONL execution/event streams
  logs/           Bounded, redacted stdout/stderr
  patches/        Coding patch metadata and Git diffs
  verification/   Typed verification reports
  approvals/      Hash-bound approval decisions
  handoffs/       Structured task-to-task handoffs
```

Temporary Git worktrees live in the operating-system temporary directory, not
inside the research workspace or source repository. They are execution state,
not research evidence.

## Task lifecycle and scheduling

`AgentTask` supports parent/child links, dependencies, priority, owner, backend,
model, capability requirements, context selection, repository scope, expected
outputs, constraints, explicit-argv/worktree execution policy, verification,
output integration policy, retry policy,
approval policy, timeout, attempt/token/cost budgets, and structured inputs.
Legacy task YAML remains valid through additive defaults.

Common states are:

```text
queued → blocked | waiting_for_human | ready
ready → running → waiting_for_agent → verifying
verifying → failed | needs_review
needs_review → completed | retry | cancelled
```

The scheduler rejects cycles. A dependency becomes satisfied only when its task
is human-accepted as `completed`; an agent claim or passing verification alone
does not unblock downstream work. Manual dependency overrides require an
explicit confirmation and remain visible in task history.

Retries create a new attempt and retain every earlier context fingerprint,
prompt fingerprint, log, output, verification result, and failure. After an
uncertain process restart, the runtime marks the attempt `interrupted` and the
task `blocked` for inspection instead of guessing that work completed.

## Explicit context bundles

A task selects context rather than receiving the entire workspace. Selection
may include the project summary, managed claims/evidence, runs, paper sections,
review concerns, prior task summaries, explicit object IDs, and explicit
workspace-relative files. The resulting bundle records:

- exact included object IDs and file paths;
- canonical provenance for every item;
- SHA-256 for each file and the whole bundle;
- bounded excerpts and truncation state;
- secret-like value redactions.

Absolute paths, traversal, symlink escapes, missing object IDs, and secret-like
filenames are rejected. Conversation transcripts are not included by default.
Literature/analysis tasks may explicitly request a bounded keyword retrieval or
grounded-assistant proposal through structured inputs; those use the existing
Semantic Evidence Engine, retain unit IDs and navigation provenance, and remain
noncanonical context.

The task composer also offers reusable `implement-feature`, `fix-bug`,
`reproduce-issue`, `add-experiment`, `refactor`, `write-tests`, and
`analyze-repository` templates. Templates populate a proposal specification;
they never launch work or weaken the normal gates.

## Backends and readiness

Backend readiness is capability-based and honest:

| Backend | Execution contract |
| --- | --- |
| `manual` | Always available; renders a reviewed handoff and claims no external execution. |
| `shell` | Runs only task-declared argv after approval; never invokes a shell. |
| `codex` | Real Codex CLI integration when installed and enabled; runs `codex exec` in the task worktree/project directory with workspace-write sandboxing, JSON events, and explicit argv. |
| `claude-code` | Real Claude Code print/stream integration when the CLI is installed and the backend is enabled. |
| `api` | Sends a bounded structured JSON request to an explicitly configured endpoint. |
| `openhands` | Uses the structured API contract only when a supported endpoint is configured. |
| `openclaw` | Uses the same explicit endpoint boundary; otherwise reports unavailable. |

The deterministic `fake` backend is injected only by tests and dogfood runs; it
cannot be selected from ordinary workspace configuration.

Enable installed command backends in `.researchinfra/workspace.yaml`:

```yaml
agent_backends:
  - id: codex
    backend: codex
    enabled: true
  - id: claude
    backend: claude-code
    enabled: false
  - id: openhands
    backend: openhands
    endpoint: https://agents.example.org/v1/tasks
    token_environment_variable: OPENHANDS_API_TOKEN
    enabled: false
```

Only the environment-variable *name* is stored. API tokens, CLI credentials,
SSH keys, and raw environment dumps never belong in workspace files. CLI
authentication remains owned by the installed tool.

## CLI workflow

Create a durable task without writing YAML:

```bash
researchinfra agent create \
  --project project-study \
  --workspace /path/to/workspace \
  --type coding \
  --title "Implement the reviewed parser" \
  --backend codex \
  --repository repositories/study \
  --depends-on task-literature-0001 \
  --context-file projects/study/project.yaml \
  --verify "python -m pytest tests/test_parser.py"
```

Inspect and operate the task:

```bash
researchinfra agent list --project project-study --workspace /path/to/workspace
researchinfra agent show TASK_ID --project project-study --workspace /path/to/workspace
researchinfra agent run TASK_ID --project project-study --workspace /path/to/workspace \
  --backend codex --yes
researchinfra agent logs ATTEMPT_ID --project project-study --workspace /path/to/workspace
researchinfra agent verify TASK_ID --project project-study --workspace /path/to/workspace
researchinfra agent diff PATCH_ID --project project-study --workspace /path/to/workspace
researchinfra agent approve APPROVAL_ID --project project-study \
  --workspace /path/to/workspace --hash SHA256 --yes
researchinfra agent retry TASK_ID --project project-study --workspace /path/to/workspace --yes
researchinfra agent cancel TASK_ID --project project-study --workspace /path/to/workspace
researchinfra agent backend list --workspace /path/to/workspace
researchinfra agent backend test codex --workspace /path/to/workspace
```

`agent plan --goal ... --file plan.yaml` validates and prints a proposed DAG.
It does not create or launch tasks. The legacy `agent task create/list/show` and
manual dry-run bridge remain available for existing workspaces.

## Coding tasks and patch acceptance

Coding tasks require a clean, workspace-contained Git repository scope. Each
attempt receives a deterministic `researchinfra/task-<task-id>-a<number>` branch
in an isolated worktree. The runtime captures a first-class patch containing
the base SHA, branch, changed files, additions/deletions, binary-safe diff,
diff hash, attempt, and verification link.

The source worktree is not modified while the agent runs. Accept, reject, and
request-revision are explicit actions. Acceptance recomputes the diff and hash;
if any byte changed after review, the patch becomes `stale` and the mutation is
refused. Integration policy can keep the branch, create a commit on it, or merge
into an explicitly named non-protected feature branch. The generic runtime
never pushes or merges to `main`/`master` and does not assume GitHub exists.

## Research-output boundaries

- Writing agents can propose a `DraftPatch`, but only `PaperWorkspaceService`
  applies it after hash-bound acceptance.
- Experiment agents can propose argv and run metadata, but only the existing
  `ExperimentTracker` launches the reviewed experiment.
- Analysis agents can propose claim candidates. They remain noncanonical until
  a researcher accepts them; accepted claims start as hypotheses.
- Handoffs contain a short summary, artifact/evidence IDs, unresolved issues,
  verification state, target task/backend, and recommended next action.

No agent output is automatically promoted to evidence, a claim, paper prose,
an experiment result, a submission, or accepted source code.

## Workbench and API

The Agent Workspace contains Queue, DAG, Task Inspector, Live Execution, Patch
Review, Approval Inbox, and History views. The task composer exposes backend,
dependencies, context, verification, budget, repository scope, and approval
policy without requiring YAML. Durable events stream over SSE so live status
updates do not depend on a page refresh.

Typed `/api/v1` routes cover task CRUD, dependencies, scheduling, attempts,
start/cancel/retry, context, logs, events/SSE, verification, approvals, patches,
handoffs, backend readiness, and the DAG. Routes call the same runtime service
as the CLI. Agent mutations and execution are disabled when the Workbench is
configured as non-loopback, because ResearchInfra has no remote authentication
layer.

## Security and integrity

The runtime uses explicit argv, bounded environments, workspace containment,
symlink-aware path resolution, protected-branch checks, content hashes, atomic
YAML writes, compact events, bounded logs, and secret redaction. It rejects
unsafe identifiers, control characters, traversal, dependency cycles, forged
cross-task approval paths, stale approvals, modified patches, and acceptance
without confirmation.

Verification can run declared argv commands, file checks, YAML/JSON schema
checks, unit tests, paper checks, experiment-state checks, and typed custom
checks. Every result is recorded. A missing usage report remains “unavailable”;
ResearchInfra does not invent token or cost data.

Treat agent output as untrusted proposed work. Review the selected context,
commands, logs, verification report, diff, and hash before accepting it.

## Model providers

Agent backends and writing/retrieval model providers are separate interfaces.
Model-provider credentials remain in environment variables or caller-managed
secret stores. See `researchinfra model list`, `model set-default`, `model
test`, and `model check` for provider configuration.
