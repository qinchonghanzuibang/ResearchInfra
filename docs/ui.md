# ResearchInfra Workbench

The Workbench is a local research interface over the same files and Python
services used by the CLI. Start the provider-free example with:

```bash
conda activate researchinfra
researchinfra ui --workspace examples/v1-loop
```

No API key is required. From Home, open **Evidence Loop**, inspect its recorded
run and warnings, then use Library → Documents to open the extracted demo note.
Select exact extracted text and save it as evidence linked to the project. In
Projects → Evidence Loop → Claims, create or select a managed claim, attach the
saved span, and rerun the conservative checker. The quote and stable evidence
reference appear in the Claim–Evidence Workbench and Evidence Graph. The claim
remains partial until a human verifies that the wording is actually supported.

Drafts use content hashes. If VS Code or another process changes a draft after
it was opened, saving returns a conflict and offers a reload rather than silently
overwriting the external change. Paper checks expose their local report;
submission packages and non-dry-run shell tasks require explicit confirmation.

The server binds to localhost by default and has no account or authentication
system. Keep it on loopback unless you intentionally review and pass
`--allow-remote`. The browser cannot submit absolute paths, traverse outside the
workspace, follow an escaping symlink, or request arbitrary local files.

Global search uses a disposable SQLite/FTS index at
`.researchinfra/cache/index.sqlite3`. Canonical files remain authoritative.
External edits trigger a rebuild, and Settings can request one manually.
