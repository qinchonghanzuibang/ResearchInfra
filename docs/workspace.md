# Workspace

`researchinfra init <workspace>` creates a local directory with predictable
places for research state:

```text
.researchinfra/        Workspace configuration
.researchinfra/feeds.yaml
.researchinfra/inbox.yaml
.researchinfra/sources.yaml
sources/               Papers, BibTeX, PDFs, and external references
memory/                Claims, ideas, reviews, and durable notes
memory/documents/      Extracted document text and metadata
memory/papers/         Generated Paper Cards and metadata
memory/readings/       Saved paper reading notes and prompt-only artifacts
projects/              Scoped research efforts
experiments/           Experiment plans and baseline definitions
runs/                  Concrete execution records
figures/               Figures and visual artifacts
tables/                Table registries linked to runs
drafts/                Markdown and LaTeX drafts
submissions/           Venue packaging and checklists
skills/                Workspace-local research workflows
agents/                Workspace-level backend configuration
templates/             Reusable project, experiment, draft, and venue templates
docs/                  Workspace-local documentation
```

The hidden `.researchinfra/workspace.yaml` file stores the workspace config.
It includes directory mappings, executable model-provider adapter configuration, and
agent backend configuration. Installed CLI backends and explicit API endpoints report
readiness honestly. Store only credential environment-variable names, never credential
values, in workspace files. Installed plugin settings use
`.researchinfra/extensions.yaml` only for ordinary portable values; enable switches and
user settings remain outside the scientific workspace.

Feed registry records are stored in `.researchinfra/feeds.yaml`; discovered
inbox items are stored in `.researchinfra/inbox.yaml`; promoted source records
are stored in `.researchinfra/sources.yaml`. Generated Paper Cards live under
`memory/papers/`; generated Idea Cards live under `memory/ideas/`; paper
reading notes live under `memory/readings/<reading-id>/`. Extracted document
text and metadata live under `memory/documents/<document-id>/`.

Project directories are self-contained:

```text
projects/<project-slug>/
  project.yaml
  README.md
  context/
  experiments/
  results/
  tables/
  figures/
  claims/
  draft/
  paper/
  submissions/
  agents/
    tasks/
    attempts/
    contexts/
    events/
    logs/
    patches/
    verification/
    approvals/
    handoffs/
  reviews/
```

Experiment planning writes `experiment_plan.md`, `baseline_registry.yaml`,
`ablation_matrix.yaml`, `run_registry.yaml`, and `claim_evidence.yaml` under the
project. Draft scaffolds live under `draft/`. Agent task specifications and all
durable runtime records live under the project-local `agents/` tree.

Result commands refresh `results/metrics.yaml`,
`results/result_bundle.yaml`, and `results/summary.md` from run records.
Tables live under `tables/`; both generated provenance-bearing figures and
researcher-supplied figure registry entries live under `figures/`; claim checks
write `claims/claim_report.md` and
`claims/claim_evidence.yaml`. Paper commands write venue-local LaTeX files under
`paper/<venue>/` and package outputs under `submissions/<venue>/<phase>/`.
Agent execution appends attempt, event, bounded log, verification, patch,
approval, and handoff records without overwriting earlier attempts. Temporary
coding worktrees remain outside the workspace in the operating-system temporary
directory; accepted research artifacts continue to use their existing
project-local canonical stores.

## Repairing Editable YAML

Workspace YAML is intended to be edited and versioned by researchers. If a
registry or config file is malformed, ResearchInfra exits without writing new
state and reports the file path. Fix the YAML syntax, restore the file from git,
or move it aside before rerunning the command.

Use `researchinfra init <workspace> --force` to restore only missing starter
files. It does not overwrite existing config or user files. Use
`researchinfra init <workspace> --reinitialize --yes` only when you explicitly
want to replace generated configuration and starter files.

Use `researchinfra doctor --workspace <workspace>` for read-only diagnosis,
`researchinfra migrate --workspace <workspace> --preview` before a schema update, and
`researchinfra backup` / `researchinfra restore` for hash-verified portability. Derived
caches and secret-like files are excluded from backups by default.
