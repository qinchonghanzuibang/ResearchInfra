# Evidence-Constrained Paper Workspace

ResearchInfra extends the provenance chain from claims into paper, review, and
submission state:

```text
Evidence → Claim → Draft Section → Submission Snapshot
Analysis → Table/Figure → Draft Section
Review Concern → Experiment → Revision → Rebuttal Response
```

Canonical prose remains in project-local Markdown, LaTeX, and BibTeX files.
`paper/paper.yaml` stores additive metadata and links; it is not a prose
database. Existing `draft/` and `paper/<venue>/` files remain readable.

## Paper workspace

Projects → Paper combines a section navigator, optimistic-concurrency editor,
rendered preview, patch review queue, claim verification state, citation picker,
paper-aware tables/figures, and consolidated checks. External edits cause a
hash conflict instead of being overwritten.

Model-assisted writing is optional and fail-closed. ResearchInfra constructs a
bounded context from selected canonical claims, evidence, experiment results,
citations, and review concerns. A model can return only a proposed patch and
must cite identifiers present in that context. Unknown IDs are rejected.
Insufficient evidence remains explicit. Only **Accept patch** writes canonical
text through the existing atomic file service; Reject never changes prose.

Claim occurrences are exact or conservative near matches. Changed claim text,
stale experiment-derived state, ambiguous numbers, and diverged prose surface
`Verification required`; ResearchInfra never silently updates a paper number.

## Citations and related work

Citation records are created only from an existing workspace source. The
registry retains the source ID, reviewed BibTeX, DOI/arXiv metadata, occurrences,
section, and nearby context. Checks report unresolved/unused citations and
duplicate keys or papers. Related-work candidates are workspace sources only;
pretraining knowledge is never treated as evidence and citations are never
invented.

## Checks, builds, and venue profiles

The consolidated check report covers evidence, claims, experiments, numbers,
citations, tables, figures, structure, terminology, anonymity, build state, and
venue state. Statuses distinguish pass, warning, error, human verification, and
unavailable capabilities. These checks do not certify scientific correctness,
venue compliance, acceptance, or arXiv acceptance.

Built-in venue profiles are deliberately generic and marked unverified. A
versioned YAML profile may be registered from a contained workspace path. Build
execution uses fixed `latexmk` or `pdflatex` argument vectors and is disabled
for non-local execution exposure; no user-supplied shell command is executed.

## Reviews and rebuttals

Projects → Reviews imports manually supplied text, Markdown, or JSON. Reviewer
text is untrusted UI data and reviewer identity is never inferred. Previewed
concerns can be edited, rejected, split, or merged before accepted concerns are
written. Each concern can link to paper sections, claims, experiments, and
evidence, with an explicit status, plan, response, and resolution state.

Rebuttal or revision prose follows the same grounded patch and Accept/Reject
workflow. Accepted revisions record their motivating concerns and the preceding
submission snapshot where available.

## Submission boundaries

Projects → Submission manages explicit phases: drafting, internal review,
anonymous submission, rebuttal, revision, camera-ready, arXiv, and archived.
Camera-ready requires reviewed author metadata and is the only transition that
turns off the anonymous flag; no automatic deanonymization occurs.

Confirmed snapshots fingerprint source, bibliography, figures, tables, claims,
checks, generated PDF, venue profile, phase, and Git commit when available.
Packages use an allowlist and exclude repository internals, secrets, caches,
datasets, checkpoints, unsafe paths, and symlinks. Every package includes a
manifest and warnings that it is not an acceptance certification.

## Search and graph

Rebuildable search indexes paper sections, citation contexts, reviews, concerns,
rebuttal responses, and snapshot metadata while excluding build logs and copied
snapshot sources. The Evidence Graph adds only relationships present in
canonical records among claims, sections, citations, tables, figures, reviews,
concerns, experiments, evidence, and snapshots.
