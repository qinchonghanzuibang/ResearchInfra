# Security Policy

ResearchInfra stores research state in local files and should not require cloud
accounts or embedded credentials.

## Reporting Vulnerabilities

Use GitHub's private vulnerability reporting for this repository when the
**Security** tab offers a **Report a vulnerability** action. Do not include a
proof of concept or sensitive details in a public issue.

If private reporting is not available, open a minimal GitHub Issue asking the
maintainers for a private contact channel, without disclosing vulnerability
details. Include a clear description, affected versions or commits,
reproduction steps, and known mitigations once a private channel is arranged.

Before a broader public release, maintainers should enable GitHub private
vulnerability reporting or publish a durable private reporting address. Until
then, public issues must contain only a request for a private channel.

## Secrets

Do not commit API keys, tokens, passwords, private datasets, or confidential
review materials. Provider credentials should be supplied through environment
variables or caller-managed secret stores.

## Paper, Review, And Submission Safety

Paper edits use contained workspace-relative paths, approved text suffixes,
atomic writes, and expected content hashes. Reviewer text is untrusted data and
is rendered without raw HTML execution. LaTeX builds use fixed `latexmk` or
`pdflatex` argument vectors and are unavailable through non-local execution
exposure.

Submission packages use an explicit file allowlist, reject symlinks and path
escapes, and exclude `.git`, environment/credential files, caches, datasets,
and checkpoints. Package creation always requires explicit confirmation. A
generated check report or package does not certify anonymity, scientific
correctness, venue compliance, acceptance, or arXiv acceptance.
