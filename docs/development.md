# Development

ResearchInfra maintainers use the Conda environment named exactly
`researchinfra`. It contains Python 3.12, Node.js 22, pip, and uv, so Python and
frontend commands do not fall through to Conda `base` or an unrelated system
runtime.

## First setup

```bash
conda env create -f environment.yml
conda activate researchinfra
uv pip install --python "$CONDA_PREFIX/bin/python" -e ".[dev,ui]"
npm --prefix web install
```

For an existing environment:

```bash
conda env update -n researchinfra -f environment.yml --prune
conda activate researchinfra
uv pip install --python "$CONDA_PREFIX/bin/python" -e ".[dev,ui]"
npm --prefix web install
```

Verify the interpreter before installing or testing:

```bash
python -c "import os, sys; print(sys.executable); print(os.environ.get('CONDA_DEFAULT_ENV'))"
node --version
npm --version
uv --version
```

The Python executable and Node toolchain must resolve inside the
`researchinfra` environment. Do not use Conda `base`, `uv sync`, or create a
project `.venv`. The package remains compatible with standards-compliant pip
and uv installs in other isolated environments.

## Backend and production UI

Build the browser assets and launch the same-process production server:

```bash
npm --prefix web run build
researchinfra ui --workspace examples/v1-loop
```

Use `--no-open` for non-interactive runs. The default bind is
`127.0.0.1:8765`; a non-loopback host is rejected unless `--allow-remote` is
also supplied. The packaged wheel includes `researchinfra/web/static`, so
Node.js is not required at runtime.

## Frontend development

Run FastAPI reload and Vite in separate activated Conda terminals:

```bash
researchinfra ui --workspace examples/v1-loop --reload --no-open
npm --prefix web run dev
```

Vite listens on `127.0.0.1:5173` and proxies `/api` to the local Python server.
Frontend source lives under `web/`; production output is generated under
`src/researchinfra/web/static/` and is included as package data.

## Quality gates

Run the complete local gate from the activated environment, or prefix commands
with `conda run -n researchinfra` in non-interactive shells:

```bash
python -m ruff check .
python -m ruff format --check .
python -m pytest
npm --prefix web run lint
npm --prefix web run test -- --run
npm --prefix web run build
PLAYWRIGHT_BROWSERS_PATH=.playwright npm --prefix web run playwright:install
npm --prefix web run test:e2e
npm --prefix web run test:e2e:visual
python -m build
```

## Pull requests and squash merges

PR titles must be valid Conventional Commit subjects and are checked in CI. Codex
and other automated contributors must set the title explicitly rather than relying
on a generated summary:

```bash
gh pr create --title "fix(release): finalize v0.2.0 validation"
```

When squash-merging, preserve that convention with an explicit subject:

```bash
gh pr merge NUMBER --squash --delete-branch \
  --subject "fix(release): finalize v0.2.0 validation"
```

Do not rewrite published `main` history solely to repair an older subject; enforce
the policy for every subsequent PR and squash merge.

The backend tests cover API behavior, path containment, atomic writes,
optimistic conflicts, redaction, index refresh, and packaged SPA routing. The
Vitest suite uses mocked API responses for the shell, launcher, onboarding,
Import Hub, dashboard, inbox, Library, project, claim/evidence, graph,
draft-conflict, and settings flows.

Experiment tests use `tests/fixtures/mini_experiment.py` for real CPU success,
failure, cancellation, logs, structured metrics, artifact hashing, grouping,
analysis/table/figure generation, claim checks, and stale propagation. Remote
tests inject a deterministic backend for direct SSH and Slurm lifecycle,
restart reconciliation, Git mismatch, remote Conda, logs, metric refresh,
artifact references/fetch, unavailable hosts, stale jobs, and credential
redaction; CI never needs an SSH server, GPU, or local Slurm installation.

Agent runtime tests inject `DeterministicFakeAgentBackend` explicitly; the fake
backend is never read from workspace configuration. They cover DAG and cycle
handling, parallel attempts, retries, budgets, cancellation, restart
reconciliation, context provenance/redaction, real adapter argv/API boundaries,
worktree isolation, patch staleness, verification, approval races, writing and
experiment proposals, claim acceptance, handoffs, graph provenance, typed API
routes, and non-loopback execution denial. Focus them with:

