"""Typed schemas for the file-first ResearchInfra workspace."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class ResearchInfraModel(BaseModel):
    """Base model with strict-ish defaults for durable file schemas."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)


EvidenceKind = Literal[
    "source",
    "document",
    "evidence_span",
    "reading",
    "paper",
    "experiment",
    "run",
    "metric",
    "analysis",
    "artifact",
    "figure",
    "table",
    "draft",
    "claim",
    "project",
    "agent_task",
    "paper_section",
    "citation",
    "review",
    "review_concern",
    "submission_snapshot",
    "draft_patch",
    "agent_attempt",
    "agent_patch",
    "agent_verification",
    "agent_approval",
    "agent_handoff",
]


class EvidenceLink(ResearchInfraModel):
    """A durable reference from one research object to supporting evidence."""

    kind: EvidenceKind
    ref: str = Field(..., min_length=1)
    note: str | None = None
    relationship: Literal["supports", "partial", "contradicts", "related"] | None = None


PaperPhase = Literal[
    "drafting",
    "internal_review",
    "anonymous_submission",
    "rebuttal",
    "revision",
    "camera_ready",
    "arxiv",
    "archived",
]


class PaperAffiliation(ResearchInfraModel):
    """An author affiliation kept separate so anonymity checks can use explicit identities."""

    id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    address: str | None = None


class PaperAuthor(ResearchInfraModel):
    """Submission author metadata that is never inferred from prose."""

    name: str = Field(..., min_length=1)
    email: str | None = None
    affiliation_ids: list[str] = Field(default_factory=list)
    orcid: str | None = None


class PaperSection(ResearchInfraModel):
    """A stable best-effort section identity parsed from canonical Markdown or LaTeX."""

    id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    level: int = Field(default=1, ge=1)
    relative_path: str = Field(..., min_length=1)
    start_char: int = Field(ge=0)
    end_char: int = Field(ge=0)
    content_hash: str = Field(..., min_length=64, max_length=64)


class Paper(ResearchInfraModel):
    """A paper or scholarly source tracked by the workspace."""

    id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    authors: list[str] = Field(default_factory=list)
    year: int | None = Field(default=None, ge=0)
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    url: HttpUrl | None = None
    bibtex_key: str | None = None
    path: str | None = None
    tags: list[str] = Field(default_factory=list)
    summary: str | None = None
    notes: str | None = None
    project_id: str | None = None
    short_title: str | None = None
    abstract: str | None = None
    sections: list[PaperSection] = Field(default_factory=list)
    venue_profile_id: str | None = None
    phase: PaperPhase | None = None
    paper_authors: list[PaperAuthor] = Field(default_factory=list)
    affiliations: list[PaperAffiliation] = Field(default_factory=list)
    anonymous: bool = False
    bibliography: list[str] = Field(default_factory=list)
    figures: list[str] = Field(default_factory=list)
    tables: list[str] = Field(default_factory=list)
    claims: list[str] = Field(default_factory=list)
    supplementary_material: list[str] = Field(default_factory=list)
    submission_snapshots: list[str] = Field(default_factory=list)
    source_files: list[str] = Field(default_factory=list)


SourceType = Literal["paper", "blog", "repo", "note", "web", "unknown"]


class SourceLocalMetadata(ResearchInfraModel):
    """Metadata captured for a local file source."""

    path: str = Field(..., min_length=1)
    filename: str = Field(..., min_length=1)
    extension: str | None = None
    size_bytes: int | None = Field(default=None, ge=0)
    created_at: datetime | None = None


class SourceUrlMetadata(ResearchInfraModel):
    """Metadata captured for a URL source."""

    url: str = Field(..., min_length=1)
    domain: str | None = None


class Source(ResearchInfraModel):
    """A local or remote source tracked by a workspace registry."""

    id: str = Field(..., min_length=1)
    source_type: SourceType = "unknown"
    target: str = Field(..., min_length=1)
    title: str | None = None
    abstract: str | None = None
    authors: list[str] = Field(default_factory=list)
    published_at: datetime | None = None
    external_id: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    citation_key: str | None = None
    venue: str | None = None
    year: int | None = Field(default=None, ge=0)
    keywords: list[str] = Field(default_factory=list)
    pdf_url: str | None = None
    bibtex: str | None = None
    tags: list[str] = Field(default_factory=list)
    local: SourceLocalMetadata | None = None
    url: SourceUrlMetadata | None = None
    notes: str | None = None
    raw_metadata: dict[str, Any] = Field(default_factory=dict)
    import_batch_id: str | None = None
    file_sha256: str | None = None
    duplicate_of: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


FeedType = Literal["arxiv", "rss", "atom", "web"]


class Feed(ResearchInfraModel):
    """A configured source discovery feed."""

    id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    type: FeedType
    url: str | None = None
    query: str | None = None
    tags: list[str] = Field(default_factory=list)
    enabled: bool = True
    created_at: datetime = Field(default_factory=utc_now)
    last_synced_at: datetime | None = None


InboxStatus = Literal["new", "saved", "skipped"]


class InboxItem(ResearchInfraModel):
    """A discovered source candidate before promotion into the source registry."""

    id: str = Field(..., min_length=1)
    feed_id: str = Field(..., min_length=1)
    type: SourceType = "unknown"
    title: str = Field(..., min_length=1)
    url: str = Field(..., min_length=1)
    abstract: str | None = None
    authors: list[str] = Field(default_factory=list)
    published_at: datetime | None = None
    external_id: str | None = None
    pdf_url: str | None = None
    tags: list[str] = Field(default_factory=list)
    status: InboxStatus = "new"
    raw_metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


ContentType = Literal["pdf", "markdown", "text", "html", "metadata", "unknown"]
ExtractionStatus = Literal["pending", "succeeded", "partial", "failed"]


class DocumentSection(ResearchInfraModel):
    """A coarse section in an extracted document."""

    name: str = Field(..., min_length=1)
    start_char: int | None = Field(default=None, ge=0)
    end_char: int | None = Field(default=None, ge=0)


class DocumentChunk(ResearchInfraModel):
    """A small inspectable chunk of extracted document text."""

    id: str = Field(..., min_length=1)
    section: str | None = None
    text: str = Field(..., min_length=1)
    start_char: int | None = Field(default=None, ge=0)
    end_char: int | None = Field(default=None, ge=0)


class EvidenceSpan(ResearchInfraModel):
    """A source-linked excerpt that can ground generated research text."""

    document_id: str = Field(..., min_length=1)
    source_id: str = Field(..., min_length=1)
    section: str | None = None
    chunk_id: str | None = None
    quote: str = Field(..., min_length=1)
    start_char: int | None = Field(default=None, ge=0)
    end_char: int | None = Field(default=None, ge=0)


