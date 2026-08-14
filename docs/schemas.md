# Schemas

The core schemas live in `researchinfra.schemas` and use Pydantic v2.

## Core Objects

- `WorkspaceConfig`
- `Feed`
- `InboxItem`
- `Source`
- `Document`
- `DocumentChunk`
- `DocumentSection`
- `EvidenceSpan`
- `Paper`
- `Claim`
- `Idea`
- `Project`
- `Baseline`
- `Ablation`
- `ExperimentPlan`
- `Experiment`
- `ResultRecord`
- `MetricRecord`
- `TableRecord`
- `FigureRecord`
- `ResultBundle`
- `ClaimEvidenceLink`
- `Run`
- `Draft`
- `Review`
- `AgentTask`
- `Skill`
- `ModelProviderConfig`
- `AgentBackendConfig`

## Evidence Links

`EvidenceLink` is used by claims and drafts to connect text to papers,
experiments, runs, figures, tables, drafts, claims, or projects. This keeps
ResearchInfra oriented around inspectable support rather than generated prose.

## Sources

`Source` records track local files and URLs. Local file records can include
path, filename, extension, size, and created timestamp. URL records can include
the URL and domain. The source registry is stored in
`.researchinfra/sources.yaml`.

Sources can also store lightweight enrichment metadata such as title, authors,
abstract, published date, external id, PDF URL, BibTeX, tags, and raw metadata.

## Feeds And Inbox

`Feed` records describe configured discovery sources such as arXiv queries,
RSS feeds, Atom feeds, or web links. They are stored in
`.researchinfra/feeds.yaml`.

`InboxItem` records describe discovered items that have not yet been promoted
into the source registry. Inbox items include title, URL, abstract, authors,
published date, external id, tags, status, and raw metadata. They are stored in
`.researchinfra/inbox.yaml`.

## Documents And Evidence

`Document` records describe extracted source content stored under
`memory/documents/<document-id>/`. Each document points to `text.md` and
`metadata.yaml`, records extraction status and warnings, and stores sections and
chunks.

`EvidenceSpan` records identify a document, source, section, chunk id, quote or
short excerpt, and optional character offsets. Paper Card prompts can use these
spans to ask models to cite explicit evidence.

## Skills

`Skill` records describe reusable prompt workflows with category, input type,
output type, required context, recommended model, version, author, tags,
expected inputs and outputs, and a prompt template. Prompt rendering can provide
source metadata, extracted document chunks, evidence instructions, output
schema guidance, warnings, and legacy source fields.

## Projects And Experiments

`Project` records now carry the project brain: thesis, research question,
motivation, linked papers/readings/ideas, claims, open questions, decisions,
risks, next actions, target venue, and status.

`Baseline`, `Ablation`, `ExperimentPlan`, `ResultRecord`, `MetricRecord`,
`TableRecord`, `FigureRecord`, `ResultBundle`, and `ClaimEvidenceLink` support
the file-first experiment workflow. These schemas record proposed comparisons,
missing evidence, user-provided run metrics, table cell evidence, figure inputs,
and claim-to-evidence status without fabricating results.

`AgentTask` remains backward-compatible while adding parent/child and dependency
links, priority/owner, backend/model/capabilities, workspace/repository/remote
experiment scope, exact context selection, expected outputs, constraints,
`safe_commands`, verification/output/approval/retry policies, budgets, current
state, attempt summaries, and structured inputs/outputs. `AgentContextBundle`,
`AgentAttempt`, `AgentEvent`, `AgentVerificationReport`, `AgentApprovalGate`,
`AgentPatchArtifact`, and `AgentHandoff` keep full execution history outside the
task record. Shell execution can use only commands already present in
`safe_commands`, as explicit argv, after approval.

`PaperSection`, `DraftPatch`, `ClaimDraftLink`, `CitationRecord`,
`VenueProfile`, `PaperCheckReport`, `PaperBuildRecord`, `SubmissionSnapshot`,
`PaperReview`, `ReviewConcern`, and `RevisionRecord` extend the file-first paper
lifecycle. `TableRecord` and `FigureRecord` also retain draft occurrences and
accepted fingerprints. These records point to canonical prose and scientific
state; they do not move paper text into a database.

`WorkspaceConfig` includes executable model-provider adapter configuration and a
`model_defaults` map for task-specific defaults such as `reading`, `writing`,
`reasoning`, `cheap`, and `embedding`. Credentials must not be stored in config files.
Unknown top-level workspace fields are retained so an ordered migration never silently
destroys data it does not understand.

## Compatibility

The current schema version is `0.2`; `0.1` remains a supported migration source.
`researchinfra migrate --preview` shows the ordered plan without mutation. Applying a
migration creates a backup and report first, is idempotent, and leaves an explicit
marker for recovery after interruption. Newer-than-supported workspaces are rejected
before ordinary services operate.
