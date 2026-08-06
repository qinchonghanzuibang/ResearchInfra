"""Typed HTTP contracts for the versioned Workbench API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from researchinfra.schemas import EvidenceKind, Project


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


class SearchResponse(BaseModel):
    query: str
    items: list[dict[str, Any]]
    total: int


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
    task_type: Literal["coding", "experiment", "writing", "review", "latex"]
    title: str = Field(min_length=1)


class AgentRunRequest(BaseModel):
    backend: Literal["manual", "shell", "codex", "claude-code", "openhands"]
    dry_run: bool = True
    confirmed: bool = False


class PaperPackageRequest(BaseModel):
    venue: str | None = None
    phase: Literal["draft", "anonymous", "camera-ready", "arxiv"] = "draft"
    confirmed: bool = False


class PaperInitRequest(BaseModel):
    venue: str = Field(min_length=1)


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