class SavedEvidenceSpan(ResearchInfraModel):
    """A durable, project-linkable excerpt stored under ``memory/evidence``."""

    id: str = Field(..., min_length=1)
    source_id: str = Field(..., min_length=1)
    document_id: str = Field(..., min_length=1)
    section: str | None = None
    chunk_id: str | None = None
    quote: str = Field(..., min_length=1)
    start_char: int | None = Field(default=None, ge=0)
    end_char: int | None = Field(default=None, ge=0)
    note: str | None = None
    tags: list[str] = Field(default_factory=list)
    project_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class Document(ResearchInfraModel):
    """Extracted source content stored as local text and YAML metadata."""

    id: str = Field(..., min_length=1)
    source_id: str = Field(..., min_length=1)
    title: str | None = None
    content_type: ContentType = "unknown"
    text_path: str = Field(..., min_length=1)
    metadata_path: str = Field(..., min_length=1)
    sections: list[DocumentSection] = Field(default_factory=list)
    chunks: list[DocumentChunk] = Field(default_factory=list)
    extraction_status: ExtractionStatus = "pending"
    warnings: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class Claim(ResearchInfraModel):
    """A research claim that can be grounded in explicit evidence."""

    id: str = Field(..., min_length=1)
    text: str = Field(..., min_length=1)
    status: Literal["hypothesis", "supported", "challenged", "retracted", "unknown"] = "hypothesis"
    evidence: list[EvidenceLink] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    owner: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class Idea(ResearchInfraModel):
    """A research idea before it becomes a scoped project."""

    id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    problem: str | None = None
    motivation: str | None = None
    related_papers: list[str] = Field(default_factory=list)
    claims: list[str] = Field(default_factory=list)
    status: Literal["seed", "triaged", "active", "parked", "rejected"] = "seed"
    tags: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class Project(ResearchInfraModel):
    """A scoped research project with linked ideas, claims, and artifacts."""

    id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    description: str | None = None
    thesis: str | None = None
    research_question: str | None = None
    motivation: str | None = None
    status: Literal["planning", "active", "paused", "submitted", "archived"] = "planning"
    ideas: list[str] = Field(default_factory=list)
    papers: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    readings: list[str] = Field(default_factory=list)
    claims: list[str] = Field(default_factory=list)
    experiments: list[str] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    next_actions: list[str] = Field(default_factory=list)
    target_venue: str | None = None
    owner: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


ImportInputType = Literal["files", "bibliography", "arxiv", "doi", "url"]
ImportBatchStatus = Literal[
    "preview",
    "queued",
    "processing",
    "completed",
    "completed_with_warnings",
    "failed",
    "cancelled",
    "interrupted",
]
ImportItemStatus = Literal[
    "preview",
    "queued",
    "copying",
    "registered",
    "enriching",
    "extracting",
    "indexing",
    "completed",
    "completed_with_warnings",
    "failed",
    "cancelled",
    "interrupted",
    "skipped",
]
DuplicateAction = Literal["skip", "merge", "distinct"]


class DuplicateMatch(ResearchInfraModel):
    """Deterministic match against an existing canonical source."""

    source_id: str
    confidence: Literal["high", "possible"]
    reasons: list[str] = Field(default_factory=list)
    compared_identifiers: dict[str, str] = Field(default_factory=dict)


class ImportCandidate(ResearchInfraModel):
    """A previewable candidate that has not mutated the source registry."""

    id: str
    selected: bool = True
    title: str | None = None
    authors: list[str] = Field(default_factory=list)
    year: int | None = Field(default=None, ge=0)
    venue: str | None = None
    source_type: SourceType = "paper"
    doi: str | None = None
    arxiv_id: str | None = None
    url: str | None = None
    abstract: str | None = None
    keywords: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    citation_key: str | None = None
    attachment_available: bool = False
    staged_path: str | None = None
    upload_name: str | None = None
    size_bytes: int | None = Field(default=None, ge=0)
    file_sha256: str | None = None
    remote_pdf_url: str | None = None
    download_pdf: bool = False
    raw_metadata: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    duplicate: DuplicateMatch | None = None
    duplicate_action: DuplicateAction = "distinct"
    replace_fields: list[str] = Field(default_factory=list)
    project_id: str | None = None


class ImportBatchItem(ResearchInfraModel):
    """Persisted processing state for one candidate."""

    candidate: ImportCandidate
    status: ImportItemStatus = "preview"
    operation: str | None = None
    source_id: str | None = None
    document_id: str | None = None
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    retry_count: int = Field(default=0, ge=0)
    retryable: bool = False


