"""Application facade shared by the local GUI and CLI-facing services."""

from __future__ import annotations

import hashlib
import shutil
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from researchinfra import __version__
from researchinfra.agent_runtime import AgentRuntimeService
from researchinfra.application.evidence import ClaimStore, EvidenceStore, EvidenceStoreError
from researchinfra.application.storage import AuditLog, EditableFileService, SafeWorkspacePaths
from researchinfra.claims import ClaimService
from researchinfra.discovery import Inbox
from researchinfra.documents import DocumentStore
from researchinfra.experiment_tracking import ExperimentTracker
from researchinfra.imports import ImportService
from researchinfra.indexing import WorkspaceIndex
from researchinfra.model_registry import ModelRegistry
from researchinfra.paper_workspace import PaperWorkspaceError, PaperWorkspaceService
from researchinfra.remote_execution import RemoteExecutionService, RemoteProfileStore
from researchinfra.results import ResultRegistry
from researchinfra.retrieval import SemanticEvidenceEngine, check_numeric_consistency
from researchinfra.schemas import (
    CandidateClaim,
    Claim,
    EvidenceLink,
    FigureRecord,
    Project,
    Run,
    TableRecord,
)
from researchinfra.sources import SourceRegistry
from researchinfra.workflows import ExperimentService, ProjectService
from researchinfra.workspace import load_workspace_config, require_workspace
from researchinfra.workspace_files import (
    content_hash,
    read_yaml_mapping,
    validate_yaml_model,
)


