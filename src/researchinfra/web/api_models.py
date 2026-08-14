"""Typed HTTP contracts for the versioned Workbench API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from researchinfra.schemas import (
    CandidateClaim,
    EvidenceKind,
    LiteratureComparison,
    Project,
    RetrievalMode,
)


class ApiErrorDetail(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ApiErrorResponse(BaseModel):
    error: ApiErrorDetail


class HealthResponse(BaseModel):
    status: Literal["ok"]
    workspace: str
    index: dict[str, Any]


class WorkspaceResponse(BaseModel):
    name: str
    description: str | None
    schema_version: str
    package_version: str
    workspace_path: str


class ObjectResponse(BaseModel):
    item: Any


class CollectionResponse(BaseModel):
    items: list[Any]
    total: int


class DashboardResponse(BaseModel):
    active_projects: list[dict[str, Any]]
    unprocessed_inbox: list[dict[str, Any]]
    running_or_failed_runs: list[dict[str, Any]]
    claim_attention: list[dict[str, Any]]
    agent_review: list[dict[str, Any]]
    submission_blockers: list[dict[str, Any]]
    recent_changes: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    imports: dict[str, Any]
    experiment_attention: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)


class WorkspaceCreateRequest(BaseModel):
    path: str = Field(min_length=1)
    name: str | None = None


class WorkspaceOpenRequest(BaseModel):
    path: str = Field(min_length=1)


class OnboardingUpdateRequest(BaseModel):
    completed: bool


class PluginConfigurationRequest(BaseModel):
    workspace: dict[str, Any] = Field(default_factory=dict)
    user: dict[str, Any] = Field(default_factory=dict)
    secret_environment: dict[str, str] = Field(default_factory=dict)


class MigrationApplyRequest(BaseModel):
    confirmed: bool = False


class BackupCreateRequest(BaseModel):
    output: str = Field(min_length=1)
    include_pdfs: bool = False
    include_artifacts: bool = False
    confirmed: bool = False


class RestorePreviewRequest(BaseModel):
    archive: str = Field(min_length=1)
    destination: str = Field(min_length=1)


class RestoreApplyRequest(RestorePreviewRequest):
    overwrite: bool = False
    migrate: bool = False
    confirmed: bool = False


class BibliographyImportRequest(BaseModel):
    content: str = Field(min_length=1)
    filename: str = "bibliography.bib"


class RemoteIdentifiersRequest(BaseModel):
    values: list[str] = Field(min_length=1)
    download_pdf: bool = False


class UrlImportRequest(BaseModel):
    url: str = Field(min_length=1)
    download: bool = False


class ImportCandidateUpdateRequest(BaseModel):
    selected: bool | None = None
    title: str | None = None
    authors: list[str] | None = None
    year: int | None = Field(default=None, ge=0)
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    url: str | None = None
    abstract: str | None = None
    keywords: list[str] | None = None
    tags: list[str] | None = None
    citation_key: str | None = None
    duplicate_action: Literal["skip", "merge", "distinct"] | None = None
    replace_fields: list[str] | None = None
    project_id: str | None = None
    download_pdf: bool | None = None

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class SearchResponse(BaseModel):
    query: str
    items: list[dict[str, Any]]
    total: int
    requested_mode: RetrievalMode = "keyword"
    effective_mode: RetrievalMode = "keyword"
    warnings: list[str] = Field(default_factory=list)
    semantic_available: bool = False


class AssistantAskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=10_000)
    project_id: str | None = None
    mode: RetrievalMode = "hybrid"
    limit: int = Field(default=8, ge=1, le=30)
    context_questions: list[str] = Field(default_factory=list, max_length=3)


class EvidenceSuggestionRequest(BaseModel):
    claim_text: str = Field(min_length=1)
    limit: int = Field(default=12, ge=1, le=50)


class CandidateClaimExtractionRequest(BaseModel):
    relative_path: str = Field(min_length=1)


class CandidateClaimAcceptanceRequest(BaseModel):
    candidate: CandidateClaim


class NumericClaimCheckRequest(BaseModel):
    claim_text: str = Field(min_length=1)
    structured_evidence: list[dict[str, Any]] = Field(default_factory=list)


class LiteratureComparisonRequest(BaseModel):
    document_ids: list[str] = Field(min_length=2, max_length=20)
    project_id: str | None = None


class LiteratureComparisonSaveRequest(BaseModel):
    comparison: LiteratureComparison


class SourceCreateRequest(BaseModel):
    target: str = Field(min_length=1)
    source_type: Literal["paper", "blog", "repo", "note", "web", "unknown"] = "unknown"
    title: str | None = None
    tags: list[str] = Field(default_factory=list)


class ProjectCreateRequest(BaseModel):
    name: str = Field(min_length=1)
    from_idea: str | None = None
    from_paper: str | None = None
    from_reading: str | None = None


class ProjectUpdateRequest(BaseModel):
    title: str | None = None
    description: str | None = None
    thesis: str | None = None
    research_question: str | None = None
    motivation: str | None = None
    status: Literal["planning", "active", "paused", "submitted", "archived"] | None = None
    open_questions: list[str] | None = None
    decisions: list[str] | None = None
    risks: list[str] | None = None
    next_actions: list[str] | None = None
    target_venue: str | None = None
    owner: str | None = None

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class RunCreateRequest(BaseModel):
    experiment_id: str = Field(min_length=1)
    metrics: dict[str, int | float | str | bool | None] = Field(default_factory=dict)


class RunLaunchRequest(BaseModel):
    experiment_id: str = Field(min_length=1)
    argv: list[str] = Field(min_length=1, max_length=256)
    working_directory: str = Field(min_length=1)
    confirmed: bool = False
    run_id: str | None = None
    name: str | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    environment_whitelist: list[str] = Field(default_factory=list)
    config_files: list[str] = Field(default_factory=list)
    seed: int | None = None
    dataset_ids: list[str] = Field(default_factory=list)
    dataset_fingerprints: dict[str, str] = Field(default_factory=dict)
    model_id: str | None = None
    checkpoint_id: str | None = None
    baseline_id: str | None = None
    ablation_id: str | None = None
    config_family: str | None = None
    group_id: str | None = None
    metrics_paths: list[str] = Field(default_factory=list)
    artifact_paths: list[str] = Field(default_factory=list)
    capture_patch: bool = False
    wait: bool = False


class ConfirmedRequest(BaseModel):
    confirmed: bool = False


class RunFilePreviewRequest(BaseModel):
    experiment_id: str = Field(min_length=1)
    path: str = Field(min_length=1)
    mapping: dict[str, str] | None = None


class RunFileImportRequest(RunFilePreviewRequest):
    run_id: str = Field(min_length=1)
    confirmed: bool = False
    artifact_paths: list[str] = Field(default_factory=list)


class ArtifactRefreshRequest(BaseModel):
    paths: list[str] = Field(min_length=1)


class TensorBoardImportRequest(BaseModel):
    experiment_id: str = Field(min_length=1)
    path: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    selected_tags: list[str] = Field(min_length=1)
    confirmed: bool = False


class WandbPreviewRequest(BaseModel):
    reference: str = Field(min_length=1)
    history_metrics: list[str] = Field(default_factory=list)


class WandbImportRequest(WandbPreviewRequest):
    experiment_id: str = Field(min_length=1)
    external_run_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    confirmed: bool = False


class MlflowPreviewRequest(BaseModel):
    experiment_ids: list[str] = Field(min_length=1)
    tracking_uri: str | None = None


class MlflowImportRequest(MlflowPreviewRequest):
    experiment_id: str = Field(min_length=1)
    external_run_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    confirmed: bool = False


class RunGroupRequest(BaseModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    run_ids: list[str] = Field(min_length=1)
    purpose: Literal["seeds", "trials", "baseline", "ablation", "sweep"] = "trials"
    matching_dimensions: list[str] = Field(default_factory=list)


class AggregateRequest(BaseModel):
    run_ids: list[str] = Field(min_length=1)
    metric: str = Field(min_length=1)


class ComparisonRequest(BaseModel):
    left_run_ids: list[str] = Field(min_length=1)
    right_run_ids: list[str] = Field(min_length=1)
    metric: str = Field(min_length=1)
    paired: bool = False
    assumptions: list[str] = Field(default_factory=list)


class AnalysisCreateRequest(BaseModel):
    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    run_ids: list[str] = Field(min_length=1)
    metric: str = Field(min_length=1)
    filters: dict[str, Any] = Field(default_factory=dict)
    grouping: list[str] = Field(default_factory=list)
    aggregation: str = "descriptive"
    statistical_method: str | None = None
    ordering: list[str] = Field(default_factory=list)
    left_run_ids: list[str] = Field(default_factory=list)
    right_run_ids: list[str] = Field(default_factory=list)
    paired: bool = False


class TableGenerateRequest(BaseModel):
    analysis_id: str = Field(min_length=1)
    table_id: str = Field(min_length=1)
    title: str = Field(min_length=1)


class FigureGenerateRequest(BaseModel):
    analysis_id: str = Field(min_length=1)
    figure_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    plot_type: Literal["line", "bar", "scatter", "errorbar"]


class SlurmScriptRequest(BaseModel):
    run_id: str = Field(min_length=1)
    argv: list[str] = Field(min_length=1)
    working_directory: str = Field(min_length=1)
    options: dict[str, str] = Field(default_factory=dict)


class SlurmSubmitRequest(BaseModel):
    run_id: str = Field(min_length=1)
    script_path: str = Field(min_length=1)
    confirmed: bool = False


class RemoteProfileRequest(BaseModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    host: str = Field(min_length=1)
    username: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    scheduler: Literal["ssh", "slurm"] = "ssh"
    remote_repository_root: str = Field(min_length=1)
    remote_working_directory_template: str | None = None
    conda_environment: str | None = None
    setup_command: list[str] = Field(default_factory=list)
    default_partition: str | None = None
    default_account: str | None = None
    default_qos: str | None = None
    default_resources: dict[str, str] = Field(default_factory=dict)


class RemoteInspectRequest(BaseModel):
    profile_id: str = Field(min_length=1)
    local_working_directory: str = "."
    remote_working_directory: str | None = None


class RemoteSubmitRequest(BaseModel):
    experiment_id: str = Field(min_length=1)
    profile_id: str = Field(min_length=1)
    argv: list[str] = Field(min_length=1, max_length=256)
    confirmed: bool = False
    run_id: str | None = None
    name: str | None = None
    remote_working_directory: str | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    seed: int | None = None
    dataset_ids: list[str] = Field(default_factory=list)
    dataset_fingerprints: dict[str, str] = Field(default_factory=dict)
    model_id: str | None = None
    checkpoint_id: str | None = None
    baseline_id: str | None = None
    ablation_id: str | None = None
    config_family: str | None = None
    metrics_paths: list[str] = Field(default_factory=list)
    artifact_paths: list[str] = Field(default_factory=list)
    slurm_options: dict[str, str] = Field(default_factory=dict)


class RemoteMetricRefreshRequest(BaseModel):
    remote_path: str = Field(min_length=1)


class RemoteArtifactFetchRequest(BaseModel):
    confirmed: bool = False
    max_bytes: int = Field(default=100 * 1024 * 1024, ge=1, le=100 * 1024 * 1024)


class EvidenceCreateRequest(BaseModel):
    source_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    section: str | None = None
    chunk_id: str | None = None
    start_char: int | None = Field(default=None, ge=0)
    end_char: int | None = Field(default=None, ge=0)
    note: str | None = None
    tags: list[str] = Field(default_factory=list)
    project_ids: list[str] = Field(default_factory=list)


class ClaimCreateRequest(BaseModel):
    text: str = Field(min_length=1)
    status: Literal["hypothesis", "supported", "challenged", "retracted", "unknown"] = "hypothesis"
    owner: str | None = None


class ClaimUpdateRequest(BaseModel):
    text: str | None = None
    status: Literal["hypothesis", "supported", "challenged", "retracted", "unknown"] | None = None
    owner: str | None = None
    open_questions: list[str] | None = None

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class EvidenceAttachmentRequest(BaseModel):
    kind: EvidenceKind
    reference: str = Field(min_length=1)
    relationship: Literal["supports", "partial", "contradicts", "related"] = "supports"
    note: str | None = None


class DraftUpdateRequest(BaseModel):
    content: str
    expected_hash: str = Field(min_length=64, max_length=64)


class AgentTaskCreateRequest(BaseModel):
    task_type: Literal[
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
    title: str = Field(min_length=1)
    backend: str = Field(default="manual", min_length=1)
    prompt: str | None = None
    dependency_ids: list[str] = Field(default_factory=list)
    parent_task_id: str | None = None
    priority: int = Field(default=50, ge=0, le=100)
    owner: str = Field(default="researcher", min_length=1)
    model: str | None = None
    workspace_scope: list[str] = Field(default_factory=list)
    context_selection: dict[str, Any] = Field(default_factory=dict)
    repository_scope: dict[str, Any] | None = None
    remote_experiment_scope: dict[str, Any] | None = None
    capability_requirements: list[str] = Field(default_factory=list)
    expected_outputs: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    safe_commands: list[str] = Field(default_factory=list)
    execution_policy: dict[str, Any] = Field(default_factory=dict)
    verification_policy: dict[str, Any] = Field(default_factory=dict)
    output_policy: dict[str, Any] = Field(default_factory=dict)
    budget: dict[str, Any] = Field(default_factory=dict)
    approval_policy: dict[str, Any] = Field(default_factory=dict)
    retry_policy: dict[str, Any] = Field(default_factory=dict)
    inputs: dict[str, Any] = Field(default_factory=dict)


class AgentTaskUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1)
    prompt: str | None = None
    priority: int | None = Field(default=None, ge=0, le=100)
    owner: str | None = Field(default=None, min_length=1)
    backend: str | None = Field(default=None, min_length=1)
    model: str | None = None
    context_selection: dict[str, Any] | None = None
    capability_requirements: list[str] | None = None
    expected_outputs: list[str] | None = None
    constraints: list[str] | None = None
    safe_commands: list[str] | None = None
    execution_policy: dict[str, Any] | None = None
    verification_policy: dict[str, Any] | None = None
    output_policy: dict[str, Any] | None = None
    budget: dict[str, Any] | None = None
    approval_policy: dict[str, Any] | None = None
    retry_policy: dict[str, Any] | None = None
    inputs: dict[str, Any] | None = None

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class AgentDependencyRequest(BaseModel):
    dependency_id: str = Field(min_length=1)


class AgentPlanRequest(BaseModel):
    goal: str = Field(min_length=1)
    tasks: list[dict[str, Any]] = Field(min_length=1)


class AgentScheduleRequest(BaseModel):
    execute_ready: bool = False


class AgentStartRequest(BaseModel):
    confirmed: bool = False
    asynchronous: bool = True
    refresh_context: bool = False
    revised_instruction: str | None = None


class AgentCancelRequest(BaseModel):
    propagate: bool | None = None


class AgentRetryRequest(BaseModel):
    confirmed: bool = False
    asynchronous: bool = True
    refresh_context: bool = False
    revised_instruction: str | None = None


class AgentApprovalDecisionRequest(BaseModel):
    expected_hash: str = Field(min_length=64, max_length=64)
    decided_by: str = Field(default="researcher", min_length=1)
    note: str | None = None


class AgentPatchDecisionRequest(BaseModel):
    decision: Literal["accept", "reject", "request_revision"]
    expected_hash: str = Field(min_length=64, max_length=64)
    confirmed: bool = False


class AgentOutputAcceptRequest(BaseModel):
    confirmed: bool = False


class AgentWritingAcceptRequest(BaseModel):
    patch_id: str = Field(min_length=1)
    expected_hash: str = Field(min_length=64, max_length=64)
    confirmed: bool = False


class AgentExperimentLaunchRequest(BaseModel):
    approval_id: str = Field(min_length=1)
    expected_hash: str = Field(min_length=64, max_length=64)
    confirmed: bool = False


class AgentClaimAcceptRequest(AgentExperimentLaunchRequest):
    pass


class AgentHandoffRequest(BaseModel):
    source_task_id: str = Field(min_length=1)
    target_task_id: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    artifact_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    unresolved_issues: list[str] = Field(default_factory=list)
    verification_status: Literal["not_run", "passed", "failed", "unavailable"] = "not_run"
    recommended_next_action: str = Field(min_length=1)


class AgentRunRequest(BaseModel):
    backend: str = Field(min_length=1)
    dry_run: bool = True
    confirmed: bool = False


class PaperPackageRequest(BaseModel):
    venue: str | None = None
    phase: Literal[
        "draft",
        "anonymous",
        "anonymous_submission",
        "rebuttal",
        "camera-ready",
        "camera_ready",
        "arxiv",
    ] = "draft"
    confirmed: bool = False


class PaperInitRequest(BaseModel):
    venue: str = Field(min_length=1)


class PaperUpdateRequest(BaseModel):
    title: str | None = None
    short_title: str | None = None
    abstract: str | None = None
    venue_profile_id: str | None = None
    paper_authors: list[dict[str, Any]] | None = None
    affiliations: list[dict[str, Any]] | None = None
    anonymous: bool | None = None
    bibliography: list[str] | None = None
    figures: list[str] | None = None
    tables: list[str] | None = None
    claims: list[str] | None = None
    supplementary_material: list[str] | None = None

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class DraftPatchRequest(BaseModel):
    target_file: str = Field(min_length=1)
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
    target_section_id: str | None = None
    start_char: int | None = Field(default=None, ge=0)
    end_char: int | None = Field(default=None, ge=0)
    grounding_evidence_ids: list[str] = Field(default_factory=list)
    grounding_claim_ids: list[str] = Field(default_factory=list)
    grounding_experiment_ids: list[str] = Field(default_factory=list)
    grounding_citation_keys: list[str] = Field(default_factory=list)
    concern_ids: list[str] = Field(default_factory=list)
    proposed_text: str | None = None


class CitationCreateRequest(BaseModel):
    source_id: str = Field(min_length=1)
    key: str | None = None


class CitationInsertRequest(BaseModel):
    target_file: str = Field(min_length=1)
    key: str = Field(min_length=1)
    offset: int = Field(ge=0)
    expected_hash: str = Field(min_length=64, max_length=64)
    evidence_ids: list[str] = Field(default_factory=list)


class PaperArtifactInsertRequest(BaseModel):
    kind: Literal["table", "figure"]
    object_id: str = Field(min_length=1)
    target_file: str = Field(min_length=1)
    offset: int = Field(ge=0)
    expected_hash: str = Field(min_length=64, max_length=64)
    caption: str | None = None


class PaperSnapshotRequest(BaseModel):
    phase: Literal["anonymous_submission", "rebuttal", "camera_ready", "arxiv"]
    confirmed: bool = False


class PaperPhaseRequest(BaseModel):
    phase: Literal[
        "drafting",
        "internal_review",
        "anonymous_submission",
        "rebuttal",
        "revision",
        "camera_ready",
        "arxiv",
        "archived",
    ]
    confirmed: bool = False


class ReviewPreviewRequest(BaseModel):
    reviewer_label: str = Field(min_length=1)
    content: str = Field(min_length=1, max_length=500_000)
    source_format: Literal["text", "markdown", "json"] = "text"


class ReviewImportRequest(BaseModel):
    reviewer_label: str = Field(min_length=1)
    overall_review: str = Field(min_length=1, max_length=500_000)
    source_format: Literal["text", "markdown", "json"] = "text"
    accepted_concerns: list[dict[str, Any]] = Field(default_factory=list, max_length=200)


class ReviewConcernUpdateRequest(BaseModel):
    text: str | None = None
    category: str | None = None
    severity: Literal["note", "minor", "major", "blocking"] | None = None
    priority: int | None = Field(default=None, ge=0, le=3)
    status: (
        Literal[
            "open",
            "investigating",
            "experiment_required",
            "revision_required",
            "answered",
            "resolved",
            "intentionally_not_changed",
        ]
        | None
    ) = None
    section_id: str | None = None
    claim_ids: list[str] | None = None
    experiment_ids: list[str] | None = None
    evidence_ids: list[str] | None = None
    planned_action: str | None = None
    response: str | None = None
    resolved: bool | None = None

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class VenueProfileImportRequest(BaseModel):
    source_path: str = Field(min_length=1)


class GraphNode(BaseModel):
    id: str
    type: str
    label: str
    relative_path: str | None = None
    dangling: bool = False


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    label: str
    relationship: str | None = None
    dangling: bool = False


class EvidenceGraphResponse(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class ProjectResponse(BaseModel):
    item: Project