class ImportBatch(ResearchInfraModel):
    """Canonical, restart-safe record of one preview-and-commit import."""

    id: str
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    input_type: ImportInputType
    status: ImportBatchStatus = "preview"
    source_descriptor: str
    input_files: list[dict[str, Any]] = Field(default_factory=list)
    managed_inputs: list[str] = Field(default_factory=list)
    items: list[ImportBatchItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    candidate_count: int = 0
    imported_count: int = 0
    skipped_count: int = 0
    duplicate_count: int = 0
    failed_count: int = 0


RetrievalMode = Literal["keyword", "semantic", "hybrid"]


class RetrievalUnit(ResearchInfraModel):
    """One rebuildable search unit with navigation-grade provenance."""

    id: str = Field(..., min_length=1)
    object_id: str = Field(..., min_length=1)
    object_type: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    content: str = Field(..., min_length=1)
    relative_path: str = Field(..., min_length=1)
    project_ids: list[str] = Field(default_factory=list)
    source_id: str | None = None
    document_id: str | None = None
    chunk_id: str | None = None
    start_char: int | None = Field(default=None, ge=0)
    end_char: int | None = Field(default=None, ge=0)
    authors: list[str] = Field(default_factory=list)
    year: int | None = Field(default=None, ge=0)
    tags: list[str] = Field(default_factory=list)
    content_hash: str = Field(..., min_length=64, max_length=64)


class RetrievalHit(ResearchInfraModel):
    """Ranked retrieval result with exact provenance and debuggable ranks."""

    unit_id: str
    object_id: str
    object_type: str
    title: str
    excerpt: str
    relative_path: str
    navigation_target: str
    project_ids: list[str] = Field(default_factory=list)
    source_id: str | None = None
    document_id: str | None = None
    chunk_id: str | None = None
    start_char: int | None = None
    end_char: int | None = None
    tags: list[str] = Field(default_factory=list)
    lexical_rank: int | None = None
    semantic_rank: int | None = None
    combined_rank: int | None = None
    score: float = 0.0


class AssistantCitation(ResearchInfraModel):
    """Validated citation to a unit present in the assistant retrieval context."""

    unit_id: str
    object_id: str
    object_type: str
    excerpt: str
    navigation_target: str
    source_id: str | None = None
    document_id: str | None = None


class GroundedAssistantAnswer(ResearchInfraModel):
    """Research answer whose factual content is restricted to retrieved units."""

    answer: str
    citations: list[AssistantCitation] = Field(default_factory=list)
    uncertainty: str | None = None
    insufficient_evidence: bool = False
    retrieval_mode: RetrievalMode = "keyword"
    project_id: str | None = None
    provider: str | None = None


EvidenceSuggestionLabel = Literal[
    "potentially_supporting", "potentially_contradictory", "related_unclear"
]


class EvidenceSuggestion(ResearchInfraModel):
    """Non-canonical candidate evidence returned for explicit human review."""

    hit: RetrievalHit
    suggestion: EvidenceSuggestionLabel = "related_unclear"
    rationale: str
    model_generated: bool = False


CandidateClaimType = Literal[
    "qualitative",
    "quantitative",
    "comparative",
    "causal",
    "novelty",
    "robustness",
    "ood",
    "ablation",
    "limitation",
]


class CandidateClaim(ResearchInfraModel):
    """A model/heuristic suggestion that is not canonical until accepted."""

    id: str
    project_id: str
    source_draft: str
    start_char: int = Field(ge=0)
    end_char: int = Field(ge=0)
    original_text: str
    candidate_text: str
    claim_type: CandidateClaimType = "qualitative"
    extraction_model: str
    extracted_at: datetime = Field(default_factory=utc_now)


class NumericConsistencyResult(ResearchInfraModel):
    """Conservative comparison of a numeric claim with structured evidence."""

    status: Literal["match", "mismatch", "ambiguous", "missing"]
    message: str
    claim_value: float | None = None
    evidence_value: float | None = None
    claim_unit: str | None = None
    evidence_unit: str | None = None
    evidence_id: str | None = None


class LiteratureComparisonCell(ResearchInfraModel):
    """One evidence-cited comparison cell or an explicit insufficiency marker."""

    value: str = "Insufficient evidence"
    citations: list[AssistantCitation] = Field(default_factory=list)
    insufficient_evidence: bool = True


class LiteratureComparison(ResearchInfraModel):
    """Evidence-cited comparison over selected workspace documents."""

    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
    document_ids: list[str]
    project_id: str | None = None
    fields: list[str]
    matrix: dict[str, dict[str, LiteratureComparisonCell]]
    created_at: datetime = Field(default_factory=utc_now)


MetricValue = int | float | str | bool | None


RunStatus = Literal[
    "planned",
    "created",
    "submitted",
    "queued",
    "running",
    "completed",
    "failed",
    "cancelled",
    "interrupted",
    "imported",
    "unknown",
]


class MetricObservation(ResearchInfraModel):
    """One numeric observation in a run-grounded metric series."""

    name: str = Field(..., min_length=1)
    value: float
    step: int | None = Field(default=None, ge=0)
    epoch: float | None = Field(default=None, ge=0)
    split: str | None = None
    dataset: str | None = None
    task: str | None = None
    timestamp: datetime | None = None
    unit: str | None = None
    direction: Literal["higher", "lower"] | None = None
    source_path: str | None = None


class GitProvenance(ResearchInfraModel):
    """Read-only Git state captured when a run is created."""

    repository_root: str | None = None
    remote_url: str | None = None
    branch: str | None = None
    head_sha: str | None = None
    dirty: bool = False
    changed_files: list[str] = Field(default_factory=list)
    diff_hash: str | None = None
    patch_path: str | None = None
    submodules: dict[str, str] = Field(default_factory=dict)


class ConfigurationProvenance(ResearchInfraModel):
    """Configuration and data identifiers explicitly supplied for a run."""

    cli_arguments: list[str] = Field(default_factory=list)
    config_files: list[str] = Field(default_factory=list)
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
    environment_whitelist: dict[str, str] = Field(default_factory=dict)
    seed: int | None = None
    dataset_ids: list[str] = Field(default_factory=list)
    dataset_fingerprints: dict[str, str] = Field(default_factory=dict)
    model_id: str | None = None
    checkpoint_id: str | None = None
    baseline_id: str | None = None
    ablation_id: str | None = None
    config_family: str | None = None


class RuntimeEnvironmentProvenance(ResearchInfraModel):
    """Best-effort machine, interpreter, package, and accelerator snapshot."""

    python_version: str
    operating_system: str
    architecture: str
    hostname: str
    conda_environment: str | None = None
    python_packages: dict[str, str] = Field(default_factory=dict)
    pytorch_version: str | None = None
    cuda_runtime: str | None = None
    cuda_driver: str | None = None
    cudnn_version: str | None = None
    gpu_models: list[str] = Field(default_factory=list)
    gpu_count: int = Field(default=0, ge=0)
    gpu_memory_bytes: list[int] = Field(default_factory=list)
    cpu: str | None = None
    cpu_count: int | None = Field(default=None, ge=0)
    total_ram_bytes: int | None = Field(default=None, ge=0)


class SchedulerProvenance(ResearchInfraModel):
    """Generic scheduler fields compatible with local execution and Slurm."""

    backend: str = "local"
    job_id: str | None = None
    scheduler: str | None = None
    queue: str | None = None
    node: str | None = None
    array_job_id: str | None = None


class CheckpointMetadata(ResearchInfraModel):
    """Optional model checkpoint details for an artifact."""

    step: int | None = Field(default=None, ge=0)
    epoch: float | None = Field(default=None, ge=0)
    framework: str | None = None
    model_id: str | None = None


class ArtifactRecord(ResearchInfraModel):
    """Streaming-hashed file attributable to one exact run."""

    id: str = Field(..., min_length=1)
    run_id: str = Field(..., min_length=1)
    path: str = Field(..., min_length=1)
    type: str = "file"
    size_bytes: int = Field(ge=0)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    modified_at: datetime
    role: Literal[
        "checkpoint",
        "metrics",
        "predictions",
        "logs",
        "figure",
        "table",
        "config",
        "model_output",
        "evaluation_output",
        "other",
    ] = "other"
    media_type: str | None = None
    checkpoint: CheckpointMetadata | None = None
    changed: bool = False
    storage_backend: Literal["local", "ssh", "wandb", "mlflow", "other"] = "local"
    remote_profile_id: str | None = None
    remote_path: str | None = None
    synchronization_state: Literal[
        "metadata_only", "available_remote", "materialized", "changed", "missing", "error"
    ] = "metadata_only"
    local_materialized_path: str | None = None


class ExternalRunSource(ResearchInfraModel):
    """External origin copied into canonical ResearchInfra state at import time."""

    provider: Literal["file", "tensorboard", "wandb", "mlflow", "slurm"]
    external_id: str | None = None
    url: str | None = None
    source_path: str | None = None
    source_hash: str | None = None
    imported_at: datetime = Field(default_factory=utc_now)


class RemoteExecutionProfile(ResearchInfraModel):
    """Secret-free user preference describing a remote SSH execution target."""

    id: str = Field(..., pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
    name: str = Field(..., min_length=1)
    host: str = Field(..., min_length=1)
    username: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    scheduler: Literal["ssh", "slurm"] = "ssh"
    remote_repository_root: str = Field(..., min_length=1)
    remote_working_directory_template: str | None = None
    conda_environment: str | None = None
    setup_command: list[str] = Field(default_factory=list)
    default_partition: str | None = None
    default_account: str | None = None
    default_qos: str | None = None
    default_resources: dict[str, str] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class RemoteExecutionProvenance(ResearchInfraModel):
    """Durable local metadata needed to reconcile a remote run after restart."""

    backend: Literal["local", "ssh", "slurm", "wandb", "mlflow", "imported"] = "local"
    profile_id: str | None = None
    host: str | None = None
    remote_repository_root: str | None = None
    remote_working_directory: str | None = None
    remote_run_directory: str | None = None
    remote_manifest_path: str | None = None
    remote_pid: int | None = Field(default=None, ge=1)
    local_git: GitProvenance | None = None
    remote_git: GitProvenance | None = None
    commit_mismatch: bool = False
    remote_conda_environment: str | None = None
    connection_status: Literal["unchecked", "connected", "unavailable", "error"] = "unchecked"
    last_reconciled_at: datetime | None = None


class RunGroup(ResearchInfraModel):
    """Explicit compatible run collection used for aggregation."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    run_ids: list[str] = Field(min_length=1)
    purpose: Literal["seeds", "trials", "baseline", "ablation", "sweep"] = "trials"
    matching_dimensions: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class AggregateMetric(ResearchInfraModel):
    """Reproducible descriptive summary over an explicit run group."""

    metric: str = Field(..., min_length=1)
    run_ids: list[str] = Field(min_length=1)
    values: list[float] = Field(min_length=1)
    count: int = Field(ge=1)
    mean: float
    standard_deviation: float | None = None
    median: float
    minimum: float
    maximum: float
    confidence_interval_95: tuple[float, float] | None = None
    unit: str | None = None


class StatisticalComparison(ResearchInfraModel):
    """Conservative comparison with explicit inputs and assumptions."""

    left_run_ids: list[str] = Field(min_length=1)
    right_run_ids: list[str] = Field(min_length=1)
    metric: str
    paired: bool = False
    test: str
    assumptions: list[str] = Field(default_factory=list)
    left_count: int = Field(ge=1)
    right_count: int = Field(ge=1)
    difference: float
    relative_difference: float | None = None
    effect_size: float | None = None
    p_value: float | None = Field(default=None, ge=0, le=1)
    sufficient_sample: bool = False
    warning: str | None = None


class AnalysisSpec(ResearchInfraModel):
    """Durable analysis inputs and outputs with a source fingerprint."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    run_ids: list[str] = Field(min_length=1)
    metric: str = Field(..., min_length=1)
    filters: dict[str, Any] = Field(default_factory=dict)
    grouping: list[str] = Field(default_factory=list)
    aggregation: str = "descriptive"
    statistical_method: str | None = None
    ordering: list[str] = Field(default_factory=list)
    aggregates: dict[str, AggregateMetric] = Field(default_factory=dict)
    comparison: StatisticalComparison | None = None
    source_fingerprint: str
    generated_at: datetime = Field(default_factory=utc_now)
    stale: bool = False
    stale_reasons: list[str] = Field(default_factory=list)


class TableCellProvenance(ResearchInfraModel):
    """Raw table cell value and exact experimental contributors."""

    value: MetricValue
    display: str | None = None
    metric: str | None = None
    contributing_run_ids: list[str] = Field(default_factory=list)
    run_group_id: str | None = None
    analysis_id: str | None = None
    source_fingerprint: str | None = None
    stale: bool = False


class Baseline(ResearchInfraModel):
    """A baseline that an experiment plan should define before execution."""

    id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    description: str | None = None
    implementation_status: Literal["proposed", "defined", "implemented", "verified"] = "proposed"
    evidence: list[EvidenceLink] = Field(default_factory=list)


class Ablation(ResearchInfraModel):
    """A planned ablation axis for an experiment matrix."""

    id: str = Field(..., min_length=1)
    factor: str = Field(..., min_length=1)
    levels: list[str] = Field(default_factory=list)
    hypothesis: str | None = None
    status: Literal["proposed", "ready", "run", "dropped"] = "proposed"


class ExperimentPlan(ResearchInfraModel):
    """A project-level experiment planning artifact."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    question: str | None = None
    hypothesis: str | None = None
    baselines: list[Baseline] = Field(default_factory=list)
    ablations: list[Ablation] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    datasets: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    status: Literal["draft", "ready", "running", "completed", "archived"] = "draft"
    created_at: datetime = Field(default_factory=utc_now)


class ResultRecord(ResearchInfraModel):
    """A file-first result or metric record for a concrete run."""

    id: str = Field(..., min_length=1)
    experiment_id: str = Field(..., min_length=1)
    metrics: dict[str, MetricValue] = Field(default_factory=dict)
    artifacts: list[str] = Field(default_factory=list)
    notes: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class MetricRecord(ResearchInfraModel):
    """A single metric value grounded in an explicit run record."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    experiment_id: str = Field(..., min_length=1)
    run_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    value: MetricValue
    unit: str | None = None
    source_path: str | None = None
    evidence: list[EvidenceLink] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class TableRecord(ResearchInfraModel):
    """A table registry entry whose cells trace back to run records."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    path: str = Field(..., min_length=1)
    source_run_ids: list[str] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, MetricValue]] = Field(default_factory=list)
    cell_evidence: dict[str, list[EvidenceLink]] = Field(default_factory=dict)
    cell_provenance: dict[str, TableCellProvenance] = Field(default_factory=dict)
    analysis_id: str | None = None
    source_fingerprint: str | None = None
    export_paths: dict[str, str] = Field(default_factory=dict)
    stale: bool = False
    stale_reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    draft_occurrences: list[dict[str, Any]] = Field(default_factory=list)
    accepted_fingerprint: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class FigureRecord(ResearchInfraModel):
    """A figure registry entry with explicit inputs instead of generated claims."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    path: str = Field(..., min_length=1)
    input_run_ids: list[str] = Field(default_factory=list)
    input_paths: list[str] = Field(default_factory=list)
    analysis_id: str | None = None
    plot_type: Literal["line", "bar", "scatter", "errorbar"] | None = None
    plotting_spec: dict[str, Any] = Field(default_factory=dict)
    data_fingerprint: str | None = None
    generation_command: str | None = None
    output_artifact: ArtifactRecord | None = None
    stale: bool = False
    stale_reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    caption: str | None = None
    generation_recipe: dict[str, Any] = Field(default_factory=dict)
    draft_occurrences: list[dict[str, Any]] = Field(default_factory=list)
    accepted_artifact_hash: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class ResultBundle(ResearchInfraModel):
    """Project-local result registry summarizing run-grounded artifacts."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    metrics: list[MetricRecord] = Field(default_factory=list)
    tables: list[str] = Field(default_factory=list)
    figures: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class ClaimEvidenceLink(ResearchInfraModel):
    """A claim-to-evidence mapping used to gate drafts and results."""

    claim_id: str = Field(..., min_length=1)
    evidence: list[EvidenceLink] = Field(default_factory=list)
    status: Literal["missing", "partial", "supported", "contradicted"] = "missing"
    note: str | None = None


class Experiment(ResearchInfraModel):
    """A planned or running experiment, separate from its concrete runs."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    question: str | None = None
    hypothesis: str | None = None
    method: str | None = None
    baselines: list[str] = Field(default_factory=list)
    ablations: list[str] = Field(default_factory=list)
    datasets: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    expected_artifacts: list[str] = Field(default_factory=list)
    status: Literal["planned", "ready", "running", "completed", "blocked", "abandoned"] = "planned"
    created_at: datetime = Field(default_factory=utc_now)


class Run(ResearchInfraModel):
    """A concrete execution record for an experiment."""

    id: str = Field(..., min_length=1)
    experiment_id: str = Field(..., min_length=1)
    project_id: str | None = None
    name: str | None = None
    group_id: str | None = None
    sweep_id: str | None = None
    parent_run_id: str | None = None
    retry_of_run_id: str | None = None
    attempt_number: int = Field(default=1, ge=1)
    command: str | None = None
    argv: list[str] = Field(default_factory=list)
    safe_display_command: str | None = None
    working_directory: str | None = None
    environment_overrides: dict[str, str] = Field(default_factory=dict)
    status: RunStatus = "queued"
    seed: int | None = None
    metrics: dict[str, MetricValue] = Field(default_factory=dict)
    metric_series: list[MetricObservation] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)
    artifact_manifest: list[ArtifactRecord] = Field(default_factory=list)
    notes: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    queued_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = Field(default=None, ge=0)
    exit_code: int | None = None
    failure_reason: str | None = None
    stdout_path: str | None = None
    stderr_path: str | None = None
    pid: int | None = Field(default=None, ge=1)
    process_group_id: int | None = Field(default=None, ge=1)
    git: GitProvenance | None = None
    configuration: ConfigurationProvenance | None = None
    runtime_environment: RuntimeEnvironmentProvenance | None = None
    scheduler: SchedulerProvenance | None = None
    execution: RemoteExecutionProvenance | None = None
    external_source: ExternalRunSource | None = None
    record_fingerprint: str | None = None
    stale: bool = False
    stale_reasons: list[str] = Field(default_factory=list)


class Draft(ResearchInfraModel):
    """A paper, report, or submission draft linked back to evidence."""

    id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    project_id: str | None = None
    venue: str | None = None
    status: Literal[
        "outline",
        "drafting",
        "internal_review",
        "anonymous_submission",
        "rebuttal",
        "revision",
        "camera_ready",
        "arxiv",
        "submitted",
        "archived",
    ] = "outline"
    sections: list[str] = Field(default_factory=list)
    claims: list[str] = Field(default_factory=list)
    evidence: list[EvidenceLink] = Field(default_factory=list)
    path: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


DraftPatchStatus = Literal[
    "proposed", "accepted", "rejected", "superseded", "insufficient_evidence"
]


class DraftPatch(ResearchInfraModel):
    """Durable, reviewable proposal for an assisted paper edit."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    target_file: str = Field(..., min_length=1)
    target_section_id: str | None = None
    start_char: int = Field(ge=0)
    end_char: int = Field(ge=0)
    original_hash: str = Field(..., min_length=64, max_length=64)
    original_text: str
    proposed_text: str
    action: Literal[
        "draft_section",
        "rewrite",
        "expand_from_evidence",
        "condense",
        "related_work",
        "experiment_description",
        "result_paragraph",
        "limitations",
        "rebuttal",
        "manual",
    ]
    instruction: str | None = None
    model_provider: str
    grounding_evidence_ids: list[str] = Field(default_factory=list)
    grounding_claim_ids: list[str] = Field(default_factory=list)
    grounding_experiment_ids: list[str] = Field(default_factory=list)
    grounding_citation_keys: list[str] = Field(default_factory=list)
    concern_ids: list[str] = Field(default_factory=list)
    generated_at: datetime = Field(default_factory=utc_now)
    status: DraftPatchStatus = "proposed"
    decided_at: datetime | None = None
    uncertainty: str | None = None


class ClaimDraftLink(ResearchInfraModel):
    """First-class mapping from one canonical claim into paper prose."""

    claim_id: str = Field(..., min_length=1)
    draft_file: str = Field(..., min_length=1)
    section_id: str | None = None
    start_char: int | None = Field(default=None, ge=0)
    end_char: int | None = Field(default=None, ge=0)
    claim_wording: str = Field(..., min_length=1)
    matched_text: str | None = None
    match_status: Literal["exact", "diverged", "missing"] = "missing"
    evidence_status: Literal[
        "supported", "partial", "missing", "contradicted", "needs_human_verification"
    ] = "missing"
    numeric_status: Literal["match", "mismatch", "ambiguous", "missing"] = "missing"
    stale: bool = False
    stale_reasons: list[str] = Field(default_factory=list)
    checked_at: datetime = Field(default_factory=utc_now)


class CitationOccurrence(ResearchInfraModel):
    """One parsed in-text citation and its nearby context."""

    relative_path: str = Field(..., min_length=1)
    section_id: str | None = None
    start_char: int = Field(ge=0)
    end_char: int = Field(ge=0)
    context: str
    evidence_ids: list[str] = Field(default_factory=list)


class CitationRecord(ResearchInfraModel):
    """Citation registry entry grounded in an existing workspace source."""

    key: str = Field(..., pattern=r"^[A-Za-z0-9][A-Za-z0-9:._+-]{0,127}$")
    source_id: str = Field(..., min_length=1)
    bibtex: str = Field(..., min_length=1)
    doi: str | None = None
    arxiv_id: str | None = None
    title: str | None = None
    authors: list[str] = Field(default_factory=list)
    year: int | None = Field(default=None, ge=0)
    occurrences: list[CitationOccurrence] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class VenueProfile(ResearchInfraModel):
    """Versioned, source-attributed paper and submission requirements."""

    id: str = Field(..., pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
    display_name: str = Field(..., min_length=1)
    source: str = Field(..., min_length=1)
    template_name: str | None = None
    template_version: str | None = None
    template_paths: list[str] = Field(default_factory=list)
    anonymous_required: bool | None = None
    page_limit: int | None = Field(default=None, ge=1)
    references_count_toward_limit: bool | None = None
    appendix_policy: str | None = None
    supplementary_policy: str | None = None
    checklist_requirements: list[str] = Field(default_factory=list)
    required_sections: list[str] = Field(default_factory=list)
    formatting_hints: list[str] = Field(default_factory=list)
    submission_phases: list[PaperPhase] = Field(default_factory=list)
    requirements_verified: bool = False


PaperCheckStatus = Literal["pass", "warning", "error", "needs_human_verification", "unavailable"]


class PaperCheckFinding(ResearchInfraModel):
    """Navigable finding from the consolidated paper checker."""

    id: str = Field(..., min_length=1)
    category: Literal[
        "Evidence",
        "Claims",
        "Experiments",
        "Numbers",
        "Citations",
        "Tables",
        "Figures",
        "Structure",
        "Terminology",
        "Anonymity",
        "Build",
        "Venue",
    ]
    status: PaperCheckStatus
    message: str = Field(..., min_length=1)
    relative_path: str | None = None
    section_id: str | None = None
    object_id: str | None = None
    start_char: int | None = Field(default=None, ge=0)


class PaperCheckReport(ResearchInfraModel):
    """One reproducible consolidated check result."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    paper_id: str = Field(..., min_length=1)
    phase: PaperPhase
    venue_profile_id: str
    source_fingerprint: str = Field(..., min_length=64, max_length=64)
    findings: list[PaperCheckFinding] = Field(default_factory=list)
    generated_at: datetime = Field(default_factory=utc_now)


class PaperBuildRecord(ResearchInfraModel):
    """Fixed-command LaTeX build result with bounded diagnostics."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    source_file: str
    tool: Literal["latexmk", "pdflatex", "unavailable"]
    status: Literal["succeeded", "failed", "unavailable"]
    command: list[str] = Field(default_factory=list)
    log_path: str
    pdf_path: str | None = None
    pdf_sha256: str | None = None
    duration_seconds: float = Field(ge=0)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    built_at: datetime = Field(default_factory=utc_now)


class SubmissionFileFingerprint(ResearchInfraModel):
    """Small snapshot pointer; canonical content remains in normal source files."""

    relative_path: str
    sha256: str = Field(..., min_length=64, max_length=64)
    size_bytes: int = Field(ge=0)
    snapshot_copy: str | None = None


class SubmissionSnapshot(ResearchInfraModel):
    """Immutable-ish submission boundary with hashes for every selected component."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    paper_id: str = Field(..., min_length=1)
    phase: Literal["anonymous_submission", "rebuttal", "camera_ready", "arxiv"]
    venue_profile_id: str
    source_files: list[SubmissionFileFingerprint] = Field(default_factory=list)
    bibliography_fingerprint: str | None = None
    figure_fingerprints: dict[str, str] = Field(default_factory=dict)
    table_fingerprints: dict[str, str] = Field(default_factory=dict)
    claim_fingerprints: dict[str, str] = Field(default_factory=dict)
    check_report_id: str | None = None
    check_fingerprint: str | None = None
    generated_pdf: SubmissionFileFingerprint | None = None
    git_commit: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class ReviewConcern(ResearchInfraModel):
    """Atomic, human-accepted reviewer concern with complete response provenance."""

    id: str = Field(..., min_length=1)
    reviewer_label: str = Field(..., min_length=1)
    text: str = Field(..., min_length=1)
    category: str = "general"
    severity: Literal["note", "minor", "major", "blocking"] = "note"
    priority: int = Field(default=3, ge=0, le=3)
    status: Literal[
        "open",
        "investigating",
        "experiment_required",
        "revision_required",
        "answered",
        "resolved",
        "intentionally_not_changed",
    ] = "open"
    section_id: str | None = None
    claim_ids: list[str] = Field(default_factory=list)
    experiment_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    planned_action: str | None = None
    response: str | None = None
    resolved: bool = False


class PaperReview(ResearchInfraModel):
    """Durable imported review without inferred reviewer identity."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    reviewer_label: str = Field(..., min_length=1)
    overall_review: str
    source_format: Literal["text", "markdown", "json"] = "text"
    concerns: list[ReviewConcern] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class RevisionRecord(ResearchInfraModel):
    """Accepted paper edit linked to a snapshot and/or reviewer concern."""

    id: str = Field(..., min_length=1)
    project_id: str = Field(..., min_length=1)
    patch_id: str | None = None
    relative_path: str
    old_hash: str
    new_hash: str
    concern_ids: list[str] = Field(default_factory=list)
    snapshot_id: str | None = None
    accepted_at: datetime = Field(default_factory=utc_now)


class ReviewComment(ResearchInfraModel):
    """A structured review comment that can target a draft section or claim."""

    target: str | None = None
    severity: Literal["note", "minor", "major", "blocking"] = "note"
    text: str = Field(..., min_length=1)


class Review(ResearchInfraModel):
    """A human or agent review of a draft or research artifact."""

    id: str = Field(..., min_length=1)
    draft_id: str | None = None
    reviewer: str = Field(..., min_length=1)
    summary: str | None = None
    decision: Literal["accept", "revise", "reject", "no_decision"] = "no_decision"
    comments: list[ReviewComment] = Field(default_factory=list)
    checklist: dict[str, bool] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


AgentTaskStatus = Literal[
    "queued",
    "blocked",
    "ready",
    "running",
    "waiting_for_agent",
    "waiting_for_human",
    "verifying",
    "needs_review",
    "completed",
    "failed",
    "cancelled",
]

AgentTaskType = Literal[
    "coding",
    "experiment",
    "writing",
    "review",
    "latex",
    "literature",
    "analysis",
    "claim",
    "planning",
]

AgentCapability = Literal[
    "read_files",
    "edit_files",
    "execute_commands",
    "git",
    "model_calls",
    "long_running",
    "streaming",
    "resume",
    "remote",
]


class AgentRepositoryScope(ResearchInfraModel):
    """Explicit repository boundary for coding work."""

    relative_path: str | None = None
    source_branch: str | None = None
    base_sha: str | None = None
    target_branch: str | None = None
    protected_branches: list[str] = Field(default_factory=lambda: ["main", "master"])


class AgentRemoteExperimentScope(ResearchInfraModel):
    """References to the existing experiment runtime rather than a second executor."""

    experiment_id: str | None = None
    remote_profile_id: str | None = None
    run_id: str | None = None


class AgentContextSelection(ResearchInfraModel):
    """User-reviewed selection used to build a bounded context bundle."""

    object_ids: list[str] = Field(default_factory=list)
    relative_paths: list[str] = Field(default_factory=list)
    include_project_summary: bool = True
    include_claims: bool = False
    include_runs: bool = False
    include_paper_sections: bool = False
    include_review_concerns: bool = False
    include_task_history: bool = False


class AgentBudget(ResearchInfraModel):
    """Optional limits; unavailable usage remains unavailable."""

    max_attempts: int = Field(default=1, ge=1, le=20)
    timeout_seconds: int = Field(default=1800, ge=1, le=86_400)
    token_budget: int | None = Field(default=None, ge=1)
    cost_budget_usd: float | None = Field(default=None, ge=0)


class AgentRetryPolicy(ResearchInfraModel):
    """Retry behavior without overwriting prior attempts."""

    refresh_context: bool = False
    allow_revised_instruction: bool = True
    retry_failed_dependencies: bool = False


class AgentExecutionPolicy(ResearchInfraModel):
    """Auditable execution boundary; coding defaults resolve to a Git worktree."""

    isolation: Literal["automatic", "project", "git_worktree"] = "automatic"
    command_mode: Literal["explicit_argv"] = "explicit_argv"
    require_clean_repository: bool = True


class AgentApprovalPolicy(ResearchInfraModel):
    """Visible gates for potentially consequential actions."""

    before_execution: bool = True
    before_commands: bool = True
    before_patch_acceptance: bool = True
    before_experiment_submission: bool = True
    before_writing_acceptance: bool = True
    before_claim_acceptance: bool = True
    propagate_cancellation: bool = False


class AgentVerificationPolicy(ResearchInfraModel):
    """Declared checks run after an agent claims completion."""

    commands: list[list[str]] = Field(default_factory=list)
    required_files: list[str] = Field(default_factory=list)
    schema_files: list[str] = Field(default_factory=list)
    researchinfra_checks: list[str] = Field(default_factory=list)
    require_all: bool = True


class AgentOutputPolicy(ResearchInfraModel):
    """Controls how reviewed output may affect a repository or canonical state."""

    proposal_only: bool = True
    integration: Literal["keep_branch", "create_commit", "merge_feature_branch"] = "keep_branch"
    target_branch: str | None = None
    allow_github_pr: bool = False


class AgentStatusHistoryEntry(ResearchInfraModel):
    """Durable task transition."""

    status: AgentTaskStatus
    reason: str | None = None
    attempt_id: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class AgentAttemptSummary(ResearchInfraModel):
    """Small reference retained on the task; full attempts are separate files."""

    attempt_id: str
    number: int = Field(ge=1)
    status: Literal["queued", "running", "completed", "failed", "cancelled", "interrupted"]
    backend: str
    created_at: datetime = Field(default_factory=utc_now)


class AgentTask(ResearchInfraModel):
    """Backward-compatible durable task in a reviewed research DAG."""

    id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    task_type: AgentTaskType | None = None
    project_id: str | None = None
    parent_task_id: str | None = None
    dependency_ids: list[str] = Field(default_factory=list)
    child_task_ids: list[str] = Field(default_factory=list)
    priority: int = Field(default=50, ge=0, le=100)
    owner: str = "researcher"
    backend: str = Field(..., min_length=1)
    suggested_backend: str | None = None
    model: str | None = None
    capability_requirements: list[AgentCapability] = Field(default_factory=list)
    workspace_scope: list[str] = Field(default_factory=list)
    repository_scope: AgentRepositoryScope | None = None
    remote_experiment_scope: AgentRemoteExperimentScope | None = None
    context_selection: AgentContextSelection = Field(default_factory=AgentContextSelection)
    context_bundle_id: str | None = None
    context_files: list[str] = Field(default_factory=list)
    expected_outputs: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    safe_commands: list[str] = Field(default_factory=list)
    verification_commands: list[str] = Field(default_factory=list)
    execution_policy: AgentExecutionPolicy = Field(default_factory=AgentExecutionPolicy)
    budget: AgentBudget = Field(default_factory=AgentBudget)
    retry_policy: AgentRetryPolicy = Field(default_factory=AgentRetryPolicy)
    approval_policy: AgentApprovalPolicy = Field(default_factory=AgentApprovalPolicy)
    verification_policy: AgentVerificationPolicy = Field(default_factory=AgentVerificationPolicy)
    output_policy: AgentOutputPolicy = Field(default_factory=AgentOutputPolicy)
    prompt: str | None = None
    status: AgentTaskStatus = "queued"
    status_history: list[AgentStatusHistoryEntry] = Field(default_factory=list)
    attempt_history: list[AgentAttemptSummary] = Field(default_factory=list)
    current_attempt_id: str | None = None
    cancellation_requested: bool = False
    dependency_override: bool = False
    blocked_reason: str | None = None
    inputs: dict[str, Any] = Field(default_factory=dict)
    outputs: dict[str, Any] = Field(default_factory=dict)
    requires_human_approval: bool = True
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None


class AgentContextFile(ResearchInfraModel):
    """Fingerprint and bounded content for one context file."""

    relative_path: str
    sha256: str = Field(min_length=64, max_length=64)
    size_bytes: int = Field(ge=0)
    provenance: str
    content: str | None = None
    truncated: bool = False


class AgentContextObject(ResearchInfraModel):
    """Canonical object included in a context bundle."""

    object_id: str
    object_type: str
    provenance: str
    content: dict[str, Any] = Field(default_factory=dict)


class AgentContextBundle(ResearchInfraModel):
    """Exact, inspectable research context delivered to one attempt."""

    id: str
    task_id: str
    project_id: str
    included_object_ids: list[str] = Field(default_factory=list)
    objects: list[AgentContextObject] = Field(default_factory=list)
    files: list[AgentContextFile] = Field(default_factory=list)
    provenance: list[str] = Field(default_factory=list)
    redactions: list[str] = Field(default_factory=list)
    fingerprint: str = Field(min_length=64, max_length=64)
    generated_at: datetime = Field(default_factory=utc_now)


class AgentBackendReadiness(ResearchInfraModel):
    """Honest capability and configuration report for an adapter."""

    backend: str
    available: bool
    configured: bool
    executable: str | None = None
    version: str | None = None
    capabilities: list[AgentCapability] = Field(default_factory=list)
    message: str


class AgentVerificationResult(ResearchInfraModel):
    """One typed verification outcome."""

    id: str
    kind: Literal[
        "command",
        "file_exists",
        "schema",
        "unit_test",
        "researchinfra",
        "experiment",
        "paper",
        "custom",
    ]
    label: str
    passed: bool
    status: Literal["passed", "failed", "unavailable", "skipped"]
    command: list[str] = Field(default_factory=list)
    exit_code: int | None = None
    stdout: str | None = None
    stderr: str | None = None
    duration_seconds: float | None = None


class AgentVerificationReport(ResearchInfraModel):
    """Verification is distinct from agent completion and human acceptance."""

    id: str
    task_id: str
    attempt_id: str
    passed: bool
    results: list[AgentVerificationResult] = Field(default_factory=list)
    fingerprint: str = Field(min_length=64, max_length=64)
    created_at: datetime = Field(default_factory=utc_now)


class AgentAttempt(ResearchInfraModel):
    """Immutable-history execution attempt."""

    id: str
    task_id: str
    project_id: str
    number: int = Field(ge=1)
    backend: str
    backend_version: str | None = None
    model: str | None = None
    status: Literal["queued", "running", "completed", "failed", "cancelled", "interrupted"]
    context_bundle_id: str
    context_fingerprint: str = Field(min_length=64, max_length=64)
    prompt_fingerprint: str = Field(min_length=64, max_length=64)
    invocation: list[str] = Field(default_factory=list)
    task_branch: str | None = None
    worktree_locator: str | None = None
    log_path: str | None = None
    output: dict[str, Any] = Field(default_factory=dict)
    output_paths: list[str] = Field(default_factory=list)
    patch_id: str | None = None
    verification_report_id: str | None = None
    agent_claimed_complete: bool = False
    token_usage: int | None = None
    cost_usd: float | None = None
    usage_available: bool = False
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = None
    created_at: datetime = Field(default_factory=utc_now)


class AgentEvent(ResearchInfraModel):
    """Compact durable event; large output stays in bounded logs."""

    id: str
    sequence: int = Field(ge=1)
    task_id: str
    attempt_id: str | None = None
    type: Literal[
        "queued",
        "started",
        "status",
        "log",
        "tool_action",
        "file_changed",
        "verification",
        "approval_requested",
        "approval_granted",
        "approval_rejected",
        "completed",
        "failed",
        "cancelled",
        "handoff",
    ]
    message: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


class AgentApprovalGate(ResearchInfraModel):
    """Hash-bound human decision for one consequential action."""

    id: str
    task_id: str
    attempt_id: str | None = None
    kind: Literal["execution", "command", "patch", "writing_patch", "experiment", "claim"]
    object_id: str | None = None
    payload_hash: str = Field(min_length=64, max_length=64)
    policy: str
    status: Literal["pending", "approved", "rejected", "stale"] = "pending"
    requested_at: datetime = Field(default_factory=utc_now)
    decided_at: datetime | None = None
    decided_by: str | None = None
    note: str | None = None


class AgentPatchFile(ResearchInfraModel):
    """Changed-file summary for a coding patch."""

    path: str
    additions: int = Field(default=0, ge=0)
    deletions: int = Field(default=0, ge=0)
    status: str = "modified"


class AgentPatchArtifact(ResearchInfraModel):
    """Reviewable, hash-bound coding output."""

    id: str
    task_id: str
    attempt_id: str
    repository: str
    task_branch: str
    base_sha: str = Field(min_length=7)
    resulting_sha: str | None = None
    files: list[AgentPatchFile] = Field(default_factory=list)
    additions: int = Field(default=0, ge=0)
    deletions: int = Field(default=0, ge=0)
    diff_path: str
    diff_hash: str = Field(min_length=64, max_length=64)
    verification_report_id: str | None = None
    status: Literal["proposed", "accepted", "rejected", "revision_requested", "stale"] = "proposed"
    created_at: datetime = Field(default_factory=utc_now)
    decided_at: datetime | None = None


class AgentHandoff(ResearchInfraModel):
    """Structured bounded handoff, never a raw conversation transcript."""

    id: str
    source_task_id: str
    target_task_id: str
    target_backend: str | None = None
    summary: str
    artifact_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    unresolved_issues: list[str] = Field(default_factory=list)
    verification_status: Literal["passed", "failed", "unavailable", "not_run"] = "not_run"
    recommended_next_action: str
    created_at: datetime = Field(default_factory=utc_now)


class Skill(ResearchInfraModel):
    """A reusable research workflow prompt with metadata."""

    name: str = Field(..., min_length=1)
    category: str = "general"
    description: str = Field(..., min_length=1)
    input_type: str = "text"
    output_type: str = "markdown"
    required_context: list[str] = Field(default_factory=list)
    recommended_model: str = "optional"
    version: str = "0.1"
    author: str | None = None
    tags: list[str] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    recommended_model_tier: str = "optional"
    prompt_template: str = Field(..., min_length=1)
    origin: Literal["built-in", "workspace"] = "built-in"


ProviderKind = Literal[
    "openai-compatible",
    "litellm",
    "ollama",
    "anthropic",
    "openrouter",
    "vllm",
]


class ModelProviderConfig(ResearchInfraModel):
    """Configuration for a model provider without embedding credentials."""

    id: str = Field(..., min_length=1)
    provider: ProviderKind
    model: str | None = None
    base_url: str | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    parameters: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = False


BackendKind = Literal["manual", "shell", "api", "codex", "claude-code", "openhands", "openclaw"]


class AgentBackendConfig(ResearchInfraModel):
    """Configuration for an agent backend adapter."""

    id: str = Field(..., min_length=1)
    backend: BackendKind
    model_provider_id: str | None = None
    command: list[str] = Field(default_factory=list)
    working_directory: str | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    endpoint: HttpUrl | None = None
    token_environment_variable: str | None = None
    capabilities: list[AgentCapability] = Field(default_factory=list)
    timeout_seconds: int = Field(default=1800, ge=1, le=86_400)
    enabled: bool = False


class WorkspaceConfig(ResearchInfraModel):
    """Top-level ResearchInfra workspace configuration."""

    model_config = ConfigDict(extra="allow", validate_assignment=True)

    schema_version: str = "0.2"
    name: str = Field(..., min_length=1)
    description: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    directories: dict[str, str] = Field(default_factory=dict)
    model_providers: list[ModelProviderConfig] = Field(default_factory=list)
    model_defaults: dict[str, str] = Field(default_factory=dict)
    agent_backends: list[AgentBackendConfig] = Field(default_factory=list)
