# Workspace operations and performance

## Schema migrations

The current workspace schema is `0.2`. Older safe schemas continue to load. Preview an
ordered migration before mutation:

```bash
researchinfra migrate --workspace WORKSPACE --preview
researchinfra migrate --workspace WORKSPACE --yes
```

Migration writes a pre-change backup, an in-progress marker, an atomic config update,
and a hash-bearing report. Re-running a completed migration is idempotent. A workspace
newer than the supported schema is rejected. If a process stops after the marker is
written, use `researchinfra migrate --workspace WORKSPACE --recover`; recovery either
validates and finalizes the target schema or restores the recorded backup. Raw unknown
fields are retained rather than silently discarded.

## Workspace doctor

`researchinfra doctor --workspace WORKSPACE` is read-only. Findings use `healthy`,
`warning`, `error`, and `unavailable` severities and cover schema compatibility,
malformed files, duplicate top-level ids, dangling/missing references, lexical and
semantic cache state, plugins, providers, agent backends, remote-profile syntax, LaTeX,
Git, and interrupted migration state. Safe repair commands are suggestions only; doctor
does not mutate scientific state.

## Portable backups

```bash
researchinfra backup --workspace WORKSPACE --output workspace.rinfra.zip
researchinfra restore workspace.rinfra.zip --destination RESTORED --preview
researchinfra restore workspace.rinfra.zip --destination RESTORED --yes --migrate
```

The archive manifest records ResearchInfra/schema versions, creation time, included and
excluded classes, every relative path, byte size, and SHA-256 hash. Derived caches,
repository internals, environment files, common SSH/API credential files, Conda
environments, symlinks, PDFs (unless requested), and large artifacts/checkpoints (unless
requested) are excluded. Restore rejects absolute/traversal members, symlinks, member
count/size bombs, manifest/member mismatch, and hash mismatch. It previews conflicts
and never silently merges unrelated workspaces. Explicit overwrite preserves the prior
destination under a recoverable sibling path.

Backup is written to a unique partial archive and renamed only after the central
directory and manifest are complete. A stopped backup therefore leaves canonical state
unchanged and never presents its partial file as the requested completed archive.

## Generated large-workspace benchmark

No large fixture or binary is committed. Generate a deterministic test-only workspace:

```bash
researchinfra benchmark generate --destination /tmp/researchinfra-large
researchinfra benchmark run --workspace /tmp/researchinfra-large
```

Full scale contains 5,000 sources, 500 document records with 50,000 chunks, 3,000
evidence spans, 100 projects, 500 experiments, 5,000 runs, 3,000 claims, and 1,000 agent
tasks. JSON is used as valid YAML for compact deterministic generation; canonical state
remains file-first and SQLite remains disposable.

The harness reports machine-specific `perf_counter` wall times for startup, cold index
build, keyword search, semantic-cache status lookup, project loading, a 500-node bounded
Evidence Graph, dashboard summary, and agent queue loading. It makes no cross-machine
performance claim. Automated tests use a scaled fixture; dogfooding records a real
full-scale result outside the repository.

Measured design changes in 0.2 are deliberately narrow: contained direct project-ID
resolution instead of repeated full-project scans, batched attempt/patch/approval joins
for the agent queue, bounded graph and search responses, DOM paging for Library, runs,
claims, and agents, and a bounded recent-import history. Further incremental indexing,
caching, or lazy canonical reads should be driven by recorded benchmark bottlenecks
rather than moving authoritative state into SQLite.

## Crash/restart expectations

- Imports persist preview/processing state and reconcile interrupted batches.
- Derived indexes build in a temporary SQLite file and atomically replace the old cache.
- Agent attempts reconcile running state after restart and retain prior history.
- Migrations use a backup and durable marker with explicit recovery.
- Backups use a partial archive and atomic final rename.
- Restores stage and hash-check the whole workspace before destination replacement.

Interrupted operations are never reported as successfully completed when finalization
or verification did not occur.
