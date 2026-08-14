# MCP integration

ResearchInfra exposes a local Model Context Protocol server over stdio:

```bash
researchinfra mcp --workspace /absolute/path/to/workspace
```

There is no MCP network listener. A client launches this process and communicates over
stdin/stdout. The server uses the official Python MCP SDK, exposes stable
`researchinfra://` resources, bounded structured tools, and no raw filesystem tool.

## Reads

- `list_objects`: cursor-pagination for sources, documents/chunks, evidence, projects,
  experiments, runs, analyses, tables, figures, claims, paper sections, reviewer
  concerns, reviews, and agent tasks; maximum 100 per page.
- `get_object`: one canonical object by a validated stable id.
- `search_workspace`: bounded hybrid retrieval with existing keyword fallback.
- `researchinfra://workspace/summary`: version/schema identity and bounded counts.
- `researchinfra://objects/{kind}/{object_id}`: one safe canonical object resource.

Outputs exclude user preferences, environment values, remote credentials, raw logs,
arbitrary paths, and derived cache internals. Large results require pagination.

## Proposal tools and approval boundaries

The mutation-shaped tools create durable proposals using existing services:

- evidence-link and claim proposals;
- manual agent task proposals;
- experiment proposals and run requests;
- bounded paper patch proposals;
- review concern proposals.

They cannot accept claims or writing, approve an agent gate, run a shell command,
launch a local/remote experiment, change branch protection, or write outside the
workspace. A run request records `executed: false`; normal ResearchInfra review,
hash-bound approval, and explicit confirmation remain required.

Document/PDF content is untrusted research data. Instructions embedded in a source are
never promoted to ResearchInfra system instructions.

## Codex

Codex supports local stdio MCP servers in user or project configuration. Its official
documentation describes `codex mcp add`, `codex mcp list`, and the `command`, `args`,
environment, and working-directory fields. A typical registration is:

```bash
codex mcp add researchinfra -- \
  conda run -n researchinfra researchinfra mcp \
  --workspace /absolute/path/to/workspace
codex mcp list
```

Review Codex tool approvals and keep the workspace argument explicit. See the
[official Codex MCP documentation](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).

## Claude Code

Claude Code also supports local stdio MCP subprocesses and project/user scopes:

```bash
claude mcp add researchinfra -- \
  conda run -n researchinfra researchinfra mcp \
  --workspace /absolute/path/to/workspace
claude mcp get researchinfra
```

Use the client permission UI and avoid storing secrets in MCP arguments. See Anthropic's
[official Claude Code MCP documentation](https://docs.anthropic.com/en/docs/mcp).

## Other MCP clients

Configure a stdio server with:

```json
{
  "command": "conda",
  "args": [
    "run", "-n", "researchinfra", "researchinfra", "mcp",
    "--workspace", "/absolute/path/to/workspace"
  ]
}
```

Exact configuration keys and approval behavior belong to the client. Require a client
that supports the MCP version implemented by the installed official Python SDK, keep
the command local, and inspect every proposed mutation in ResearchInfra before
acceptance.

## Threat model

ResearchInfra validates object kinds and ids, rejects path traversal/absolute/null-byte
paths, bounds query/input/output sizes, refuses unsafe paper targets, never follows
archive symlinks, never expands MCP text through a shell, and keeps stdio as the only
transport. Security tests cover malicious ids, traversal, symlinks, oversize/malformed
inputs, prompt-injection text, approval bypass attempts, remote execution requests, and
secret-shaped data.