```bash
python -m pytest tests/test_agent_runtime.py
npm --prefix web run test -- --run src/test/AgentsPage.test.tsx
```

When Codex or another CLI backend is installed, an optional maintainer smoke
must use a disposable initialized workspace and repository, a no-edit prompt,
the backend's existing authentication, and a bounded timeout. Never run that
smoke against the ResearchInfra checkout. CI and deterministic tests must not
require external agent credentials or network access.

Playwright starts the real packaged-style FastAPI/Vite build and runs Chromium
against temporary workspaces. `test:e2e` covers launcher, PDF extraction,
bibliography correction, hash duplicates, evidence saving, the Paper → Reviews
→ Submission lifecycle, and security/error cases. The visual project captures
launcher, onboarding, Import, Library, claims, graph, Settings, Paper, citation
and asset panels, checks, Reviews, Submission, and Agents at 1440×900, 1280×800,
and 1024×768 in both appearances and runs focused axe checks. Local reports and
test results are ignored; CI uploads screenshots, traces, and videos when a run
fails.

## Wheel verification without a virtual environment

Install into a temporary target while remaining in the Conda environment:

```bash
WHEEL_TARGET="$(mktemp -d)"
python -m pip install --no-deps --target "$WHEEL_TARGET" dist/*.whl
PYTHONPATH="$WHEEL_TARGET" python -m researchinfra ui --help
PYTHONPATH="$WHEEL_TARGET" python -c \
  "from pathlib import Path; import researchinfra.web; print(list((Path(researchinfra.web.__file__).parent / 'static').iterdir()))"
PYTHONPATH="$WHEEL_TARGET" python -c \
  "from researchinfra.paper_workspace import PaperWorkspaceService; print(PaperWorkspaceService.__name__)"
PYTHONPATH="$WHEEL_TARGET" python -c \
  "from researchinfra.agent_runtime import AgentRuntimeService; print(AgentRuntimeService.__name__)"
```

Launcher and direct-workspace package smoke tests should use separate temporary
preference and workspace directories. The wheel contains the built SPA plus the
import, experiment, paper, review, and submission services; Node and Playwright
are development/CI dependencies, not runtime requirements.

Remove the temporary target when finished. This does not install anything into
Conda `base` and does not create a local virtual environment.

## Canonical files and derived state

Markdown, YAML, JSON, LaTeX, and BibTeX remain authoritative. The Workbench's
SQLite file at `.researchinfra/cache/index.sqlite3` is ignored, can be deleted,
and rebuilds from those files. `watchfiles` detects edits made by the CLI, VS
Code, or another editor. The Settings page and `POST /api/v1/index/rebuild`
provide an explicit rebuild when diagnosing external changes.

GUI mutation metadata is appended to ignored
`.researchinfra/audit.jsonl`. Records contain paths and hashes, never document
contents or secret values.

Imported attachments are canonical under `sources/files/`, batch state is
canonical under `imports/batches/`, and bibliography inputs are preserved.
Only `.researchinfra/import-staging/`, Playwright output, and derived caches are
ignored. The current importer does not read Zotero SQLite databases, extract
archives, bypass paywalls, or authenticate to private literature services.

As of 2026-08-06, `npm audit` reports GHSA-qwww-vcr4-c8h2 through
`react-router-dom`/`react-router` as two high-severity package entries. The
advisory concerns React Router's server-component action mode; this Workbench is
a client-side Vite SPA and does not enable RSC actions. npm currently offers
only a forced downgrade to `react-router-dom@7.11.0`, so the project retains its
tested router version and tracks the upstream fix instead of taking that
breaking automated change.

## Troubleshooting

If the Workbench dependency import fails, rerun the explicit uv install above.
If the frontend is missing, run `npm --prefix web run build`. A malformed YAML
response names the affected workspace file and recommends repair or restoration
without replacing the file. An HTTP 409 draft save means another editor changed
the file; reload and merge rather than overwriting it.
