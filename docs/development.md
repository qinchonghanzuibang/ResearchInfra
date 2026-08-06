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
python -m build
```

The backend tests cover API behavior, path containment, atomic writes,
optimistic conflicts, redaction, index refresh, and packaged SPA routing. The
Vitest suite uses mocked API responses for the shell, dashboard, inbox, project,
claim/evidence, graph, draft-conflict, and settings flows.

## Wheel verification without a virtual environment

Install into a temporary target while remaining in the Conda environment:

```bash
WHEEL_TARGET="$(mktemp -d)"
python -m pip install --no-deps --target "$WHEEL_TARGET" dist/*.whl
PYTHONPATH="$WHEEL_TARGET" python -m researchinfra ui --help
PYTHONPATH="$WHEEL_TARGET" python -c \
  "from pathlib import Path; import researchinfra.web; print(list((Path(researchinfra.web.__file__).parent / 'static').iterdir()))"
```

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

## Troubleshooting

If the Workbench dependency import fails, rerun the explicit uv install above.
If the frontend is missing, run `npm --prefix web run build`. A malformed YAML
response names the affected workspace file and recommends repair or restoration
without replacing the file. An HTTP 409 draft save means another editor changed
the file; reload and merge rather than overwriting it.
