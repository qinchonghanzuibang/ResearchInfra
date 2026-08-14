"""FastAPI factory and versioned routes for ResearchInfra Workbench."""

from __future__ import annotations

import asyncio
import mimetypes
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, FastAPI, File, Form, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from watchfiles import awatch

from researchinfra.agent_runtime import AgentRuntimeError
from researchinfra.application.evidence import EvidenceStoreError
from researchinfra.application.preferences import ApplicationPreferences
from researchinfra.application.services import ResearchWorkbench
from researchinfra.application.storage import (
    EditConflictError,
    UnsafeWorkspacePathError,
    UnsupportedEditableFileError,
)
from researchinfra.discovery import InboxItemNotFoundError, SourceEnricher
from researchinfra.documents import DocumentExtractor, DocumentNotFoundError
from researchinfra.experiment_tracking import (
    ExecutionUnavailableError,
    ExperimentTrackingError,
)
from researchinfra.extensions import ExtensionManager
from researchinfra.imports import (
    ImportBatchNotFoundError,
    ImportLimitError,
    ImportParseError,
    ImportRemoteError,
    ImportServiceError,
)
from researchinfra.lifecycle import MigrationService, WorkspaceBackup, WorkspaceDoctor
from researchinfra.models.adapters import redact_sensitive_text
from researchinfra.remote_execution import RemoteConnectionError, RemoteExecutionError
from researchinfra.results import ResultRegistry
from researchinfra.retrieval import RetrievalError
from researchinfra.schemas import RemoteExecutionProfile
from researchinfra.sources import SourceNotFoundError
from researchinfra.submission import SubmissionService
from researchinfra.web.api_models import (
    AgentApprovalDecisionRequest,
    AgentCancelRequest,
    AgentClaimAcceptRequest,
    AgentDependencyRequest,
    AgentExperimentLaunchRequest,
    AgentHandoffRequest,
    AgentOutputAcceptRequest,
    AgentPatchDecisionRequest,
    AgentPlanRequest,
    AgentRetryRequest,
    AgentRunRequest,
    AgentScheduleRequest,
    AgentStartRequest,
    AgentTaskCreateRequest,
    AgentTaskUpdateRequest,
    AgentWritingAcceptRequest,
    AggregateRequest,
    AnalysisCreateRequest,
    ApiErrorResponse,
    ArtifactRefreshRequest,
    AssistantAskRequest,
    BackupCreateRequest,
    BibliographyImportRequest,
    CandidateClaimAcceptanceRequest,
    CandidateClaimExtractionRequest,
    CitationCreateRequest,
    CitationInsertRequest,
    ClaimCreateRequest,
    ClaimUpdateRequest,
    CollectionResponse,
    ComparisonRequest,
    ConfirmedRequest,
    DashboardResponse,
    DraftPatchRequest,
    DraftUpdateRequest,
    EvidenceAttachmentRequest,
    EvidenceCreateRequest,
    EvidenceGraphResponse,
    EvidenceSuggestionRequest,
    FigureGenerateRequest,
    HealthResponse,
    ImportCandidateUpdateRequest,
    LiteratureComparisonRequest,
    LiteratureComparisonSaveRequest,
    MigrationApplyRequest,
    MlflowImportRequest,
    MlflowPreviewRequest,
    NumericClaimCheckRequest,
    ObjectResponse,
    OnboardingUpdateRequest,
    PaperArtifactInsertRequest,
    PaperInitRequest,
    PaperPackageRequest,
    PaperPhaseRequest,
    PaperSnapshotRequest,
    PaperUpdateRequest,
    PluginConfigurationRequest,
    ProjectCreateRequest,
    ProjectResponse,
    ProjectUpdateRequest,
    RemoteArtifactFetchRequest,
    RemoteIdentifiersRequest,
    RemoteInspectRequest,
    RemoteMetricRefreshRequest,
    RemoteProfileRequest,
    RemoteSubmitRequest,
    RestoreApplyRequest,
    RestorePreviewRequest,
    ReviewConcernUpdateRequest,
    ReviewImportRequest,
    ReviewPreviewRequest,
    RunCreateRequest,
    RunFileImportRequest,
    RunFilePreviewRequest,
    RunGroupRequest,
    RunLaunchRequest,
    SearchResponse,
    SlurmScriptRequest,
    SlurmSubmitRequest,
    SourceCreateRequest,
    TableGenerateRequest,
    TensorBoardImportRequest,
    UrlImportRequest,
    VenueProfileImportRequest,
    WandbImportRequest,
    WandbPreviewRequest,
    WorkspaceCreateRequest,
    WorkspaceOpenRequest,
    WorkspaceResponse,
)
from researchinfra.web.session import (
    LauncherDisabledError,
    NoWorkspaceSelectedError,
    WorkbenchSession,
)
from researchinfra.workflows import WorkflowError
from researchinfra.workspace import WorkspaceError
from researchinfra.workspace_files import WorkspaceDataError


class LocalExecutionDisabledError(RuntimeError):
    """Raised when an execution endpoint is reached through a remote bind."""


def create_app(
    workspace: str | Path | None = None,
    *,
    launcher_enabled: bool = True,
    execution_enabled: bool = True,
    preferences_dir: str | Path | None = None,
) -> FastAPI:
    """Create a direct-workspace or local launcher Workbench application."""

    session = WorkbenchSession(
        workspace,
        launcher_enabled=launcher_enabled,
        preferences=ApplicationPreferences(preferences_dir),
    )
    stop_event = asyncio.Event()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        watcher = None
        if session.current is not None:
            session.current.index.ensure_fresh()
            watcher = asyncio.create_task(_watch_workspace(session.current, stop_event))
            session.current.watcher_running = True
        try:
            yield
        finally:
            stop_event.set()
            if session.current is not None:
                session.current.watcher_running = False
            if watcher is not None:
                await watcher

    app = FastAPI(
        title="ResearchInfra Workbench API",
        version="1",
        lifespan=lifespan,
    )
    app.state.session = session
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "PUT"],
        allow_headers=["Content-Type", "If-Match"],
    )
    _install_error_handlers(app, session)
    app.include_router(_api_router(session, execution_enabled=execution_enabled), prefix="/api/v1")

    static_dir = Path(__file__).with_name("static")
    if (static_dir / "index.html").exists():
        app.mount("/", SPAStaticFiles(directory=static_dir, html=True), name="workbench")
    else:

        @app.get("/", include_in_schema=False)
        def missing_frontend() -> Response:
            return JSONResponse(
                status_code=503,
                content={
                    "error": {
                        "code": "frontend_not_built",
                        "message": "Workbench frontend assets are not installed.",
                        "details": {},
                    }
                },
            )

    return app


