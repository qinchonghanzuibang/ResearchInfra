# Contributing

Thank you for helping build ResearchInfra.

## Development Setup

```bash
pip install -e ".[dev]"
pytest
```

## Contribution Guidelines

- Keep the system file-first and provider-agnostic.
- Do not add cloud account requirements, SaaS assumptions, or hard-coded model
  providers.
- Do not add fake paper ingestion, fake experiments, fake metrics, or fabricated
  scientific claims.
- Prefer typed Python, small interfaces, tests, and readable docs.
- Use Conventional Commits, such as `feat(schema): add claim evidence links`.

## Pull Requests

Pull requests should explain the research workflow being improved, list tests
run, and call out schema or workspace-layout compatibility changes.

PR titles must use Conventional Commit syntax because the title becomes the
squash-merge subject. Supported types are `feat`, `fix`, `perf`, `refactor`,
`docs`, `test`, `build`, `ci`, `chore`, and `revert`; optional scopes and a
breaking-change `!` are supported. For example:

```text
fix(release): finalize v0.2.0 validation
```

Codex and other automation must pass an explicit conventional title when creating
a PR. Maintainers should also pass an explicit conventional `--subject` to
`gh pr merge --squash` so GitHub cannot substitute a prose-only commit subject.