class ResearchWorkbench:
    """High-level, workspace-bound queries and commands for the GUI."""

    def __init__(
        self,
        workspace: str | Path,
        *,
        user_config_dir: str | Path | None = None,
        reconcile_agents: bool = True,
    ) -> None:
        self.workspace = require_workspace(workspace)
        self.paths = SafeWorkspacePaths(self.workspace)
        self.audit = AuditLog(self.workspace)
        self.files = EditableFileService(self.workspace, self.audit)
        self.sources = SourceRegistry(self.workspace)
        self.inbox = Inbox(self.workspace)
        self.documents = DocumentStore(self.workspace)
        self.projects = ProjectService(self.workspace)
        self.experiments = ExperimentService(self.workspace)
        self.experiment_tracker = ExperimentTracker(self.workspace)
        self.remote_execution = RemoteExecutionService(
            self.workspace,
            profile_store=RemoteProfileStore(user_config_dir),
        )
        self.results = ResultRegistry(self.workspace)
        self.claims = ClaimStore(self.workspace, self.audit)
        self.evidence = EvidenceStore(self.workspace, self.audit)
        self.index = WorkspaceIndex(self.workspace)
        self.semantic = SemanticEvidenceEngine(self.workspace)
        self.imports = ImportService(self.workspace)
        self.paper = PaperWorkspaceService(self.workspace, audit=self.audit)
        self.agents = AgentRuntimeService(
            self.workspace,
            audit=self.audit,
            reconcile_on_init=reconcile_agents,
        )
        self.watcher_running = False

    def workspace_metadata(self) -> dict[str, Any]:
        config = load_workspace_config(self.workspace)
        return {
            "name": config.name,
            "description": config.description,
            "schema_version": config.schema_version,
            "package_version": __version__,
            "workspace_path": ".",
        }

    def dashboard(self) -> dict[str, Any]:
        projects = self.projects.list()
        inbox_items = self.inbox.list(status="new")
        running_or_failed: list[dict[str, Any]] = []
        claim_attention: list[dict[str, Any]] = []
        agent_review: list[dict[str, Any]] = []
        submission_blockers: list[dict[str, Any]] = []
        for project in projects:
            for run in self.list_runs(project.id):
                if run.status in {"running", "failed", "interrupted"}:
                    running_or_failed.append(
                        {"project_id": project.id, **run.model_dump(mode="json")}
                    )
            for claim in self.list_claims(project.id):
                if claim["support_state"] in {"missing", "partial", "contradicted"}:
                    claim_attention.append({"project_id": project.id, **claim})
            for task in self.agents.list_tasks(project.id):
                if task.status in {
                    "blocked",
                    "waiting_for_human",
                    "needs_review",
                    "failed",
                }:
                    agent_review.append({"project_id": project.id, **task.model_dump(mode="json")})
            latest_paper_check = self.paper.latest_check(project.id)
            if latest_paper_check:
                warnings = [
                    f"{item.category}: {item.message}"
                    for item in latest_paper_check.findings
                    if item.status in {"error", "needs_human_verification"}
                ]
                if warnings:
                    submission_blockers.append(
                        {
                            "project_id": project.id,
                            "path": self.paths.relative(
                                self.projects.path_for(project) / "paper" / "check_report.md"
                            ),
                            "warnings": warnings,
                        }
                    )
            blocker_path = self.projects.path_for(project) / "paper"
            for report in blocker_path.glob("*/check_report.md"):
                text = report.read_text(encoding="utf-8")
                warnings = [
                    line.removeprefix("- ").strip()
                    for line in text.splitlines()
                    if line.startswith("- ") and not line.startswith(("- Venue", "- Status"))
                ]
                if warnings:
                    submission_blockers.append(
                        {
                            "project_id": project.id,
                            "path": self.paths.relative(report),
                            "warnings": warnings,
                        }
                    )
        batches = self.imports.batches.list()
        imported_source_ids = {
            item.source_id
            for batch in batches
            for item in batch.items
            if item.source_id is not None
        }
        unextracted = [
            source.model_dump(mode="json")
            for source in self.sources.list()
            if source.id in imported_source_ids
            and self.documents.find_by_source_id(source.id) is None
            and source.local is not None
        ]
        return {
            "active_projects": [
                item.model_dump(mode="json")
                for item in projects
                if item.status in {"planning", "active"}
            ],
            "unprocessed_inbox": [item.model_dump(mode="json") for item in inbox_items],
            "running_or_failed_runs": running_or_failed,
            "claim_attention": claim_attention,
            "agent_review": agent_review,
            "submission_blockers": submission_blockers,
            "recent_changes": self.recent_changes(),
            "warnings": self.diagnostics()["warnings"],
            "imports": {
                "interrupted": [
                    item.model_dump(mode="json") for item in batches if item.status == "interrupted"
                ],
                "failed": [
                    item.model_dump(mode="json") for item in batches if item.status == "failed"
                ],
                "recent": [
                    item.model_dump(mode="json")
                    for item in batches
                    if item.status in {"completed", "completed_with_warnings"}
                ][:5],
                "unextracted_sources": unextracted,
                "duplicate_attention": [
                    {
                        "batch_id": batch.id,
                        "candidate_id": item.candidate.id,
                        "title": item.candidate.title,
                    }
                    for batch in batches
                    if batch.status == "preview"
                    for item in batch.items
                    if item.candidate.duplicate is not None
                ],
            },
            "experiment_attention": self._experiment_attention(projects),
        }

    def _experiment_attention(self, projects: list[Project]) -> dict[str, list[dict[str, Any]]]:
        attention: dict[str, list[dict[str, Any]]] = {
            "missing_baselines": [],
            "incomplete_seed_groups": [],
            "stale_tables": [],
            "stale_figures": [],
            "stale_claims": [],
        }
        for project in projects:
            coverage = self.experiment_tracker.coverage(project.id)
            attention["missing_baselines"].extend(
                {"project_id": project.id, "baseline_id": item}
                for item in coverage["missing_baselines"]
            )
            for family, seeds in coverage["seed_coverage"].items():
                if seeds["missing"]:
                    attention["incomplete_seed_groups"].append(
                        {"project_id": project.id, "family": family, **seeds}
                    )
            stale = self.experiment_tracker.inspect_stale(project.id)
            attention["stale_tables"].extend(
                {"project_id": project.id, **item} for item in stale["tables"] if item["stale"]
            )
            attention["stale_figures"].extend(
                {"project_id": project.id, **item} for item in stale["figures"] if item["stale"]
            )
            attention["stale_claims"].extend(
                {"project_id": project.id, **item} for item in stale["affected_claims"]
            )
        return attention

    def onboarding_steps(self) -> list[dict[str, Any]]:
        """Derive first-run progress from real canonical workspace objects."""

        sources = self.sources.list()
        documents = self.documents.list()
        evidence = self.evidence.list()
        projects = self.projects.list()
        claims = [claim for project in projects for claim in self.list_claims(project.id)]
        return [
            {"id": "import", "label": "Import papers or bibliography", "complete": bool(sources)},
            {"id": "inspect", "label": "Inspect extracted text", "complete": bool(documents)},
            {"id": "evidence", "label": "Save evidence", "complete": bool(evidence)},
            {"id": "project", "label": "Create a project", "complete": bool(projects)},
            {
                "id": "claim",
                "label": "Connect evidence to a claim",
                "complete": any(claim.get("evidence") for claim in claims),
            },
        ]

    def diagnostics(self) -> dict[str, Any]:
        warnings: list[dict[str, str]] = []
        for path in sorted(self.workspace.rglob("*.yaml")):
            if ".researchinfra/cache" in str(path.relative_to(self.workspace)):
                continue
            try:
                yaml.safe_load(path.read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError) as exc:
                warnings.append(
                    {
                        "code": "malformed_yaml",
                        "message": str(exc).splitlines()[0],
                        "relative_path": self.paths.relative(path),
                    }
                )
        return {
            "warnings": warnings,
            "index": self.index.status(),
            "semantic_index": self.semantic.status(),
            "watcher": {"running": self.watcher_running},
            "latex": {
                "latexmk": bool(shutil.which("latexmk")),
                "pdflatex": bool(shutil.which("pdflatex")),
            },
        }

    def settings(self) -> dict[str, Any]:
        providers = ModelRegistry(self.workspace).list()
        backends = [
            {
                **backend.model_dump(mode="json"),
                "id": backend.backend,
                "human_approval_required": True,
            }
            for backend in self.agents.backend_readiness()
        ]
        return {
            **self.workspace_metadata(),
            "model_providers": providers["providers"],
            "model_defaults": providers["defaults"],
            "agent_backends": backends,
            "diagnostics": self.diagnostics(),
        }

    def recent_changes(self, *, limit: int = 30) -> list[dict[str, Any]]:
        audited = self.audit.recent(limit=limit)
        if audited:
            return audited
        files = [
            path
            for path in self.workspace.rglob("*")
            if path.is_file()
            and ".researchinfra/cache" not in str(path.relative_to(self.workspace))
        ]
        recent = sorted(files, key=lambda item: item.stat().st_mtime, reverse=True)[:limit]
        return [
            {
                "operation_id": None,
                "timestamp": datetime.fromtimestamp(
                    path.stat().st_mtime, tz=timezone.utc
                ).isoformat(),
                "object_type": "file",
                "object_id": path.stem,
                "relative_path": self.paths.relative(path),
                "operation": "external_change",
            }
            for path in recent
        ]

    def path_hash(self, path: Path) -> str | None:
        """Return a mutation snapshot without treating missing files as an error."""

        return content_hash(path.read_bytes()) if path.is_file() else None

    def audit_path_mutation(
        self,
        *,
        path: Path,
        object_type: str,
        object_id: str,
        operation: str,
        old_hash: str | None,
    ) -> None:
        """Record one canonical output of a GUI mutation without storing its contents."""

        self.audit.record(
            object_type=object_type,
            object_id=object_id,
            relative_path=self.paths.relative(path),
            old_hash=old_hash,
            new_hash=self.path_hash(path),
            operation=operation,
        )

    def list_readings(self) -> list[dict[str, Any]]:
        base = self.workspace / "memory" / "readings"
        records: list[dict[str, Any]] = []
        if not base.exists():
            return records
        for path in sorted(base.glob("*/metadata.yaml")):
            data = read_yaml_mapping(path)
            data["relative_path"] = self.paths.relative(path)
            records.append(data)
        return records

    def list_cards(self, kind: str) -> list[dict[str, Any]]:
        directory = "papers" if kind == "paper" else "ideas"
        records: list[dict[str, Any]] = []
        for path in sorted((self.workspace / "memory" / directory).glob("*.yaml")):
            data = read_yaml_mapping(path)
            data["relative_path"] = self.paths.relative(path)
            markdown = path.with_suffix(".md")
            if markdown.exists():
                data["markdown_path"] = self.paths.relative(markdown)
            records.append(data)
        return records

    def project_warnings(self, project: Project) -> list[dict[str, str]]:
        warnings: list[dict[str, str]] = []
        references = {
            "paper": (
                project.papers,
                lambda item: self.workspace / "memory" / "papers" / f"{item}.yaml",
            ),
            "reading": (
                project.readings,
                lambda item: self.workspace / "memory" / "readings" / item / "metadata.yaml",
            ),
            "idea": (
                project.ideas,
                lambda item: self.workspace / "memory" / "ideas" / f"{item}.yaml",
            ),
        }
        for kind, (identifiers, resolver) in references.items():
            for identifier in identifiers:
                if not resolver(identifier).exists():
                    warnings.append(
                        {
                            "code": "dangling_reference",
                            "message": f"Missing linked {kind}: {identifier}",
                        }
                    )
        if not project.papers and not project.readings:
            warnings.append(
                {
                    "code": "missing_literature",
                    "message": "No Paper Cards or readings are linked to this project.",
                }
            )
        if not self.list_runs(project.id):
            warnings.append(
                {
                    "code": "missing_runs",
                    "message": "No runs are recorded; result claims are unsupported.",
                }
            )
        return warnings

    def project_detail(self, project_id: str) -> dict[str, Any]:
        project = self.projects.get(project_id)
        try:
            paper_workspace = self.paper.workspace_state(project.id)
        except PaperWorkspaceError:
            paper_workspace = {
                "initialized": False,
                "paper": None,
                "sections": [],
                "citations": [],
                "claim_links": [],
                "patches": [],
                "reviews": [],
                "snapshots": [],
                "checks": None,
                "capabilities": self.paper.capabilities(),
            }
        return {
            "project": project.model_dump(mode="json"),
            "warnings": self.project_warnings(project),
            "experiments": self.list_experiments(project.id),
            "runs": [item.model_dump(mode="json") for item in self.list_runs(project.id)],
            "results": self.result_summary(project.id),
            "claims": self.list_claims(project.id),
            "drafts": self.list_drafts(project.id),
            "agents": [item.model_dump(mode="json") for item in self.agents.list_tasks(project.id)],
            "run_groups": [
                item.model_dump(mode="json")
                for item in self.experiment_tracker.list_groups(project.id)
            ],
            "analyses": [
                item.model_dump(mode="json")
                for item in self.experiment_tracker.list_analyses(project.id)
            ],
            "coverage": self.experiment_tracker.coverage(project.id),
            "stale_state": self.experiment_tracker.inspect_stale(project.id),
            "experiment_capabilities": self.experiment_tracker.capabilities(),
            "paper_workspace": paper_workspace,
        }

    def create_project(self, **values: str | None) -> Project:
        project, path = self.projects.create(
            name=str(values.get("name") or ""),
            from_idea=values.get("from_idea"),
            from_paper=values.get("from_paper"),
            from_reading=values.get("from_reading"),
        )
        project_path = path / "project.yaml"
        self.audit.record(
            object_type="project",
            object_id=project.id,
            relative_path=self.paths.relative(project_path),
            old_hash=None,
            new_hash=content_hash(project_path.read_bytes()),
            operation="create",
        )
        return project

    def update_project(self, project_id: str, changes: dict[str, Any]) -> Project:
        before = self.projects.get(project_id)
        path = self.projects.path_for(before) / "project.yaml"
        old_hash = content_hash(path.read_bytes())
        updated = self.projects.update(project_id, **changes)
        self.audit.record(
            object_type="project",
            object_id=updated.id,
            relative_path=self.paths.relative(path),
            old_hash=old_hash,
            new_hash=content_hash(path.read_bytes()),
            operation="update",
        )
        return updated

    def list_experiments(self, project_id: str) -> list[dict[str, Any]]:
        project = self.projects.get(project_id)
        base = self.projects.path_for(project) / "experiments"
        baseline_data = read_yaml_mapping(base / "baseline_registry.yaml")
        ablation_data = read_yaml_mapping(base / "ablation_matrix.yaml")
        runs = self.list_runs(project.id)
        return [
            {
                "id": experiment_id,
                "project_id": project.id,
                "title": experiment_id.replace("-", " ").title(),
                "status": _experiment_status(experiment_id, runs),
                "question": project.research_question,
                "hypothesis": project.thesis,
                "datasets": sorted(
                    {
                        dataset
                        for run in runs
                        if run.experiment_id == experiment_id and run.configuration
                        for dataset in run.configuration.dataset_ids
                    }
                ),
                "metrics": sorted(
                    {
                        name
                        for run in runs
                        if run.experiment_id == experiment_id
                        for name in run.metrics
                    }
                ),
                "risks": project.risks,
                "baselines": baseline_data.get("baselines", []),
                "ablations": ablation_data.get("ablations", []),
                "run_count": sum(run.experiment_id == experiment_id for run in runs),
                "plan_path": self.paths.relative(base / "experiment_plan.md")
                if (base / "experiment_plan.md").exists()
                else None,
            }
            for experiment_id in project.experiments
        ]

    def list_runs(self, project_id: str) -> list[Run]:
        return self.experiment_tracker.list_runs(project_id)

    def result_summary(self, project_id: str) -> dict[str, Any]:
        project = self.projects.get(project_id)
        base = self.projects.path_for(project)
        run_path = base / "experiments" / "run_registry.yaml"
        runs = self.list_runs(project.id)
        metrics = [
            {
                "id": f"metric-{run.id}-{_slug(name)}",
                "run_id": run.id,
                "experiment_id": run.experiment_id,
                "name": name,
                "value": value,
                "source_path": self.paths.relative(run_path),
            }
            for run in runs
            for name, value in run.metrics.items()
        ]
        tables = self._validated_files(base / "tables", TableRecord)
        figures = self._validated_files(base / "figures", FigureRecord)
        return {"metrics": metrics, "tables": tables, "figures": figures}

    def create_run(self, project_id: str, experiment_id: str, metrics: dict[str, Any]) -> Run:
        run, path = self.experiments.add_run(
            project_id=project_id,
            experiment_id=experiment_id,
            metrics=metrics,
        )
        self.audit.record(
            object_type="run",
            object_id=run.id,
            relative_path=self.paths.relative(path),
            old_hash=None,
            new_hash=content_hash(path.read_bytes()),
            operation="create",
        )
        return run

    def list_claims(self, project_id: str) -> list[dict[str, Any]]:
        project = self.projects.get(project_id)
        base = self.projects.path_for(project)
        checked_path = base / "claims" / "claim_evidence.yaml"
        checked_data = read_yaml_mapping(checked_path)
        checked_items = checked_data.get("claims", [])
        checked_by_text = {
            str(item.get("text")): item
            for item in checked_items
            if isinstance(item, dict) and item.get("text")
        }
        records: list[dict[str, Any]] = []
        for index, reference in enumerate(project.claims, start=1):
            claim_path = self.workspace / "memory" / "claims" / f"{reference}.yaml"
            if claim_path.exists():
                claim = self.claims.get(reference)
                text = claim.text
                evidence = [item.model_dump(mode="json") for item in claim.evidence]
                claim_status = claim.status
                claim_id = claim.id
            else:
                text = reference
                evidence = []
                claim_status = "hypothesis"
                claim_id = f"claim-{index:04d}"
            checked = checked_by_text.get(text, {})
            records.append(
                {
                    "id": claim_id,
                    "text": text,
                    "status": claim_status,
                    "support_state": checked.get("status", "partial" if evidence else "missing"),
                    "evidence": checked.get("evidence", evidence),
                    "warnings": checked.get("warnings", []),
                    "draft_occurrences": self._draft_occurrences(project.id, text),
                    "managed": claim_path.exists(),
                }
            )
        return records

    def create_claim(
        self,
        project_id: str,
        *,
        text: str,
        status: str = "hypothesis",
        owner: str | None = None,
    ) -> Claim:
        clean_text = text.strip()
        if not clean_text:
            raise EvidenceStoreError("Claim text must not be empty.")
        digest = hashlib.sha256(clean_text.encode("utf-8")).hexdigest()[:8]
        claim = Claim(
            id=f"claim-{_slug(clean_text)[:40]}-{digest}",
            text=clean_text,
            status=status,  # type: ignore[arg-type]
            owner=owner,
        )
        self.claims.write(claim)
        project = self.projects.get(project_id)
        if claim.id not in project.claims:
            self.update_project(project.id, {"claims": [*project.claims, claim.id]})
        self.run_claim_check(project.id)
        return claim

    def accept_candidate_claim(self, candidate: CandidateClaim) -> Claim:
        """Validate draft provenance, then create one explicitly accepted canonical claim."""

        self.semantic.validate_candidate(candidate)
        return self.create_claim(candidate.project_id, text=candidate.candidate_text)

    def numeric_claim_check(
        self,
        claim_text: str,
        structured_evidence: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Run the conservative structured numeric consistency check."""

        return check_numeric_consistency(claim_text, structured_evidence).model_dump(mode="json")

    def numeric_check_for_claim(self, project_id: str, claim_id: str) -> dict[str, Any]:
        """Resolve linked run/table/metric values and compare an unambiguous claim number."""

        self.projects.get(project_id)
        claim = self.claims.get(claim_id)
        summary = self.result_summary(project_id)
        metrics = {str(item["id"]): item for item in summary["metrics"]}
        tables = {str(item["id"]): item for item in summary["tables"]}
        runs = {item.id: item for item in self.list_runs(project_id)}
        stale = self.experiment_tracker.inspect_stale(project_id)
        stale_ids = {
            item["id"]
            for category in ("analyses", "tables", "figures")
            for item in stale[category]
            if item["stale"]
        }
        structured: list[dict[str, Any]] = []
        for link in claim.evidence:
            if link.kind == "metric" and link.ref in metrics:
                metric = metrics[link.ref]
                if isinstance(metric.get("value"), (int, float)) and not isinstance(
                    metric.get("value"), bool
                ):
                    structured.append(
                        {
                            "id": link.ref,
                            "value": metric["value"],
                            "unit": metric.get("unit"),
                        }
                    )
            elif link.kind == "run" and link.ref in runs:
                selected = runs[link.ref]
                names = set(selected.metrics) | {item.name for item in selected.metric_series}
                for name in sorted(names):
                    observations = [item for item in selected.metric_series if item.name == name]
                    value = observations[-1].value if observations else selected.metrics.get(name)
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        structured.append(
                            {"id": f"{link.ref}:{name}", "value": value, "unit": None}
                        )
            elif link.kind == "table" and link.ref in tables:
                cells = tables[link.ref].get("cell_provenance", {})
                if cells:
                    for cell_id, cell in cells.items():
                        value = cell.get("value")
                        if isinstance(value, (int, float)) and not isinstance(value, bool):
                            structured.append(
                                {
                                    "id": f"{link.ref}:{cell_id}",
                                    "value": value,
                                    "unit": None,
                                    "contributing_run_ids": cell.get("contributing_run_ids", []),
                                    "analysis_id": cell.get("analysis_id"),
                                }
                            )
                else:
                    for row_index, row in enumerate(tables[link.ref].get("rows", [])):
                        for column, value in row.items():
                            if isinstance(value, (int, float)) and not isinstance(value, bool):
                                structured.append(
                                    {
                                        "id": f"{link.ref}:{row_index}:{column}",
                                        "value": value,
                                        "unit": None,
                                    }
                                )
        result = check_numeric_consistency(claim.text, structured)
        stale_evidence = sorted(link.ref for link in claim.evidence if link.ref in stale_ids)
        return {
            **result.model_dump(mode="json"),
            "structured_evidence": structured,
            "stale_evidence": stale_evidence,
            "warning": "Evidence changed — verification required." if stale_evidence else None,
            "needs_human_verification": result.status != "match" or bool(stale_evidence),
        }

    def update_claim(self, claim_id: str, changes: dict[str, Any]) -> Claim:
        editable = {"text", "status", "owner", "open_questions"}
        unexpected = sorted(set(changes) - editable)
        if unexpected:
            raise EvidenceStoreError(f"Claim fields are not editable: {', '.join(unexpected)}")
        claim = self.claims.get(claim_id)
        payload = claim.model_dump()
        payload.update(changes)
        updated = Claim.model_validate(payload)
        self.claims.write(updated)
        return updated

    def attach_evidence(
        self,
        claim_id: str,
        *,
        kind: str,
        reference: str,
        relationship: str = "supports",
        note: str | None = None,
    ) -> Claim:
        self._require_evidence_reference(kind, reference)
        claim = self.claims.get(claim_id)
        link = EvidenceLink(
            kind=kind,  # type: ignore[arg-type]
            ref=reference,
            relationship=relationship,  # type: ignore[arg-type]
            note=note,
        )
        evidence = [
            item for item in claim.evidence if not (item.kind == kind and item.ref == reference)
        ]
        evidence.append(link)
        return self.claims.write(claim.model_copy(update={"evidence": evidence}))

    def detach_evidence(self, claim_id: str, *, kind: str, reference: str) -> Claim:
        claim = self.claims.get(claim_id)
        evidence = [
            item for item in claim.evidence if not (item.kind == kind and item.ref == reference)
        ]
        return self.claims.write(claim.model_copy(update={"evidence": evidence}))

    def run_claim_check(self, project_id: str) -> dict[str, Any]:
        result = ClaimService(self.workspace).check(project_id, dry_run=False)
        return {
            "project_id": result.project_id,
            "claims": [
                {
                    "id": claim.claim_id,
                    "text": claim.text,
                    "support_state": claim.status,
                    "evidence": [item.model_dump(mode="json") for item in claim.evidence],
                    "warnings": claim.warnings,
                }
                for claim in result.claims
            ],
            "warnings": result.warnings,
            "report_path": self.paths.relative(result.report_path) if result.report_path else None,
        }

    def list_drafts(self, project_id: str) -> list[dict[str, Any]]:
        project = self.projects.get(project_id)
        base = self.projects.path_for(project)
        candidates = [
            *base.glob("draft/*.md"),
            *base.glob("draft/*.tex"),
            *base.glob("paper/**/*.tex"),
            *base.glob("paper/**/*.bib"),
        ]
        return [
            {
                "id": path.stem,
                "title": path.stem.replace("_", " ").replace("-", " ").title(),
                "relative_path": self.paths.relative(path),
                "format": path.suffix.lstrip("."),
                "content_hash": content_hash(path.read_bytes()),
                "modified_at": datetime.fromtimestamp(
                    path.stat().st_mtime, tz=timezone.utc
                ).isoformat(),
            }
            for path in sorted(set(candidates))
        ]

    def list_agent_tasks(self) -> list[dict[str, Any]]:
        tasks: list[dict[str, Any]] = []
        readiness = {item.backend: item for item in self.agents.backend_readiness()}
        for project in self.projects.list():
            attempts_by_task: dict[str, list[Any]] = defaultdict(list)
            for attempt in self.agents.list_attempts(project.id):
                attempts_by_task[attempt.task_id].append(attempt)
            patches_by_task: dict[str, list[Any]] = defaultdict(list)
            for patch in self.agents.list_patches(project.id):
                patches_by_task[patch.task_id].append(patch)
            approvals_by_task: dict[str, list[Any]] = defaultdict(list)
            for approval in self.agents.list_approvals(project.id):
                approvals_by_task[approval.task_id].append(approval)
            agent_base = self.projects.path_for(project) / "agents"
            for task in self.agents.list_tasks(project.id):
                result_paths = sorted((agent_base / "results").glob(f"{task.id}-*.yaml"))
                results = [read_yaml_mapping(path) for path in result_paths]
                attempt_payloads = []
                for attempt in attempts_by_task[task.id]:
                    payload = attempt.model_dump(mode="json")
                    if attempt.verification_report_id:
                        payload["verification_report"] = self.agents.get_verification(
                            project.id, attempt.verification_report_id
                        ).model_dump(mode="json")
                    attempt_payloads.append(payload)
                patches = patches_by_task[task.id]
                approvals = approvals_by_task[task.id]
                event_path = agent_base / "events" / f"{task.id}.jsonl"
                events = self.agents.events(project.id, task.id) if event_path.is_file() else []
                context = None
                if task.context_bundle_id:
                    context = self.agents.get_context(
                        project.id, task.context_bundle_id
                    ).model_dump(mode="json")
                tasks.append(
                    {
                        **task.model_dump(mode="json"),
                        "results": results,
                        "attempts": attempt_payloads,
                        "patches": [item.model_dump(mode="json") for item in patches],
                        "approvals": [item.model_dump(mode="json") for item in approvals],
                        "events": [item.model_dump(mode="json") for item in events[-100:]],
                        "context_bundle": context,
                        "backend_readiness": (
                            readiness[task.backend].model_dump(mode="json")
                            if task.backend in readiness
                            else None
                        ),
                        "backend_ready": bool(
                            readiness.get(task.backend) and readiness[task.backend].configured
                        ),
                    }
                )
        return tasks

    def evidence_graph(
        self, *, project_id: str | None = None, limit: int = 1_000
    ) -> dict[str, Any]:
        if not 50 <= limit <= 5_000:
            raise ValueError("Evidence Graph limit must be between 50 and 5,000 nodes.")
        nodes: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, Any]] = []

        def node(identifier: str, kind: str, label: str, path: str | None = None) -> None:
            nodes[identifier] = {
                "id": identifier,
                "type": kind,
                "label": label,
                "relative_path": path,
                "dangling": False,
            }

        def edge(source: str, target: str, label: str, *, relation: str | None = None) -> None:
            for identifier in (source, target):
                if identifier not in nodes:
                    nodes[identifier] = {
                        "id": identifier,
                        "type": "unknown",
                        "label": identifier,
                        "relative_path": None,
                        "dangling": True,
                    }
            edges.append(
                {
                    "id": f"edge-{len(edges) + 1}",
                    "source": source,
                    "target": target,
                    "label": label,
                    "relationship": relation,
                    "dangling": nodes[source]["dangling"] or nodes[target]["dangling"],
                }
            )

        for source in self.sources.list():
            node(source.id, "source", source.title or source.id, ".researchinfra/sources.yaml")
        for document in self.documents.list():
            node(document.id, "document", document.title or document.id, document.metadata_path)
            edge(document.id, document.source_id, "extracted from")
        for evidence in self.evidence.list(project_id=project_id):
            node(
                evidence.id, "evidence", evidence.quote[:72], f"memory/evidence/{evidence.id}.yaml"
            )
            edge(evidence.id, evidence.document_id, "selected from")
        for reading in self.list_readings():
            identifier = str(reading.get("id"))
            node(identifier, "reading", identifier, reading.get("relative_path"))
            if reading.get("source_id"):
                edge(identifier, str(reading["source_id"]), "read from")
        for card in self.list_cards("paper"):
            identifier = str(card.get("id"))
            node(
                identifier, "paper", str(card.get("title") or identifier), card.get("relative_path")
            )
            if card.get("source_id"):
                edge(identifier, str(card["source_id"]), "linked to")
        for card in self.list_cards("idea"):
            identifier = str(card.get("id"))
            node(
                identifier, "idea", str(card.get("title") or identifier), card.get("relative_path")
            )
            if card.get("from_paper"):
                edge(identifier, str(card["from_paper"]), "inspired by")

        selected_projects = [self.projects.get(project_id)] if project_id else self.projects.list()
        for project in selected_projects:
            project_path = self.projects.path_for(project)
            node(
                project.id,
                "project",
                project.title,
                self.paths.relative(project_path / "project.yaml"),
            )
            for identifier in project.ideas + project.papers + project.readings:
                edge(project.id, identifier, "linked to")
            for experiment in project.experiments:
                node(experiment, "experiment", experiment.replace("-", " ").title())
                edge(experiment, project.id, "belongs to")
            for run in self.list_runs(project.id):
                node(run.id, "run", run.id)
                edge(run.id, run.experiment_id, "belongs to")
                for metric_name in run.metrics:
                    metric_id = f"metric-{run.id}-{_slug(metric_name)}"
                    node(metric_id, "metric", metric_name)
                    edge(metric_id, run.id, "generated from")
                for artifact in run.artifact_manifest:
                    node(artifact.id, "artifact", Path(artifact.path).name, artifact.path)
                    edge(artifact.id, run.id, "generated from")
            for analysis in self.experiment_tracker.list_analyses(project.id):
                node(
                    analysis.id,
                    "analysis",
                    analysis.title,
                    self.paths.relative(
                        project_path / "experiments" / "analyses" / f"{analysis.id}.yaml"
                    ),
                )
                for run_id in analysis.run_ids:
                    edge(analysis.id, run_id, "aggregates")
            summary = self.result_summary(project.id)
            for table in summary["tables"]:
                node(table["id"], "table", table["title"], table["path"])
                for run_id in table["source_run_ids"]:
                    edge(table["id"], run_id, "generated from")
                if table.get("analysis_id"):
                    edge(table["id"], table["analysis_id"], "generated from")
            for figure in summary["figures"]:
                node(figure["id"], "figure", figure["title"], figure["path"])
                for run_id in figure["input_run_ids"]:
                    edge(figure["id"], run_id, "generated from")
                if figure.get("analysis_id"):
                    edge(figure["id"], figure["analysis_id"], "generated from")
            for claim in self.list_claims(project.id):
                node(claim["id"], "claim", claim["text"][:90])
                edge(claim["id"], project.id, "belongs to")
                for evidence_link in claim["evidence"]:
                    reference = str(evidence_link.get("ref"))
                    relationship = evidence_link.get("relationship") or "supports"
                    edge(reference, claim["id"], relationship, relation=relationship)
            for draft in self.list_drafts(project.id):
                draft_id = f"draft:{draft['relative_path']}"
                node(draft_id, "draft", draft["title"], draft["relative_path"])
                edge(draft_id, project.id, "included in")
            try:
                paper = self.paper.get_paper(project.id)
                sections = self.paper.sections(project.id)
                section_index = {item.id: item for item in sections}
                node(
                    paper.id,
                    "workspace_paper",
                    paper.title,
                    self.paths.relative(self.projects.path_for(project) / "paper" / "paper.yaml"),
                )
                edge(paper.id, project.id, "belongs to")
                for section in sections:
                    node(
                        section.id,
                        "draft_section",
                        section.title,
                        section.relative_path,
                    )
                    edge(section.id, paper.id, "section of")
                for link in self.paper.refresh_claim_links(project.id):
                    if link.section_id:
                        edge(link.claim_id, link.section_id, "appears in")
                for citation in self.paper.refresh_citations(project.id):
                    citation_id = f"citation:{citation.key}"
                    node(citation_id, "citation", citation.key)
                    edge(citation.source_id, citation_id, "registered as")
                    for occurrence in citation.occurrences:
                        if occurrence.section_id:
                            edge(citation_id, occurrence.section_id, "cited in")
                for kind, records in (
                    ("table", summary["tables"]),
                    ("figure", summary["figures"]),
                ):
                    for record in records:
                        for occurrence in record.get("draft_occurrences", []):
                            matching_section = next(
                                (
                                    item
                                    for item in section_index.values()
                                    if item.relative_path == occurrence.get("relative_path")
                                    and item.start_char
                                    <= int(occurrence.get("offset", -1))
                                    < item.end_char
                                ),
                                None,
                            )
                            if matching_section:
                                edge(record["id"], matching_section.id, "appears in")
                for review in self.paper.list_reviews(project.id):
                    node(review.id, "review", review.reviewer_label)
                    edge(review.id, paper.id, "reviews")
                    for concern in review.concerns:
                        node(concern.id, "review_concern", concern.text[:90])
                        edge(concern.id, review.id, "raised in")
                        if concern.section_id:
                            edge(concern.id, concern.section_id, "affects")
                        for claim_id in concern.claim_ids:
                            edge(concern.id, claim_id, "challenges")
                        for experiment_id in concern.experiment_ids:
                            edge(concern.id, experiment_id, "motivates")
                        for evidence_id in concern.evidence_ids:
                            edge(evidence_id, concern.id, "addresses")
                for snapshot in self.paper.list_snapshots(project.id):
                    node(snapshot.id, "submission_snapshot", snapshot.phase)
                    edge(snapshot.id, paper.id, "captures")
            except PaperWorkspaceError:
                pass
            for task in self.agents.list_tasks(project.id):
                node(task.id, "agent_task", task.title)
                edge(project.id, task.id, "has agent task")
                for dependency_id in task.dependency_ids:
                    edge(dependency_id, task.id, "unblocks")
                if task.remote_experiment_scope and task.remote_experiment_scope.experiment_id:
                    edge(
                        task.id,
                        task.remote_experiment_scope.experiment_id,
                        "proposes or analyzes",
                    )
                for attempt in self.agents.list_attempts(project.id, task.id):
                    node(attempt.id, "agent_attempt", f"Attempt {attempt.number}: {attempt.status}")
                    edge(task.id, attempt.id, "has attempt")
                    if attempt.verification_report_id:
                        verification = self.agents.get_verification(
                            project.id, attempt.verification_report_id
                        )
                        node(
                            verification.id,
                            "agent_verification",
                            "Verification passed" if verification.passed else "Verification failed",
                        )
                        edge(attempt.id, verification.id, "verified by")
                        edge(task.id, verification.id, "has verification")
                for patch in self.agents.list_patches(project.id, task.id):
                    node(patch.id, "agent_patch", f"{len(patch.files)} changed files")
                    edge(task.id, patch.id, "proposes patch")
                draft_patch_id = task.outputs.get("draft_patch_id")
                if isinstance(draft_patch_id, str):
                    try:
                        draft_patch = self.paper.get_patch(project.id, draft_patch_id)
                    except PaperWorkspaceError:
                        edge(task.id, draft_patch_id, "proposes writing")
                    else:
                        node(
                            draft_patch.id,
                            "draft_patch",
                            f"Writing patch: {draft_patch.status}",
                            draft_patch.target_file,
                        )
                        edge(task.id, draft_patch.id, "proposes writing")
                experiment_proposal = task.outputs.get("experiment_proposal")
                if isinstance(experiment_proposal, dict) and isinstance(
                    experiment_proposal.get("experiment_id"), str
                ):
                    edge(task.id, str(experiment_proposal["experiment_id"]), "proposes experiment")
                run_id = task.outputs.get("run_id")
                if isinstance(run_id, str):
                    edge(task.id, run_id, "produced run")
                claim_candidate = task.outputs.get("claim_candidate")
                if isinstance(claim_candidate, dict):
                    candidate_id = f"{task.id}:claim-candidate"
                    node(
                        candidate_id,
                        "claim_candidate",
                        str(claim_candidate.get("text") or "Claim candidate")[:90],
                    )
                    edge(task.id, candidate_id, "proposes claim")
                for approval in self.agents.list_approvals(project.id):
                    if approval.task_id == task.id:
                        node(
                            approval.id,
                            "agent_approval",
                            f"{approval.kind}: {approval.status}",
                        )
                        edge(task.id, approval.id, "gated by")
                for handoff in self.agents.list_handoffs(project.id, task.id):
                    node(handoff.id, "agent_handoff", handoff.summary[:90])
                    edge(handoff.source_task_id, handoff.id, "hands off")
                    edge(handoff.id, handoff.target_task_id, "to")
        if project_id:
            connected = {project_id}
            changed = True
            while changed:
                changed = False
                for item in edges:
                    if item["source"] in connected or item["target"] in connected:
                        before = len(connected)
                        connected.update((item["source"], item["target"]))
                        changed = changed or len(connected) != before
            nodes = {key: value for key, value in nodes.items() if key in connected}
            edges = [
                item
                for item in edges
                if item["source"] in connected and item["target"] in connected
            ]
        all_nodes = sorted(nodes.values(), key=lambda item: str(item["id"]))
        total_nodes = len(all_nodes)
        selected_nodes = all_nodes[:limit]
        selected_ids = {str(item["id"]) for item in selected_nodes}
        selected_edges = [
            item
            for item in edges
            if item["source"] in selected_ids and item["target"] in selected_ids
        ][: limit * 4]
        return {
            "nodes": selected_nodes,
            "edges": selected_edges,
            "total_nodes": total_nodes,
            "total_edges": len(edges),
            "truncated": total_nodes > len(selected_nodes) or len(edges) > len(selected_edges),
            "limit": limit,
        }

    def _validated_files(self, directory: Path, model: type[Any]) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for path in sorted(directory.glob("*.yaml")):
            record = validate_yaml_model(model, read_yaml_mapping(path), path=path)
            records.append(record.model_dump(mode="json"))
        return records

    def _draft_occurrences(self, project_id: str, text: str) -> list[dict[str, Any]]:
        occurrences: list[dict[str, Any]] = []
        for draft in self.list_drafts(project_id):
            path = self.paths.resolve(draft["relative_path"], must_exist=True)
            content = path.read_text(encoding="utf-8")
            offset = content.find(text)
            if offset >= 0:
                occurrences.append({"relative_path": draft["relative_path"], "offset": offset})
        return occurrences

    def _require_evidence_reference(self, kind: str, reference: str) -> None:
        if kind == "evidence_span":
            self.evidence.get(reference)
        elif kind == "source":
            self.sources.get(reference)
        elif kind == "document":
            self.documents.get(reference)
        elif kind == "project":
            self.projects.get(reference)
        elif kind == "claim":
            self.claims.get(reference)
        elif kind == "paper":
            if not (self.workspace / "memory" / "papers" / f"{reference}.yaml").exists():
                raise EvidenceStoreError(f"Paper Card not found: {reference}")
        elif kind == "reading":
            if not (self.workspace / "memory" / "readings" / reference / "metadata.yaml").exists():
                raise EvidenceStoreError(f"Reading not found: {reference}")
        elif kind in {
            "run",
            "experiment",
            "metric",
            "analysis",
            "artifact",
            "table",
            "figure",
            "agent_task",
        }:
            graph = self.evidence_graph()
            if reference not in {str(item["id"]) for item in graph["nodes"]}:
                raise EvidenceStoreError(f"Evidence reference not found: {kind}:{reference}")
        elif kind == "draft":
            self.paths.resolve(reference, must_exist=True)
        else:
            raise EvidenceStoreError(f"Unsupported evidence kind: {kind}")


def _slug(value: str) -> str:
    cleaned = "-".join(part for part in value.lower().replace("_", " ").split() if part)
    return "".join(char for char in cleaned if char.isalnum() or char == "-") or "untitled"


def _experiment_status(experiment_id: str, runs: list[Run]) -> str:
    matching = [run for run in runs if run.experiment_id == experiment_id]
    if any(run.status == "running" for run in matching):
        return "running"
    if any(run.status == "failed" for run in matching):
        return "blocked"
    if matching and all(run.status in {"completed", "imported"} for run in matching):
        return "completed"
    return "planned"