def _api_router(workbench: WorkbenchSession, *, execution_enabled: bool) -> APIRouter:
    router = APIRouter()

    @router.get("/launcher/status", response_model=ObjectResponse)
    def launcher_status() -> dict[str, Any]:
        return {"item": workbench.status()}

    @router.post("/launcher/workspaces", response_model=ObjectResponse, status_code=201)
    def create_workspace(payload: WorkspaceCreateRequest) -> dict[str, Any]:
        item = workbench.create(payload.path, name=payload.name)
        marker = workbench.workbench.workspace / ".researchinfra" / "workspace.yaml"
        workbench.audit_path_mutation(
            path=marker,
            object_type="workspace",
            object_id=workbench.workbench.workspace.name,
            operation="launcher_create",
            old_hash=None,
        )
        return {"item": item}

    @router.post("/launcher/open", response_model=ObjectResponse)
    def open_workspace(payload: WorkspaceOpenRequest) -> dict[str, Any]:
        return {"item": workbench.open(payload.path)}

    @router.post("/launcher/switch", response_model=ObjectResponse)
    def switch_workspace() -> dict[str, Any]:
        return {"item": workbench.switch()}

    @router.delete("/launcher/recent", response_model=ObjectResponse)
    def remove_recent_workspace(path: str = Query(min_length=1)) -> dict[str, Any]:
        return {"item": workbench.remove_recent(path)}

    @router.get("/onboarding", response_model=ObjectResponse)
    def onboarding() -> dict[str, Any]:
        selected = workbench.workbench
        steps = selected.onboarding_steps()
        completed = workbench.preferences.onboarding_completed(selected.workspace)
        return {
            "item": {
                "completed": completed,
                "show": not completed and not all(step["complete"] for step in steps),
                "empty": not any(step["complete"] for step in steps),
                "steps": steps,
            }
        }

    @router.post("/onboarding", response_model=ObjectResponse)
    def update_onboarding(payload: OnboardingUpdateRequest) -> dict[str, Any]:
        selected = workbench.workbench
        workbench.preferences.set_onboarding_completed(selected.workspace, payload.completed)
        return onboarding()

    @router.get("/imports/capabilities", response_model=ObjectResponse)
    def import_capabilities() -> dict[str, Any]:
        return {"item": workbench.imports.capabilities()}

    @router.post("/imports/upload", response_model=ObjectResponse, status_code=201)
    def upload_imports(
        files: list[UploadFile] = File(...),
        relative_paths: list[str] | None = Form(default=None),
    ) -> dict[str, Any]:
        paths = relative_paths or []
        uploads = [
            (
                item.filename or "untitled-import",
                paths[index] if index < len(paths) else item.filename or "untitled-import",
                item.file,
            )
            for index, item in enumerate(files)
        ]
        batch = workbench.imports.analyze_uploads(uploads)
        _audit_import_batch(workbench, batch, "analyze_upload")
        return {"item": batch.model_dump(mode="json")}

    @router.post("/imports/bibliography", response_model=ObjectResponse, status_code=201)
    def import_bibliography(payload: BibliographyImportRequest) -> dict[str, Any]:
        batch = workbench.imports.analyze_bibliography(payload.content, filename=payload.filename)
        _audit_import_batch(workbench, batch, "analyze_bibliography")
        return {"item": batch.model_dump(mode="json")}

    @router.post("/imports/arxiv", response_model=ObjectResponse, status_code=201)
    def import_arxiv(payload: RemoteIdentifiersRequest) -> dict[str, Any]:
        batch = workbench.imports.analyze_arxiv(payload.values, download_pdf=payload.download_pdf)
        _audit_import_batch(workbench, batch, "analyze_arxiv")
        return {"item": batch.model_dump(mode="json")}

    @router.post("/imports/doi", response_model=ObjectResponse, status_code=201)
    def import_doi(payload: RemoteIdentifiersRequest) -> dict[str, Any]:
        batch = workbench.imports.analyze_dois(payload.values, download_pdf=payload.download_pdf)
        _audit_import_batch(workbench, batch, "analyze_doi")
        return {"item": batch.model_dump(mode="json")}

    @router.post("/imports/url", response_model=ObjectResponse, status_code=201)
    def import_url(payload: UrlImportRequest) -> dict[str, Any]:
        batch = workbench.imports.analyze_url(payload.url, download=payload.download)
        _audit_import_batch(workbench, batch, "analyze_url")
        return {"item": batch.model_dump(mode="json")}

    @router.get("/imports/batches", response_model=CollectionResponse)
    def import_batches() -> dict[str, Any]:
        items = [item.model_dump(mode="json") for item in workbench.imports.batches.list()]
        return {"items": items, "total": len(items)}

    @router.get("/imports/batches/{batch_id}", response_model=ObjectResponse)
    def import_batch(batch_id: str) -> dict[str, Any]:
        return {"item": workbench.imports.batches.get(batch_id).model_dump(mode="json")}

    @router.patch(
        "/imports/batches/{batch_id}/candidates/{candidate_id}",
        response_model=ObjectResponse,
    )
    def update_import_candidate(
        batch_id: str,
        candidate_id: str,
        payload: ImportCandidateUpdateRequest,
    ) -> dict[str, Any]:
        path = workbench.workspace / "imports" / "batches" / f"{batch_id}.yaml"
        old_hash = workbench.path_hash(path)
        batch = workbench.imports.update_candidate(batch_id, candidate_id, payload.changes())
        _audit_import_batch(workbench, batch, "update_preview", old_hash=old_hash)
        return {"item": batch.model_dump(mode="json")}

    @router.post(
        "/imports/batches/{batch_id}/commit", response_model=ObjectResponse, status_code=202
    )
    def commit_import_batch(batch_id: str) -> dict[str, Any]:
        path = workbench.workspace / "imports" / "batches" / f"{batch_id}.yaml"
        old_hash = workbench.path_hash(path)
        batch = workbench.imports.commit(batch_id)
        _audit_import_batch(workbench, batch, "commit", old_hash=old_hash)
        return {"item": batch.model_dump(mode="json")}

    @router.post(
        "/imports/batches/{batch_id}/retry", response_model=ObjectResponse, status_code=202
    )
    def retry_import_batch(batch_id: str, candidate_id: str | None = None) -> dict[str, Any]:
        path = workbench.workspace / "imports" / "batches" / f"{batch_id}.yaml"
        old_hash = workbench.path_hash(path)
        batch = workbench.imports.retry(batch_id, candidate_id=candidate_id)
        _audit_import_batch(workbench, batch, "retry", old_hash=old_hash)
        return {"item": batch.model_dump(mode="json")}

    @router.post("/imports/batches/{batch_id}/cancel", response_model=ObjectResponse)
    def cancel_import_batch(batch_id: str, candidate_id: str | None = None) -> dict[str, Any]:
        path = workbench.workspace / "imports" / "batches" / f"{batch_id}.yaml"
        old_hash = workbench.path_hash(path)
        batch = workbench.imports.cancel(batch_id, candidate_id=candidate_id)
        _audit_import_batch(workbench, batch, "cancel", old_hash=old_hash)
        return {"item": batch.model_dump(mode="json")}

    @router.get("/health", response_model=HealthResponse)
    def health() -> dict[str, Any]:
        metadata = workbench.workspace_metadata()
        return {
            "status": "ok",
            "workspace": metadata["name"],
            "index": workbench.index.status(),
        }

    @router.get("/workspace", response_model=WorkspaceResponse)
    def workspace_metadata() -> dict[str, Any]:
        return workbench.workspace_metadata()

    @router.get("/dashboard", response_model=DashboardResponse)
    def dashboard() -> dict[str, Any]:
        return workbench.dashboard()

    @router.get("/diagnostics", response_model=ObjectResponse)
    def diagnostics() -> dict[str, Any]:
        return {"item": workbench.diagnostics()}

    @router.get("/changes", response_model=CollectionResponse)
    def changes(limit: int = Query(default=30, ge=1, le=200)) -> dict[str, Any]:
        items = workbench.recent_changes(limit=limit)
        return {"items": items, "total": len(items)}

    @router.get("/index", response_model=ObjectResponse)
    def index_status() -> dict[str, Any]:
        return {"item": workbench.index.status()}

    @router.post("/index/rebuild", response_model=ObjectResponse)
    def rebuild_index() -> dict[str, Any]:
        return {"item": workbench.index.rebuild()}

    @router.get("/search", response_model=SearchResponse)
    def search(
        q: str = Query(min_length=1, max_length=2_000),
        mode: str = Query(default="keyword", pattern="^(keyword|semantic|hybrid)$"),
        object_type: str | None = None,
        project_id: str | None = None,
        source_id: str | None = None,
        author: str | None = None,
        year: int | None = Query(default=None, ge=0),
        tag: str | None = None,
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        return workbench.semantic.search(
            q,
            mode=mode,  # type: ignore[arg-type]
            object_type=object_type,
            project_id=project_id,
            source_id=source_id,
            author=author,
            year=year,
            tag=tag,
            limit=limit,
        )

    @router.get("/semantic/status", response_model=ObjectResponse)
    def semantic_status() -> dict[str, Any]:
        return {"item": workbench.semantic.status()}

    @router.post("/semantic/rebuild/lexical", response_model=ObjectResponse)
    def rebuild_semantic_lexical_index() -> dict[str, Any]:
        return {"item": workbench.semantic.rebuild_lexical()}

    @router.post("/semantic/rebuild", response_model=ObjectResponse)
    def rebuild_semantic_index() -> dict[str, Any]:
        return {"item": workbench.semantic.rebuild_semantic()}

    @router.post("/assistant/ask", response_model=ObjectResponse)
    def ask_assistant(payload: AssistantAskRequest) -> dict[str, Any]:
        answer = workbench.semantic.ask(**payload.model_dump())
        return {"item": answer.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/claims/evidence-suggestions",
        response_model=CollectionResponse,
    )
    def evidence_suggestions(
        project_id: str,
        payload: EvidenceSuggestionRequest,
    ) -> dict[str, Any]:
        items = workbench.semantic.suggest_evidence(
            payload.claim_text,
            project_id=project_id,
            limit=payload.limit,
        )
        return {
            "items": [item.model_dump(mode="json") for item in items],
            "total": len(items),
        }

    @router.post(
        "/projects/{project_id}/claims/extract",
        response_model=CollectionResponse,
    )
    def extract_candidate_claims(
        project_id: str,
        payload: CandidateClaimExtractionRequest,
    ) -> dict[str, Any]:
        items = workbench.semantic.extract_candidate_claims(
            project_id=project_id,
            relative_path=payload.relative_path,
        )
        return {
            "items": [item.model_dump(mode="json") for item in items],
            "total": len(items),
        }

    @router.post(
        "/projects/{project_id}/claims/accept",
        response_model=ObjectResponse,
        status_code=201,
    )
    def accept_candidate_claim(
        project_id: str,
        payload: CandidateClaimAcceptanceRequest,
    ) -> dict[str, Any]:
        if payload.candidate.project_id != project_id:
            raise RetrievalError("Candidate claim does not belong to this project.")
        item = workbench.accept_candidate_claim(payload.candidate)
        return {"item": item.model_dump(mode="json")}

    @router.post("/claims/numeric-check", response_model=ObjectResponse)
    def numeric_claim_check(payload: NumericClaimCheckRequest) -> dict[str, Any]:
        return {
            "item": workbench.numeric_claim_check(
                payload.claim_text,
                payload.structured_evidence,
            )
        }

    @router.post(
        "/projects/{project_id}/claims/{claim_id}/numeric-check",
        response_model=ObjectResponse,
    )
    def numeric_project_claim_check(project_id: str, claim_id: str) -> dict[str, Any]:
        return {"item": workbench.numeric_check_for_claim(project_id, claim_id)}

    @router.post("/literature/compare", response_model=ObjectResponse)
    def compare_literature(payload: LiteratureComparisonRequest) -> dict[str, Any]:
        comparison = workbench.semantic.compare_literature(**payload.model_dump())
        return {"item": comparison.model_dump(mode="json")}

    @router.post("/literature/comparisons", response_model=ObjectResponse, status_code=201)
    def save_literature_comparison(
        payload: LiteratureComparisonSaveRequest,
    ) -> dict[str, Any]:
        path = workbench.semantic.save_comparison(payload.comparison)
        workbench.audit_path_mutation(
            path=path,
            object_type="literature_comparison",
            object_id=payload.comparison.id,
            operation="create",
            old_hash=None,
        )
        return {
            "item": {
                **payload.comparison.model_dump(mode="json"),
                "relative_path": workbench.paths.relative(path),
            }
        }

    @router.get("/inbox", response_model=CollectionResponse)
    def inbox(status: str | None = None) -> dict[str, Any]:
        items = [item.model_dump(mode="json") for item in workbench.inbox.list(status=status)]
        return {"items": items, "total": len(items)}

    @router.get("/inbox/{item_id}", response_model=ObjectResponse)
    def inbox_item(item_id: str) -> dict[str, Any]:
        return {"item": workbench.inbox.get(item_id).model_dump(mode="json")}

    @router.post("/inbox/{item_id}/promote", response_model=ObjectResponse)
    def promote_inbox(item_id: str) -> dict[str, Any]:
        path = workbench.workspace / ".researchinfra" / "inbox.yaml"
        old_hash = workbench.path_hash(path)
        item = workbench.inbox.promote(item_id)
        workbench.audit_path_mutation(
            path=path,
            object_type="inbox_item",
            object_id=item_id,
            operation="promote",
            old_hash=old_hash,
        )
        return {"item": item.model_dump(mode="json")}

    @router.post("/inbox/{item_id}/skip", response_model=ObjectResponse)
    def skip_inbox(item_id: str) -> dict[str, Any]:
        path = workbench.workspace / ".researchinfra" / "inbox.yaml"
        old_hash = workbench.path_hash(path)
        item = workbench.inbox.skip(item_id)
        workbench.audit_path_mutation(
            path=path,
            object_type="inbox_item",
            object_id=item_id,
            operation="skip",
            old_hash=old_hash,
        )
        return {"item": item.model_dump(mode="json")}

    @router.get("/sources", response_model=CollectionResponse)
    def sources() -> dict[str, Any]:
        items = [item.model_dump(mode="json") for item in workbench.sources.list()]
        return {"items": items, "total": len(items)}

    @router.post("/sources", response_model=ObjectResponse, status_code=201)
    def add_source(payload: SourceCreateRequest) -> dict[str, Any]:
        registry_path = workbench.workspace / ".researchinfra" / "sources.yaml"
        old_hash = workbench.path_hash(registry_path)
        target = payload.target
        parsed = urlparse(target)
        if parsed.scheme not in {"http", "https"}:
            path = workbench.paths.resolve(target, must_exist=True)
            target = str(path)
        source = workbench.sources.add(
            target,
            source_type=payload.source_type,
            title=payload.title,
            tags=payload.tags,
        )
        workbench.audit_path_mutation(
            path=registry_path,
            object_type="source",
            object_id=source.id,
            operation="create_or_update",
            old_hash=old_hash,
        )
        return {"item": source.model_dump(mode="json")}

    @router.get("/sources/{source_id}", response_model=ObjectResponse)
    def source(source_id: str) -> dict[str, Any]:
        return {"item": workbench.sources.get(source_id).model_dump(mode="json")}

    @router.post("/sources/{source_id}/enrich", response_model=ObjectResponse)
    def enrich_source(source_id: str) -> dict[str, Any]:
        registry_path = workbench.workspace / ".researchinfra" / "sources.yaml"
        old_hash = workbench.path_hash(registry_path)
        item = SourceEnricher(workbench.workspace).enrich(source_id)
        workbench.audit_path_mutation(
            path=registry_path,
            object_type="source",
            object_id=source_id,
            operation="enrich",
            old_hash=old_hash,
        )
        return {"item": item.model_dump(mode="json")}

    @router.post("/sources/{source_id}/extract", response_model=ObjectResponse)
    def extract_source(source_id: str, force: bool = False) -> dict[str, Any]:
        item = DocumentExtractor(workbench.workspace).extract(source_id, force=force)
        metadata_path = workbench.paths.resolve(item.metadata_path, must_exist=True)
        workbench.audit_path_mutation(
            path=metadata_path,
            object_type="document",
            object_id=item.id,
            operation="extract",
            old_hash=None,
        )
        return {"item": item.model_dump(mode="json")}

    @router.get("/documents", response_model=CollectionResponse)
    def documents() -> dict[str, Any]:
        items = [item.model_dump(mode="json") for item in workbench.documents.list()]
        return {"items": items, "total": len(items)}

    @router.get("/documents/{document_id}", response_model=ObjectResponse)
    def document(document_id: str) -> dict[str, Any]:
        return {"item": workbench.documents.get(document_id).model_dump(mode="json")}

    @router.get("/documents/{document_id}/text", response_model=ObjectResponse)
    def document_text(document_id: str) -> dict[str, Any]:
        item = workbench.documents.get(document_id)
        return {"item": {"document_id": item.id, "text": workbench.documents.read_text(item)}}

    @router.get("/documents/{document_id}/chunks", response_model=CollectionResponse)
    def document_chunks(document_id: str) -> dict[str, Any]:
        chunks = [
            item.model_dump(mode="json") for item in workbench.documents.get(document_id).chunks
        ]
        return {"items": chunks, "total": len(chunks)}

    @router.get("/documents/{document_id}/file")
    def document_file(document_id: str) -> FileResponse:
        document_item = workbench.documents.get(document_id)
        source_item = workbench.sources.get(document_item.source_id)
        if source_item.local is None:
            raise FileNotFoundError("This document has no workspace-local source file.")
        path = workbench.paths.resolve(source_item.local.path, must_exist=True)
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return FileResponse(path, media_type=media_type, filename=path.name)

    @router.get("/evidence", response_model=CollectionResponse)
    def evidence(
        source_id: str | None = None,
        document_id: str | None = None,
        project_id: str | None = None,
        tag: str | None = None,
    ) -> dict[str, Any]:
        items = [
            item.model_dump(mode="json")
            for item in workbench.evidence.list(
                source_id=source_id,
                document_id=document_id,
                project_id=project_id,
                tag=tag,
            )
        ]
        return {"items": items, "total": len(items)}

    @router.post("/evidence", response_model=ObjectResponse, status_code=201)
    def create_evidence(payload: EvidenceCreateRequest) -> dict[str, Any]:
        item = workbench.evidence.create(**payload.model_dump())
        return {"item": item.model_dump(mode="json")}

    @router.get("/readings", response_model=CollectionResponse)
    def readings() -> dict[str, Any]:
        items = workbench.list_readings()
        return {"items": items, "total": len(items)}

    @router.get("/cards/papers", response_model=CollectionResponse)
    def paper_cards() -> dict[str, Any]:
        items = workbench.list_cards("paper")
        return {"items": items, "total": len(items)}

    @router.get("/cards/ideas", response_model=CollectionResponse)
    def idea_cards() -> dict[str, Any]:
        items = workbench.list_cards("idea")
        return {"items": items, "total": len(items)}

    @router.get("/projects", response_model=CollectionResponse)
    def projects() -> dict[str, Any]:
        items = [item.model_dump(mode="json") for item in workbench.projects.list()]
        return {"items": items, "total": len(items)}

    @router.post("/projects", response_model=ProjectResponse, status_code=201)
    def create_project(payload: ProjectCreateRequest) -> dict[str, Any]:
        return {"item": workbench.create_project(**payload.model_dump())}

    @router.get("/projects/{project_id}", response_model=ObjectResponse)
    def project(project_id: str) -> dict[str, Any]:
        return {"item": workbench.project_detail(project_id)}

    @router.patch("/projects/{project_id}", response_model=ProjectResponse)
    def update_project(project_id: str, payload: ProjectUpdateRequest) -> dict[str, Any]:
        return {"item": workbench.update_project(project_id, payload.changes())}

    @router.post("/projects/{project_id}/papers/{paper_id}", response_model=ProjectResponse)
    def link_paper(project_id: str, paper_id: str) -> dict[str, Any]:
        project = workbench.projects.get(project_id)
        path = workbench.projects.path_for(project) / "project.yaml"
        old_hash = workbench.path_hash(path)
        item = workbench.projects.add_paper(project_id, paper_id)
        workbench.audit_path_mutation(
            path=path,
            object_type="project",
            object_id=item.id,
            operation="link_paper",
            old_hash=old_hash,
        )
        return {"item": item}

    @router.post("/projects/{project_id}/readings/{reading_id}", response_model=ProjectResponse)
    def link_reading(project_id: str, reading_id: str) -> dict[str, Any]:
        project = workbench.projects.get(project_id)
        path = workbench.projects.path_for(project) / "project.yaml"
        old_hash = workbench.path_hash(path)
        item = workbench.projects.add_reading(project_id, reading_id)
        workbench.audit_path_mutation(
            path=path,
            object_type="project",
            object_id=item.id,
            operation="link_reading",
            old_hash=old_hash,
        )
        return {"item": item}

    @router.get("/projects/{project_id}/experiments", response_model=CollectionResponse)
    def experiments(project_id: str) -> dict[str, Any]:
        items = workbench.list_experiments(project_id)
        return {"items": items, "total": len(items)}

    @router.get("/projects/{project_id}/experiments/{experiment_id}", response_model=ObjectResponse)
    def experiment(project_id: str, experiment_id: str) -> dict[str, Any]:
        item = next(
            (
                value
                for value in workbench.list_experiments(project_id)
                if value["id"] == experiment_id
            ),
            None,
        )
        if item is None:
            raise FileNotFoundError(f"Experiment not found: {experiment_id}")
        return {"item": item}

    @router.post("/projects/{project_id}/experiments/plan", response_model=CollectionResponse)
    def plan_experiment(project_id: str) -> dict[str, Any]:
        project = workbench.projects.get(project_id)
        project_path = workbench.projects.path_for(project) / "project.yaml"
        old_hash = workbench.path_hash(project_path)
        paths = workbench.experiments.plan(project_id)
        items = [workbench.paths.relative(path) for path in paths]
        workbench.audit_path_mutation(
            path=project_path,
            object_type="experiment",
            object_id=workbench.projects.get(project_id).experiments[-1],
            operation="plan",
            old_hash=old_hash,
        )
        return {"items": items, "total": len(items)}

    @router.get("/projects/{project_id}/runs", response_model=CollectionResponse)
    def runs(project_id: str) -> dict[str, Any]:
        items = [item.model_dump(mode="json") for item in workbench.list_runs(project_id)]
        return {"items": items, "total": len(items)}

    @router.get("/projects/{project_id}/runs/{run_id}", response_model=ObjectResponse)
    def run(project_id: str, run_id: str) -> dict[str, Any]:
        item = next(
            (value for value in workbench.list_runs(project_id) if value.id == run_id), None
        )
        if item is None:
            raise FileNotFoundError(f"Run not found: {run_id}")
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/runs", response_model=ObjectResponse, status_code=201)
    def create_run(project_id: str, payload: RunCreateRequest) -> dict[str, Any]:
        item = workbench.create_run(project_id, payload.experiment_id, payload.metrics)
        return {"item": item.model_dump(mode="json")}

    @router.get("/experiments/capabilities", response_model=ObjectResponse)
    def experiment_capabilities() -> dict[str, Any]:
        return {"item": workbench.experiment_tracker.capabilities()}

    @router.get("/remote-profiles", response_model=CollectionResponse)
    def remote_profiles() -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        items = [
            item.model_dump(mode="json") for item in workbench.remote_execution.profiles.list()
        ]
        return {"items": items, "total": len(items)}

    @router.post("/remote-profiles", response_model=ObjectResponse, status_code=201)
    def save_remote_profile(payload: RemoteProfileRequest) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.remote_execution.profiles.save(
            RemoteExecutionProfile.model_validate(payload.model_dump())
        )
        return {"item": item.model_dump(mode="json")}

    @router.delete("/remote-profiles/{profile_id}", response_model=ObjectResponse)
    def delete_remote_profile(profile_id: str) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        workbench.remote_execution.profiles.delete(profile_id)
        return {"item": {"deleted": profile_id}}

    @router.post("/remote-profiles/{profile_id}/test", response_model=ObjectResponse)
    def test_remote_profile(profile_id: str) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        return {"item": workbench.remote_execution.test_connection(profile_id)}

    @router.post("/projects/{project_id}/remote/inspect", response_model=ObjectResponse)
    def inspect_remote(project_id: str, payload: RemoteInspectRequest) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        return {
            "item": workbench.remote_execution.inspect(
                project_id=project_id, **payload.model_dump()
            )
        }

    @router.post(
        "/projects/{project_id}/remote/runs",
        response_model=ObjectResponse,
        status_code=202,
    )
    def submit_remote_run(project_id: str, payload: RemoteSubmitRequest) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.remote_execution.submit(project_id=project_id, **payload.model_dump())
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/runs/{run_id}/remote/reconcile",
        response_model=ObjectResponse,
    )
    def reconcile_remote_run(project_id: str, run_id: str) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.remote_execution.reconcile(project_id, run_id)
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/runs/{run_id}/remote/cancel",
        response_model=ObjectResponse,
    )
    def cancel_remote_run(
        project_id: str, run_id: str, payload: ConfirmedRequest
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.remote_execution.cancel(project_id, run_id, confirmed=payload.confirmed)
        return {"item": item.model_dump(mode="json")}

    @router.get(
        "/projects/{project_id}/runs/{run_id}/remote/logs/{stream}",
        response_model=ObjectResponse,
    )
    def remote_run_logs(
        project_id: str,
        run_id: str,
        stream: str,
        limit: int = Query(default=200, ge=1, le=2000),
        q: str | None = None,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        return {
            "item": workbench.remote_execution.logs(
                project_id, run_id, stream=stream, limit=limit, query=q
            )
        }

    @router.post(
        "/projects/{project_id}/runs/{run_id}/remote/artifacts/refresh",
        response_model=CollectionResponse,
    )
    def refresh_remote_artifacts(project_id: str, run_id: str) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        values = workbench.remote_execution.list_artifacts(project_id, run_id)
        items = [item.model_dump(mode="json") for item in values]
        return {"items": items, "total": len(items)}

    @router.post(
        "/projects/{project_id}/runs/{run_id}/remote/artifacts/{artifact_id}/fetch",
        response_model=ObjectResponse,
    )
    def fetch_remote_artifact(
        project_id: str,
        run_id: str,
        artifact_id: str,
        payload: RemoteArtifactFetchRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.remote_execution.fetch_artifact(
            project_id,
            run_id,
            artifact_id,
            confirmed=payload.confirmed,
            max_bytes=payload.max_bytes,
        )
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/runs/{run_id}/remote/metrics/refresh",
        response_model=ObjectResponse,
    )
    def refresh_remote_metrics(
        project_id: str, run_id: str, payload: RemoteMetricRefreshRequest
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.remote_execution.refresh_metrics(
            project_id, run_id, remote_path=payload.remote_path
        )
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/runs/launch",
        response_model=ObjectResponse,
        status_code=202,
    )
    def launch_run(project_id: str, payload: RunLaunchRequest) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.experiment_tracker.launch(
            project_id=project_id,
            **payload.model_dump(),
        )
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/runs/{run_id}/cancel", response_model=ObjectResponse)
    def cancel_run(project_id: str, run_id: str, payload: ConfirmedRequest) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.experiment_tracker.cancel(project_id, run_id, confirmed=payload.confirmed)
        return {"item": item.model_dump(mode="json")}

    @router.get(
        "/projects/{project_id}/runs/{run_id}/logs/{stream}",
        response_model=ObjectResponse,
    )
    def run_logs(
        project_id: str,
        run_id: str,
        stream: str,
        limit: int = Query(default=200, ge=1, le=2000),
        q: str | None = None,
    ) -> dict[str, Any]:
        return {
            "item": workbench.experiment_tracker.log_lines(
                project_id, run_id, stream=stream, limit=limit, query=q
            )
        }

    @router.get("/projects/{project_id}/runs/{run_id}/logs/{stream}/download")
    def download_run_log(project_id: str, run_id: str, stream: str) -> FileResponse:
        path = workbench.experiment_tracker.log_path(project_id, run_id, stream=stream)
        return FileResponse(path, media_type="text/plain", filename=f"{run_id}-{stream}.log")

    @router.get("/projects/{project_id}/runs/{run_id}/provenance", response_model=ObjectResponse)
    def run_provenance(project_id: str, run_id: str) -> dict[str, Any]:
        item = workbench.experiment_tracker.get_run(project_id, run_id)
        return {
            "item": {
                "git": item.git,
                "configuration": item.configuration,
                "runtime_environment": item.runtime_environment,
                "scheduler": item.scheduler,
                "external_source": item.external_source,
                "record_fingerprint": item.record_fingerprint,
            }
        }

    @router.get("/projects/{project_id}/runs/{run_id}/metrics", response_model=CollectionResponse)
    def run_metric_series(project_id: str, run_id: str) -> dict[str, Any]:
        item = workbench.experiment_tracker.get_run(project_id, run_id)
        values = [value.model_dump(mode="json") for value in item.metric_series]
        return {"items": values, "total": len(values)}

    @router.get("/projects/{project_id}/runs/{run_id}/artifacts", response_model=ObjectResponse)
    def run_artifacts(project_id: str, run_id: str) -> dict[str, Any]:
        return {"item": workbench.experiment_tracker.inspect_artifacts(project_id, run_id)}

    @router.post("/projects/{project_id}/runs/{run_id}/artifacts", response_model=ObjectResponse)
    def refresh_run_artifacts(
        project_id: str, run_id: str, payload: ArtifactRefreshRequest
    ) -> dict[str, Any]:
        item = workbench.experiment_tracker.refresh_artifacts(project_id, run_id, payload.paths)
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/runs/import/preview", response_model=ObjectResponse)
    def preview_run_import(project_id: str, payload: RunFilePreviewRequest) -> dict[str, Any]:
        return {
            "item": workbench.experiment_tracker.preview_run_file(
                project_id=project_id, **payload.model_dump()
            )
        }

    @router.post(
        "/projects/{project_id}/runs/import", response_model=ObjectResponse, status_code=201
    )
    def import_run(project_id: str, payload: RunFileImportRequest) -> dict[str, Any]:
        item = workbench.experiment_tracker.import_run_file(
            project_id=project_id, **payload.model_dump()
        )
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/runs/import/tensorboard/preview",
        response_model=ObjectResponse,
    )
    def preview_tensorboard(project_id: str, payload: RunFilePreviewRequest) -> dict[str, Any]:
        return {
            "item": workbench.experiment_tracker.preview_tensorboard(
                project_id=project_id,
                experiment_id=payload.experiment_id,
                path=payload.path,
            )
        }

    @router.post(
        "/projects/{project_id}/runs/import/tensorboard",
        response_model=ObjectResponse,
        status_code=201,
    )
    def import_tensorboard(project_id: str, payload: TensorBoardImportRequest) -> dict[str, Any]:
        item = workbench.experiment_tracker.import_tensorboard(
            project_id=project_id, **payload.model_dump()
        )
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/runs/import/wandb/preview",
        response_model=CollectionResponse,
    )
    def preview_wandb(project_id: str, payload: WandbPreviewRequest) -> dict[str, Any]:
        workbench.projects.get(project_id)
        items = workbench.experiment_tracker.preview_wandb(**payload.model_dump())
        return {"items": items, "total": len(items)}

    @router.post(
        "/projects/{project_id}/runs/import/wandb",
        response_model=ObjectResponse,
        status_code=201,
    )
    def import_wandb(project_id: str, payload: WandbImportRequest) -> dict[str, Any]:
        item = workbench.experiment_tracker.import_wandb(
            project_id=project_id, **payload.model_dump()
        )
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/runs/import/mlflow/preview",
        response_model=CollectionResponse,
    )
    def preview_mlflow(project_id: str, payload: MlflowPreviewRequest) -> dict[str, Any]:
        workbench.projects.get(project_id)
        items = workbench.experiment_tracker.preview_mlflow(**payload.model_dump())
        return {"items": items, "total": len(items)}

    @router.post(
        "/projects/{project_id}/runs/import/mlflow",
        response_model=ObjectResponse,
        status_code=201,
    )
    def import_mlflow(project_id: str, payload: MlflowImportRequest) -> dict[str, Any]:
        values = payload.model_dump()
        values["external_experiment_ids"] = values.pop("experiment_ids")
        item = workbench.experiment_tracker.import_mlflow(project_id=project_id, **values)
        return {"item": item.model_dump(mode="json")}

    @router.get("/projects/{project_id}/run-comparison", response_model=ObjectResponse)
    def compare_runs(project_id: str, run_id: list[str] = Query()) -> dict[str, Any]:
        return {"item": workbench.experiment_tracker.compare_runs(project_id, run_id)}

    @router.get("/projects/{project_id}/run-groups", response_model=CollectionResponse)
    def run_groups(project_id: str) -> dict[str, Any]:
        items = [
            item.model_dump(mode="json")
            for item in workbench.experiment_tracker.list_groups(project_id)
        ]
        return {"items": items, "total": len(items)}

    @router.post(
        "/projects/{project_id}/run-groups", response_model=ObjectResponse, status_code=201
    )
    def create_run_group(project_id: str, payload: RunGroupRequest) -> dict[str, Any]:
        values = payload.model_dump()
        values["group_id"] = values.pop("id")
        item = workbench.experiment_tracker.create_group(project_id=project_id, **values)
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/results/aggregate", response_model=ObjectResponse)
    def aggregate_runs(project_id: str, payload: AggregateRequest) -> dict[str, Any]:
        item = workbench.experiment_tracker.aggregate(project_id, **payload.model_dump())
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/results/compare", response_model=ObjectResponse)
    def compare_results(project_id: str, payload: ComparisonRequest) -> dict[str, Any]:
        item = workbench.experiment_tracker.compare(project_id, **payload.model_dump())
        return {"item": item.model_dump(mode="json")}

    @router.get("/projects/{project_id}/coverage", response_model=ObjectResponse)
    def coverage(project_id: str, seed: list[int] = Query(default=[])) -> dict[str, Any]:
        return {"item": workbench.experiment_tracker.coverage(project_id, expected_seeds=seed)}

    @router.get("/projects/{project_id}/analyses", response_model=CollectionResponse)
    def analyses(project_id: str) -> dict[str, Any]:
        items = [
            item.model_dump(mode="json")
            for item in workbench.experiment_tracker.list_analyses(project_id)
        ]
        return {"items": items, "total": len(items)}

    @router.post("/projects/{project_id}/analyses", response_model=ObjectResponse, status_code=201)
    def create_analysis(project_id: str, payload: AnalysisCreateRequest) -> dict[str, Any]:
        values = payload.model_dump()
        left = values.pop("left_run_ids")
        right = values.pop("right_run_ids")
        values["analysis_id"] = values.pop("id")
        values["comparison_groups"] = (left, right) if left and right else None
        item = workbench.experiment_tracker.create_analysis(project_id=project_id, **values)
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/analyses/{analysis_id}/regenerate",
        response_model=ObjectResponse,
    )
    def regenerate_analysis(project_id: str, analysis_id: str) -> dict[str, Any]:
        item = workbench.experiment_tracker.regenerate_analysis(project_id, analysis_id)
        return {"item": item.model_dump(mode="json")}

    @router.get("/projects/{project_id}/stale-state", response_model=ObjectResponse)
    def stale_state(project_id: str) -> dict[str, Any]:
        return {"item": workbench.experiment_tracker.inspect_stale(project_id)}

    @router.post(
        "/projects/{project_id}/results/tables", response_model=ObjectResponse, status_code=201
    )
    def generate_table(project_id: str, payload: TableGenerateRequest) -> dict[str, Any]:
        item = workbench.experiment_tracker.generate_table(
            project_id=project_id, **payload.model_dump()
        )
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/results/figures", response_model=ObjectResponse, status_code=201
    )
    def generate_figure(project_id: str, payload: FigureGenerateRequest) -> dict[str, Any]:
        item = workbench.experiment_tracker.generate_figure(
            project_id=project_id, **payload.model_dump()
        )
        return {"item": item.model_dump(mode="json")}

    @router.get("/slurm/capabilities", response_model=ObjectResponse)
    def slurm_capabilities() -> dict[str, Any]:
        return {"item": workbench.experiment_tracker.capabilities()["slurm"]}

    @router.post("/projects/{project_id}/slurm/script", response_model=ObjectResponse)
    def slurm_script(project_id: str, payload: SlurmScriptRequest) -> dict[str, Any]:
        return {
            "item": workbench.experiment_tracker.create_slurm_script(
                project_id=project_id, **payload.model_dump()
            )
        }

    @router.post("/projects/{project_id}/slurm/submit", response_model=ObjectResponse)
    def slurm_submit(project_id: str, payload: SlurmSubmitRequest) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.experiment_tracker.submit_slurm(
            project_id=project_id, **payload.model_dump()
        )
        return {"item": item.model_dump(mode="json")}

    @router.get("/slurm/jobs/{job_id}", response_model=ObjectResponse)
    def slurm_job(job_id: str) -> dict[str, Any]:
        return {"item": workbench.experiment_tracker.slurm_status(job_id)}

    @router.get("/projects/{project_id}/results", response_model=ObjectResponse)
    def results(project_id: str) -> dict[str, Any]:
        return {"item": workbench.result_summary(project_id)}

    @router.post("/projects/{project_id}/tables/from-runs", response_model=ObjectResponse)
    def create_table(project_id: str) -> dict[str, Any]:
        table, yaml_path, markdown_path = ResultRegistry(
            workbench.workspace
        ).create_table_from_runs(project_id)
        workbench.audit_path_mutation(
            path=yaml_path,
            object_type="table",
            object_id=table.id,
            operation="create_from_runs",
            old_hash=None,
        )
        return {
            "item": {
                **table.model_dump(mode="json"),
                "registry_path": workbench.paths.relative(yaml_path),
                "markdown_path": workbench.paths.relative(markdown_path),
            }
        }

    @router.get("/projects/{project_id}/claims", response_model=CollectionResponse)
    def claims(project_id: str) -> dict[str, Any]:
        items = workbench.list_claims(project_id)
        return {"items": items, "total": len(items)}

    @router.post("/projects/{project_id}/claims", response_model=ObjectResponse, status_code=201)
    def create_claim(project_id: str, payload: ClaimCreateRequest) -> dict[str, Any]:
        item = workbench.create_claim(project_id, **payload.model_dump())
        return {"item": item.model_dump(mode="json")}

    @router.patch("/projects/{project_id}/claims/{claim_id}", response_model=ObjectResponse)
    def update_claim(project_id: str, claim_id: str, payload: ClaimUpdateRequest) -> dict[str, Any]:
        item = workbench.update_claim(claim_id, payload.changes())
        workbench.run_claim_check(project_id)
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/claims/{claim_id}/evidence",
        response_model=ObjectResponse,
    )
    def attach_claim_evidence(
        project_id: str,
        claim_id: str,
        payload: EvidenceAttachmentRequest,
    ) -> dict[str, Any]:
        item = workbench.attach_evidence(
            claim_id,
            kind=payload.kind,
            reference=payload.reference,
            relationship=payload.relationship,
            note=payload.note,
        )
        check = workbench.run_claim_check(project_id)
        return {"item": {"claim": item.model_dump(mode="json"), "check": check}}

    @router.delete(
        "/projects/{project_id}/claims/{claim_id}/evidence/{kind}/{reference}",
        response_model=ObjectResponse,
    )
    def detach_claim_evidence(
        project_id: str, claim_id: str, kind: str, reference: str
    ) -> dict[str, Any]:
        item = workbench.detach_evidence(claim_id, kind=kind, reference=reference)
        check = workbench.run_claim_check(project_id)
        return {"item": {"claim": item.model_dump(mode="json"), "check": check}}

    @router.post("/projects/{project_id}/claims/check", response_model=ObjectResponse)
    def check_claims(project_id: str) -> dict[str, Any]:
        return {"item": workbench.run_claim_check(project_id)}

    @router.get("/projects/{project_id}/drafts", response_model=CollectionResponse)
    def drafts(project_id: str) -> dict[str, Any]:
        items = workbench.list_drafts(project_id)
        return {"items": items, "total": len(items)}

    @router.get("/drafts/file", response_model=ObjectResponse)
    def draft_file(path: str) -> dict[str, Any]:
        return {"item": workbench.files.read(path).__dict__}

    @router.put("/drafts/file", response_model=ObjectResponse)
    def save_draft(path: str, payload: DraftUpdateRequest) -> dict[str, Any]:
        return {
            "item": workbench.files.write(
                path,
                payload.content,
                expected_hash=payload.expected_hash,
            ).__dict__
        }

    @router.get("/projects/{project_id}/paper", response_model=ObjectResponse)
    def paper_workspace(project_id: str) -> dict[str, Any]:
        return {"item": workbench.paper.workspace_state(project_id)}

    @router.patch("/projects/{project_id}/paper", response_model=ObjectResponse)
    def update_paper(project_id: str, payload: PaperUpdateRequest) -> dict[str, Any]:
        item = workbench.paper.update_paper(project_id, payload.changes())
        return {"item": item.model_dump(mode="json")}

    @router.get("/projects/{project_id}/paper/sections", response_model=CollectionResponse)
    def paper_sections(project_id: str) -> dict[str, Any]:
        items = [item.model_dump(mode="json") for item in workbench.paper.sections(project_id)]
        return {"items": items, "total": len(items)}

    @router.get("/projects/{project_id}/paper/related-work", response_model=ObjectResponse)
    def paper_related_work(project_id: str) -> dict[str, Any]:
        return {"item": workbench.paper.related_work(project_id)}

    @router.post(
        "/projects/{project_id}/paper/patches",
        response_model=ObjectResponse,
        status_code=201,
    )
    def create_paper_patch(project_id: str, payload: DraftPatchRequest) -> dict[str, Any]:
        item = workbench.paper.propose_patch(project_id, **payload.model_dump())
        return {
            "item": {
                **item.model_dump(mode="json"),
                "diff": workbench.paper.patch_diff(item),
            }
        }

    @router.get("/projects/{project_id}/paper/patches", response_model=CollectionResponse)
    def paper_patches(project_id: str) -> dict[str, Any]:
        items = [
            {
                **item.model_dump(mode="json"),
                "diff": workbench.paper.patch_diff(item),
            }
            for item in workbench.paper.list_patches(project_id)
        ]
        return {"items": items, "total": len(items)}

    @router.post(
        "/projects/{project_id}/paper/patches/{patch_id}/accept",
        response_model=ObjectResponse,
    )
    def accept_paper_patch(project_id: str, patch_id: str) -> dict[str, Any]:
        patch, revision = workbench.paper.accept_patch(project_id, patch_id)
        return {
            "item": {
                "patch": patch.model_dump(mode="json"),
                "revision": revision.model_dump(mode="json"),
            }
        }

    @router.post(
        "/projects/{project_id}/paper/patches/{patch_id}/reject",
        response_model=ObjectResponse,
    )
    def reject_paper_patch(project_id: str, patch_id: str) -> dict[str, Any]:
        item = workbench.paper.reject_patch(project_id, patch_id)
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/paper/citations",
        response_model=ObjectResponse,
        status_code=201,
    )
    def create_paper_citation(project_id: str, payload: CitationCreateRequest) -> dict[str, Any]:
        item = workbench.paper.create_citation_from_source(
            project_id, payload.source_id, key=payload.key
        )
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/paper/citations/insert", response_model=ObjectResponse)
    def insert_paper_citation(project_id: str, payload: CitationInsertRequest) -> dict[str, Any]:
        return {"item": workbench.paper.insert_citation(project_id, **payload.model_dump())}

    @router.post("/projects/{project_id}/paper/artifacts/insert", response_model=ObjectResponse)
    def insert_paper_artifact(
        project_id: str, payload: PaperArtifactInsertRequest
    ) -> dict[str, Any]:
        return {"item": workbench.paper.insert_artifact(project_id, **payload.model_dump())}

    @router.post("/projects/{project_id}/paper/check", response_model=ObjectResponse)
    def run_paper_checks(project_id: str) -> dict[str, Any]:
        item = workbench.paper.run_checks(project_id)
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/paper/build", response_model=ObjectResponse)
    def build_paper(project_id: str) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.paper.build(project_id)
        return {"item": item.model_dump(mode="json")}

    @router.get("/projects/{project_id}/paper/snapshots", response_model=CollectionResponse)
    def paper_snapshots(project_id: str) -> dict[str, Any]:
        items = [
            item.model_dump(mode="json") for item in workbench.paper.list_snapshots(project_id)
        ]
        return {"items": items, "total": len(items)}

    @router.post(
        "/projects/{project_id}/paper/snapshots",
        response_model=ObjectResponse,
        status_code=201,
    )
    def create_paper_snapshot(project_id: str, payload: PaperSnapshotRequest) -> dict[str, Any]:
        item = workbench.paper.create_snapshot(project_id, **payload.model_dump())
        return {"item": item.model_dump(mode="json")}

    @router.get(
        "/projects/{project_id}/paper/snapshots/{snapshot_id}/diff",
        response_model=ObjectResponse,
    )
    def paper_snapshot_diff(project_id: str, snapshot_id: str) -> dict[str, Any]:
        return {"item": workbench.paper.revision_diff(project_id, snapshot_id)}

    @router.post("/projects/{project_id}/paper/package", response_model=ObjectResponse)
    def create_paper_package(project_id: str, payload: PaperSnapshotRequest) -> dict[str, Any]:
        package_dir, zip_path, manifest = workbench.paper.create_package(
            project_id, **payload.model_dump()
        )
        return {
            "item": {
                "package_path": workbench.paths.relative(package_dir),
                "zip_path": workbench.paths.relative(zip_path),
                "manifest": manifest,
            }
        }

    @router.post("/projects/{project_id}/paper/phase", response_model=ObjectResponse)
    def transition_paper_phase(project_id: str, payload: PaperPhaseRequest) -> dict[str, Any]:
        item = workbench.paper.transition_phase(project_id, **payload.model_dump())
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/paper/venue-profile", response_model=ObjectResponse)
    def register_venue_profile(
        project_id: str, payload: VenueProfileImportRequest
    ) -> dict[str, Any]:
        item = workbench.paper.register_venue_profile(project_id, payload.source_path)
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/reviews/preview", response_model=ObjectResponse)
    def preview_review(project_id: str, payload: ReviewPreviewRequest) -> dict[str, Any]:
        workbench.projects.get(project_id)
        return {"item": workbench.paper.preview_review(**payload.model_dump())}

    @router.post(
        "/projects/{project_id}/reviews",
        response_model=ObjectResponse,
        status_code=201,
    )
    def import_review(project_id: str, payload: ReviewImportRequest) -> dict[str, Any]:
        item = workbench.paper.import_review(project_id, **payload.model_dump())
        return {"item": item.model_dump(mode="json")}

    @router.get("/projects/{project_id}/reviews", response_model=CollectionResponse)
    def reviews(project_id: str) -> dict[str, Any]:
        items = [item.model_dump(mode="json") for item in workbench.paper.list_reviews(project_id)]
        return {"items": items, "total": len(items)}

    @router.patch(
        "/projects/{project_id}/reviews/{review_id}/concerns/{concern_id}",
        response_model=ObjectResponse,
    )
    def update_review_concern(
        project_id: str,
        review_id: str,
        concern_id: str,
        payload: ReviewConcernUpdateRequest,
    ) -> dict[str, Any]:
        item = workbench.paper.update_concern(project_id, review_id, concern_id, payload.changes())
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/paper-check", response_model=ObjectResponse)
    def paper_check(project_id: str, venue: str | None = None) -> dict[str, Any]:
        warnings, path = SubmissionService(workbench.workspace).check(project_id, venue=venue)
        workbench.audit_path_mutation(
            path=path,
            object_type="paper_check",
            object_id=project_id,
            operation="check",
            old_hash=None,
        )
        return {
            "item": {
                "warnings": warnings,
                "report_path": workbench.paths.relative(path),
            }
        }

    @router.post("/projects/{project_id}/paper/init", response_model=ObjectResponse)
    def init_paper(project_id: str, payload: PaperInitRequest) -> dict[str, Any]:
        item = workbench.paper.initialize(project_id, venue_profile_id=payload.venue)
        tex_path = next((path for path in item.source_files if path.endswith("main.tex")), None)
        metadata_path = workbench.projects.path_for(project_id) / "paper" / "paper.yaml"
        workbench.audit_path_mutation(
            path=metadata_path,
            object_type="paper",
            object_id=project_id,
            operation="initialize",
            old_hash=None,
        )
        return {
            "item": {
                "tex_path": tex_path,
                "metadata_path": workbench.paths.relative(metadata_path),
                "paper": item.model_dump(mode="json"),
            }
        }

    @router.get("/projects/{project_id}/paper-check/report", response_model=ObjectResponse)
    def paper_check_report(project_id: str, venue: str | None = None) -> dict[str, Any]:
        project = workbench.projects.get(project_id)
        selected_venue = venue or project.target_venue or "arxiv"
        path = workbench.projects.path_for(project) / "paper" / selected_venue / "check_report.md"
        if not path.is_file():
            raise FileNotFoundError("Paper check report has not been created yet.")
        return {
            "item": {
                "content": path.read_text(encoding="utf-8"),
                "relative_path": workbench.paths.relative(path),
            }
        }

    @router.post("/projects/{project_id}/paper-package", response_model=ObjectResponse)
    def package_paper(project_id: str, payload: PaperPackageRequest) -> dict[str, Any]:
        if not payload.confirmed:
            raise WorkflowError("Submission packaging requires explicit confirmation.")
        package_dir, zip_path = SubmissionService(workbench.workspace).package(
            project_id,
            venue=payload.venue,
            anonymous=payload.phase == "anonymous",
            camera_ready=payload.phase == "camera-ready",
            arxiv=payload.phase == "arxiv",
        )
        metadata_path = package_dir / "package.yaml"
        workbench.audit_path_mutation(
            path=metadata_path,
            object_type="submission_package",
            object_id=project_id,
            operation="package",
            old_hash=None,
        )
        return {
            "item": {
                "package_path": workbench.paths.relative(package_dir),
                "zip_path": workbench.paths.relative(zip_path),
                "phase": payload.phase,
            }
        }

    @router.get("/agents", response_model=CollectionResponse)
    def agents() -> dict[str, Any]:
        items = workbench.list_agent_tasks()
        return {"items": items, "total": len(items)}

    @router.get("/agent-backends", response_model=CollectionResponse)
    def agent_backends() -> dict[str, Any]:
        items = [item.model_dump(mode="json") for item in workbench.agents.backend_readiness()]
        return {"items": items, "total": len(items)}

    @router.get("/agent-task-templates", response_model=CollectionResponse)
    def agent_task_templates() -> dict[str, Any]:
        items = workbench.agents.task_templates()
        return {"items": items, "total": len(items)}

    @router.get("/agent-approvals", response_model=CollectionResponse)
    def agent_approvals(
        project_id: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        items = [
            item.model_dump(mode="json")
            for item in workbench.agents.list_approvals(project_id, status=status)
        ]
        return {"items": items, "total": len(items)}

    @router.post("/projects/{project_id}/agents/plan", response_model=ObjectResponse)
    def propose_agent_plan(project_id: str, payload: AgentPlanRequest) -> dict[str, Any]:
        return {
            "item": workbench.agents.propose_plan(
                project_id,
                payload.goal,
                payload.tasks,
            )
        }

    @router.get("/projects/{project_id}/agents/dag", response_model=ObjectResponse)
    def agent_dag(project_id: str) -> dict[str, Any]:
        return {"item": workbench.agents.dag(project_id)}

    @router.post("/projects/{project_id}/agents/schedule", response_model=ObjectResponse)
    def schedule_agents(project_id: str, payload: AgentScheduleRequest) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        return {
            "item": workbench.agents.schedule(
                project_id,
                execute_ready=payload.execute_ready,
            )
        }

    @router.get("/projects/{project_id}/agents/handoffs", response_model=CollectionResponse)
    def agent_handoffs(project_id: str, task_id: str | None = None) -> dict[str, Any]:
        items = [
            item.model_dump(mode="json")
            for item in workbench.agents.list_handoffs(project_id, task_id)
        ]
        return {"items": items, "total": len(items)}

    @router.post(
        "/projects/{project_id}/agents/handoffs",
        response_model=ObjectResponse,
        status_code=201,
    )
    def create_agent_handoff(
        project_id: str,
        payload: AgentHandoffRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.agents.create_handoff(project_id, **payload.model_dump())
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/agents", response_model=ObjectResponse, status_code=201)
    def create_agent_task(project_id: str, payload: AgentTaskCreateRequest) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        task = workbench.agents.create_task(project_id=project_id, **payload.model_dump())
        return {"item": task.model_dump(mode="json")}

    @router.get("/projects/{project_id}/agents/{task_id}", response_model=ObjectResponse)
    def get_agent_task(project_id: str, task_id: str) -> dict[str, Any]:
        return {"item": workbench.agents.get_task(project_id, task_id).model_dump(mode="json")}

    @router.patch("/projects/{project_id}/agents/{task_id}", response_model=ObjectResponse)
    def update_agent_task(
        project_id: str,
        task_id: str,
        payload: AgentTaskUpdateRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.agents.update_task(project_id, task_id, payload.changes())
        return {"item": item.model_dump(mode="json")}

    @router.delete("/projects/{project_id}/agents/{task_id}", status_code=204)
    def delete_agent_task(project_id: str, task_id: str) -> Response:
        _require_local_execution(execution_enabled)
        workbench.agents.delete_task(project_id, task_id)
        return Response(status_code=204)

    @router.post(
        "/projects/{project_id}/agents/{task_id}/dependencies",
        response_model=ObjectResponse,
    )
    def add_agent_dependency(
        project_id: str,
        task_id: str,
        payload: AgentDependencyRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.agents.add_dependency(project_id, task_id, payload.dependency_id)
        return {"item": item.model_dump(mode="json")}

    @router.delete(
        "/projects/{project_id}/agents/{task_id}/dependencies/{dependency_id}",
        response_model=ObjectResponse,
    )
    def remove_agent_dependency(
        project_id: str,
        task_id: str,
        dependency_id: str,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.agents.remove_dependency(project_id, task_id, dependency_id)
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/agents/{task_id}/unblock", response_model=ObjectResponse)
    def unblock_agent_task(
        project_id: str,
        task_id: str,
        payload: ConfirmedRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.agents.unblock(project_id, task_id, confirmed=payload.confirmed)
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/agents/{task_id}/context", response_model=ObjectResponse)
    def build_agent_context(
        project_id: str,
        task_id: str,
        refresh: bool = False,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.agents.build_context(project_id, task_id, refresh=refresh)
        return {"item": item.model_dump(mode="json")}

    @router.get(
        "/projects/{project_id}/agents/{task_id}/context/{context_id}",
        response_model=ObjectResponse,
    )
    def get_agent_context(
        project_id: str,
        task_id: str,
        context_id: str,
    ) -> dict[str, Any]:
        task = workbench.agents.get_task(project_id, task_id)
        item = workbench.agents.get_context(project_id, context_id)
        if item.task_id != task.id:
            raise AgentRuntimeError("Context bundle does not belong to this task.")
        return {"item": item.model_dump(mode="json")}

    @router.get(
        "/projects/{project_id}/agents/{task_id}/attempts",
        response_model=CollectionResponse,
    )
    def agent_attempts(project_id: str, task_id: str) -> dict[str, Any]:
        items = [
            item.model_dump(mode="json")
            for item in workbench.agents.list_attempts(project_id, task_id)
        ]
        return {"items": items, "total": len(items)}

    @router.get(
        "/projects/{project_id}/agents/{task_id}/attempts/{attempt_id}",
        response_model=ObjectResponse,
    )
    def agent_attempt(project_id: str, task_id: str, attempt_id: str) -> dict[str, Any]:
        item = workbench.agents.get_attempt(project_id, attempt_id)
        if item.task_id != task_id:
            raise AgentRuntimeError("Attempt does not belong to this task.")
        return {"item": item.model_dump(mode="json")}

    @router.get("/projects/{project_id}/agents/{task_id}/attempts/{attempt_id}/log")
    def agent_attempt_log(
        project_id: str,
        task_id: str,
        attempt_id: str,
        tail_bytes: int = Query(default=100_000, ge=1, le=2_000_000),
    ) -> dict[str, str]:
        item = workbench.agents.get_attempt(project_id, attempt_id)
        if item.task_id != task_id:
            raise AgentRuntimeError("Attempt does not belong to this task.")
        return {"content": workbench.agents.read_log(project_id, attempt_id, tail_bytes=tail_bytes)}

    @router.get(
        "/projects/{project_id}/agents/{task_id}/events",
        response_model=CollectionResponse,
    )
    def agent_events(
        project_id: str,
        task_id: str,
        after: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        items = [
            item.model_dump(mode="json")
            for item in workbench.agents.events(project_id, task_id, after=after)
        ]
        return {"items": items, "total": len(items)}

    @router.get("/projects/{project_id}/agents/{task_id}/events/stream")
    def agent_event_stream(
        project_id: str,
        task_id: str,
        after: int = Query(default=0, ge=0),
    ) -> StreamingResponse:
        return StreamingResponse(
            workbench.agents.event_stream(project_id, task_id, after=after),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/projects/{project_id}/agents/{task_id}/start", response_model=ObjectResponse)
    def start_agent_task(
        project_id: str,
        task_id: str,
        payload: AgentStartRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.agents.start(project_id, task_id, **payload.model_dump())
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/agents/{task_id}/cancel", response_model=ObjectResponse)
    def cancel_agent_task(
        project_id: str,
        task_id: str,
        payload: AgentCancelRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.agents.cancel(project_id, task_id, propagate=payload.propagate)
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/agents/{task_id}/retry", response_model=ObjectResponse)
    def retry_agent_task(
        project_id: str,
        task_id: str,
        payload: AgentRetryRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.agents.retry(project_id, task_id, **payload.model_dump())
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/agents/{task_id}/verify", response_model=ObjectResponse)
    def verify_agent_task(
        project_id: str,
        task_id: str,
        attempt_id: str | None = None,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.agents.verify(project_id, task_id, attempt_id)
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/agents/{task_id}/approvals/{approval_id}/approve",
        response_model=ObjectResponse,
    )
    def approve_agent_gate(
        project_id: str,
        task_id: str,
        approval_id: str,
        payload: AgentApprovalDecisionRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        gate = next(
            (
                item
                for item in workbench.agents.list_approvals(project_id)
                if item.id == approval_id
            ),
            None,
        )
        if gate is None or gate.task_id != task_id:
            raise AgentRuntimeError("Approval does not belong to this task.")
        item = workbench.agents.decide_approval(
            project_id,
            approval_id,
            approve=True,
            **payload.model_dump(),
        )
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/agents/{task_id}/approvals/{approval_id}/reject",
        response_model=ObjectResponse,
    )
    def reject_agent_gate(
        project_id: str,
        task_id: str,
        approval_id: str,
        payload: AgentApprovalDecisionRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        gate = next(
            (
                item
                for item in workbench.agents.list_approvals(project_id)
                if item.id == approval_id
            ),
            None,
        )
        if gate is None or gate.task_id != task_id:
            raise AgentRuntimeError("Approval does not belong to this task.")
        item = workbench.agents.decide_approval(
            project_id,
            approval_id,
            approve=False,
            **payload.model_dump(),
        )
        return {"item": item.model_dump(mode="json")}

    @router.get(
        "/projects/{project_id}/agents/{task_id}/patches",
        response_model=CollectionResponse,
    )
    def agent_patches(project_id: str, task_id: str) -> dict[str, Any]:
        items = [
            item.model_dump(mode="json")
            for item in workbench.agents.list_patches(project_id, task_id)
        ]
        return {"items": items, "total": len(items)}

    @router.get("/projects/{project_id}/agents/{task_id}/patches/{patch_id}/diff")
    def agent_patch_diff(project_id: str, task_id: str, patch_id: str) -> Response:
        patch = workbench.agents.get_patch(project_id, patch_id)
        if patch.task_id != task_id:
            raise AgentRuntimeError("Patch does not belong to this task.")
        return Response(
            workbench.agents.patch_diff(project_id, patch_id),
            media_type="text/x-diff",
        )

    @router.post(
        "/projects/{project_id}/agents/{task_id}/patches/{patch_id}/decision",
        response_model=ObjectResponse,
    )
    def decide_agent_patch(
        project_id: str,
        task_id: str,
        patch_id: str,
        payload: AgentPatchDecisionRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        patch = workbench.agents.get_patch(project_id, patch_id)
        if patch.task_id != task_id:
            raise AgentRuntimeError("Patch does not belong to this task.")
        item = workbench.agents.decide_patch(project_id, patch_id, **payload.model_dump())
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/agents/{task_id}/accept", response_model=ObjectResponse)
    def accept_agent_output(
        project_id: str,
        task_id: str,
        payload: AgentOutputAcceptRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.agents.accept_output(project_id, task_id, confirmed=payload.confirmed)
        return {"item": item.model_dump(mode="json")}

    @router.post(
        "/projects/{project_id}/agents/{task_id}/writing/accept",
        response_model=ObjectResponse,
    )
    def accept_agent_writing(
        project_id: str,
        task_id: str,
        payload: AgentWritingAcceptRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        return {
            "item": workbench.agents.accept_writing_patch(
                project_id,
                task_id,
                **payload.model_dump(),
            )
        }

    @router.post(
        "/projects/{project_id}/agents/{task_id}/experiment/launch",
        response_model=ObjectResponse,
    )
    def launch_agent_experiment(
        project_id: str,
        task_id: str,
        payload: AgentExperimentLaunchRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        return {
            "item": workbench.agents.launch_experiment(
                project_id,
                task_id,
                **payload.model_dump(),
            )
        }

    @router.post(
        "/projects/{project_id}/agents/{task_id}/claim/accept",
        response_model=ObjectResponse,
    )
    def accept_agent_claim(
        project_id: str,
        task_id: str,
        payload: AgentClaimAcceptRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        item = workbench.agents.accept_claim_candidate(
            project_id,
            task_id,
            **payload.model_dump(),
        )
        return {"item": item.model_dump(mode="json")}

    @router.post("/projects/{project_id}/agents/{task_id}/run", response_model=ObjectResponse)
    def run_agent_task(
        project_id: str,
        task_id: str,
        payload: AgentRunRequest,
    ) -> dict[str, Any]:
        _require_local_execution(execution_enabled)
        if not payload.dry_run and not payload.confirmed:
            raise WorkflowError("Agent execution requires explicit confirmation.")
        task = workbench.agents.get_task(project_id, task_id)
        if task.backend != payload.backend:
            task = workbench.agents.update_task(
                project_id,
                task_id,
                {"backend": payload.backend},
            )
        if payload.dry_run:
            bundle = workbench.agents.build_context(project_id, task_id)
            return {
                "item": {
                    "status": "dry_run",
                    "task": task.model_dump(mode="json"),
                    "context": bundle.model_dump(mode="json"),
                    "notice": "No backend was invoked and no repository command was run.",
                }
            }
        _require_local_execution(execution_enabled)
        item = workbench.agents.start(
            project_id,
            task_id,
            confirmed=payload.confirmed,
            asynchronous=False,
        )
        return {"item": item.model_dump(mode="json")}

    @router.get("/evidence-graph", response_model=EvidenceGraphResponse)
    def evidence_graph(
        project_id: str | None = None, limit: int = Query(default=1_000, ge=50, le=5_000)
    ) -> dict[str, Any]:
        return workbench.evidence_graph(project_id=project_id, limit=limit)

    @router.get("/settings", response_model=ObjectResponse)
    def settings() -> dict[str, Any]:
        return {"item": workbench.settings()}

    @router.get("/plugins", response_model=CollectionResponse)
    def plugins() -> dict[str, Any]:
        items = ExtensionManager(
            workbench.workspace, preferences_dir=workbench.preferences.config_dir
        ).list()
        return {"items": items, "total": len(items)}

    @router.get("/plugins/{plugin_id}", response_model=ObjectResponse)
    def plugin(plugin_id: str) -> dict[str, Any]:
        item = ExtensionManager(
            workbench.workspace, preferences_dir=workbench.preferences.config_dir
        ).show(plugin_id)
        return {"item": item}

    @router.post("/plugins/{plugin_id}/enable", response_model=ObjectResponse)
    def enable_plugin(plugin_id: str) -> dict[str, Any]:
        item = ExtensionManager(
            workbench.workspace, preferences_dir=workbench.preferences.config_dir
        ).enable(plugin_id)
        return {"item": item}

    @router.post("/plugins/{plugin_id}/disable", response_model=ObjectResponse)
    def disable_plugin(plugin_id: str) -> dict[str, Any]:
        item = ExtensionManager(
            workbench.workspace, preferences_dir=workbench.preferences.config_dir
        ).disable(plugin_id)
        return {"item": item}

    @router.post("/plugins/{plugin_id}/test", response_model=ObjectResponse)
    def test_plugin(plugin_id: str) -> dict[str, Any]:
        item = ExtensionManager(
            workbench.workspace, preferences_dir=workbench.preferences.config_dir
        ).test(plugin_id)
        return {"item": item}

    @router.put("/plugins/{plugin_id}/config", response_model=ObjectResponse)
    def configure_plugin(plugin_id: str, payload: PluginConfigurationRequest) -> dict[str, Any]:
        item = ExtensionManager(
            workbench.workspace, preferences_dir=workbench.preferences.config_dir
        ).configure(
            plugin_id,
            workspace=payload.workspace,
            user=payload.user,
            secret_environment=payload.secret_environment,
        )
        return {"item": item}

    @router.get("/doctor", response_model=ObjectResponse)
    def doctor() -> dict[str, Any]:
        return {
            "item": WorkspaceDoctor(
                workbench.workspace, preferences_dir=workbench.preferences.config_dir
            ).run()
        }

    @router.get("/migrations/preview", response_model=ObjectResponse)
    def migration_preview() -> dict[str, Any]:
        return {"item": MigrationService(workbench.workspace).preview()}

    @router.post("/migrations", response_model=ObjectResponse)
    def migrate_workspace(payload: MigrationApplyRequest) -> dict[str, Any]:
        _require_confirmed(payload.confirmed, "Workspace migration")
        _require_local_execution(execution_enabled)
        return {"item": MigrationService(workbench.workspace).migrate()}

    @router.post("/backups", response_model=ObjectResponse)
    def create_backup(payload: BackupCreateRequest) -> dict[str, Any]:
        _require_confirmed(payload.confirmed, "Workspace backup")
        _require_local_execution(execution_enabled)
        return {
            "item": WorkspaceBackup(workbench.workspace).create(
                payload.output,
                include_pdfs=payload.include_pdfs,
                include_artifacts=payload.include_artifacts,
            )
        }

    @router.post("/restore/preview", response_model=ObjectResponse)
    def restore_preview(payload: RestorePreviewRequest) -> dict[str, Any]:
        return {"item": WorkspaceBackup.inspect(payload.archive, payload.destination)}

    @router.post("/restore", response_model=ObjectResponse)
    def restore_workspace(payload: RestoreApplyRequest) -> dict[str, Any]:
        _require_confirmed(payload.confirmed, "Workspace restore")
        _require_local_execution(execution_enabled)
        return {
            "item": WorkspaceBackup.restore(
                payload.archive,
                payload.destination,
                overwrite=payload.overwrite,
                migrate=payload.migrate,
            )
        }

    return router


def _audit_import_batch(
    workbench: WorkbenchSession,
    batch: Any,
    operation: str,
    *,
    old_hash: str | None = None,
) -> None:
    path = workbench.workspace / "imports" / "batches" / f"{batch.id}.yaml"
    workbench.audit_path_mutation(
        path=path,
        object_type="import_batch",
        object_id=batch.id,
        operation=operation,
        old_hash=old_hash,
    )


def _require_local_execution(enabled: bool) -> None:
    if not enabled:
        raise LocalExecutionDisabledError(
            "Local experiment execution is disabled for non-loopback server bindings."
        )


def _require_confirmed(confirmed: bool, operation: str) -> None:
    if not confirmed:
        raise ValueError(f"{operation} requires explicit confirmation.")


async def _watch_workspace(workbench: ResearchWorkbench, stop_event: asyncio.Event) -> None:
    try:
        async for changes in awatch(workbench.workspace, stop_event=stop_event, debounce=500):
            meaningful = False
            for _change, raw_path in changes:
                path = Path(raw_path)
                try:
                    relative = path.resolve(strict=False).relative_to(workbench.workspace)
                except ValueError:
                    continue
                if ".researchinfra" in relative.parts and (
                    "cache" in relative.parts or relative.name == "audit.jsonl"
                ):
                    continue
                meaningful = True
                break
            if meaningful:
                await asyncio.to_thread(workbench.index.rebuild)
                await asyncio.to_thread(workbench.semantic.rebuild_lexical)
    except asyncio.CancelledError:
        return


def _install_error_handlers(app: FastAPI, workbench: WorkbenchSession) -> None:
    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return _error_response(
            422,
            "invalid_request",
            "The request did not match the API contract.",
            {"errors": exc.errors()},
        )

    @app.exception_handler(EditConflictError)
    async def edit_conflict(_request: Request, exc: EditConflictError) -> JSONResponse:
        return _error_response(409, "edit_conflict", str(exc))

    @app.exception_handler(NoWorkspaceSelectedError)
    async def no_workspace(_request: Request, exc: NoWorkspaceSelectedError) -> JSONResponse:
        return _error_response(409, "workspace_required", str(exc))

    @app.exception_handler(LauncherDisabledError)
    async def launcher_disabled(_request: Request, exc: LauncherDisabledError) -> JSONResponse:
        return _error_response(403, "launcher_disabled", str(exc))

    @app.exception_handler(LocalExecutionDisabledError)
    async def execution_disabled(
        _request: Request, exc: LocalExecutionDisabledError
    ) -> JSONResponse:
        return _error_response(403, "local_execution_disabled", str(exc))

    @app.exception_handler(ExecutionUnavailableError)
    async def execution_unavailable(
        _request: Request, exc: ExecutionUnavailableError
    ) -> JSONResponse:
        return _error_response(501, "optional_capability_unavailable", str(exc))

    @app.exception_handler(RemoteConnectionError)
    async def remote_connection_error(
        _request: Request, exc: RemoteConnectionError
    ) -> JSONResponse:
        return _error_response(503, "remote_unavailable", str(exc))

    @app.exception_handler(ImportLimitError)
    async def import_limit(_request: Request, exc: ImportLimitError) -> JSONResponse:
        return _error_response(413, "import_limit_exceeded", str(exc))

    @app.exception_handler(ImportBatchNotFoundError)
    async def import_not_found(_request: Request, exc: ImportBatchNotFoundError) -> JSONResponse:
        return _error_response(404, "import_not_found", str(exc))

    @app.exception_handler(ImportRemoteError)
    async def import_remote(_request: Request, exc: ImportRemoteError) -> JSONResponse:
        return _error_response(502, "remote_import_failed", str(exc))

    @app.exception_handler(ImportParseError)
    @app.exception_handler(ImportServiceError)
    async def import_error(_request: Request, exc: ImportServiceError) -> JSONResponse:
        return _error_response(400, "invalid_import", str(exc))

    @app.exception_handler(UnsafeWorkspacePathError)
    @app.exception_handler(UnsupportedEditableFileError)
    async def unsafe_path(_request: Request, exc: Exception) -> JSONResponse:
        return _error_response(400, "unsafe_workspace_path", str(exc))

    @app.exception_handler(FileNotFoundError)
    @app.exception_handler(DocumentNotFoundError)
    @app.exception_handler(SourceNotFoundError)
    @app.exception_handler(InboxItemNotFoundError)
    async def not_found(_request: Request, exc: Exception) -> JSONResponse:
        return _error_response(404, "not_found", _safe_message(exc, workbench))

    @app.exception_handler(WorkspaceDataError)
    async def malformed_workspace(_request: Request, exc: WorkspaceDataError) -> JSONResponse:
        return _error_response(422, "malformed_workspace_file", _safe_message(exc, workbench))

    @app.exception_handler(WorkspaceError)
    async def workspace_error(_request: Request, exc: WorkspaceError) -> JSONResponse:
        return _error_response(400, "invalid_workspace", _safe_message(exc, workbench))

    @app.exception_handler(EvidenceStoreError)
    @app.exception_handler(ExperimentTrackingError)
    @app.exception_handler(RemoteExecutionError)
    @app.exception_handler(WorkflowError)
    @app.exception_handler(RetrievalError)
    @app.exception_handler(RuntimeError)
    @app.exception_handler(ValueError)
    async def domain_error(_request: Request, exc: Exception) -> JSONResponse:
        return _error_response(400, "invalid_operation", _safe_message(exc, workbench))

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return _error_response(exc.status_code, "http_error", str(exc.detail))


def _safe_message(exc: Exception, workbench: WorkbenchSession) -> str:
    message = str(exc)
    if workbench.current is not None:
        message = message.replace(str(workbench.current.workspace), "<workspace>")
    return redact_sensitive_text(message)


def _error_response(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    body = ApiErrorResponse(error={"code": code, "message": message, "details": details or {}})
    return JSONResponse(status_code=status_code, content=body.model_dump(mode="json"))


class SPAStaticFiles(StaticFiles):
    """Serve ``index.html`` for client-side routes while preserving asset 404s."""

    async def get_response(self, path: str, scope: dict[str, Any]) -> Response:
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404 or Path(path).suffix:
                raise
            return await super().get_response("index.html", scope)
        if response.status_code != 404 or Path(path).suffix:
            return response
        return await super().get_response("index.html", scope)
