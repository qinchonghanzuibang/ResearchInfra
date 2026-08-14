"""Evidence-constrained paper, review, and submission lifecycle services."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import uuid
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Protocol

from researchinfra.application.evidence import ClaimStore, EvidenceStore
from researchinfra.application.storage import AuditLog, EditableFileService, SafeWorkspacePaths
from researchinfra.experiment_tracking import ExperimentTracker
from researchinfra.models.base import ModelProviderResult
from researchinfra.models.dispatcher import ModelDispatcher
from researchinfra.retrieval import check_numeric_consistency
from researchinfra.schemas import (
    CitationOccurrence,
    CitationRecord,
    ClaimDraftLink,
    DraftPatch,
    FigureRecord,
    Paper,
    PaperBuildRecord,
    PaperCheckFinding,
    PaperCheckReport,
    PaperPhase,
    PaperReview,
    PaperSection,
    ReviewConcern,
    RevisionRecord,
    SubmissionFileFingerprint,
    SubmissionSnapshot,
    TableRecord,
    VenueProfile,
    utc_now,
)
from researchinfra.sources import SourceRegistry
from researchinfra.workflows import ProjectService, WorkflowError
from researchinfra.workspace import require_workspace
from researchinfra.workspace_files import (
    atomic_write_text,
    content_hash,
    read_yaml_mapping,
    validate_yaml_model,
    write_yaml,
)


class PaperWorkspaceError(WorkflowError):
    """Raised when a paper lifecycle operation cannot be completed safely."""


class WritingProvider(Protocol):
    """Small provider contract needed for optional patch proposals."""

    provider_id: str

    def complete(self, prompt: str, **kwargs: Any) -> ModelProviderResult:
        """Return one structured completion."""


PAPER_PHASES: tuple[PaperPhase, ...] = (
    "drafting",
    "internal_review",
    "anonymous_submission",
    "rebuttal",
    "revision",
    "camera_ready",
    "arxiv",
    "archived",
)

_PHASE_TRANSITIONS: dict[PaperPhase, set[PaperPhase]] = {
    "drafting": {"internal_review", "anonymous_submission", "archived"},
    "internal_review": {"drafting", "anonymous_submission", "archived"},
    "anonymous_submission": {"rebuttal", "revision", "camera_ready", "archived"},
    "rebuttal": {"revision", "camera_ready", "archived"},
    "revision": {"internal_review", "anonymous_submission", "rebuttal", "camera_ready"},
    "camera_ready": {"arxiv", "archived"},
    "arxiv": {"archived"},
    "archived": set(),
}

_PATCH_ACTIONS_REQUIRING_EVIDENCE = {
    "expand_from_evidence",
    "related_work",
    "experiment_description",
    "result_paragraph",
    "rebuttal",
}

_PATCH_ACTIONS = {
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
}

_EVIDENCE_STATUSES = {
    "supported",
    "partial",
    "missing",
    "contradicted",
    "needs_human_verification",
}

_SAFE_PACKAGE_SUFFIXES = {
    ".md",
    ".markdown",
    ".tex",
    ".bib",
    ".bst",
    ".cls",
    ".sty",
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".svg",
    ".eps",
    ".csv",
    ".tsv",
    ".yaml",
    ".yml",
    ".txt",
}

_BLOCKED_PACKAGE_NAMES = {
    ".env",
    ".git",
    ".gitignore",
    "credentials",
    "credentials.json",
    "secrets.yaml",
    "secrets.yml",
    "id_rsa",
    "id_ed25519",
}


def built_in_venue_profiles() -> dict[str, VenueProfile]:
    """Return conservative generic profiles without fabricated live venue rules."""

    profiles: dict[str, VenueProfile] = {}
    for identifier, display in (
        ("arxiv", "arXiv source package"),
        ("acl", "ACL-compatible workspace"),
        ("neurips", "NeurIPS-compatible workspace"),
        ("iclr", "ICLR-compatible workspace"),
        ("icml", "ICML-compatible workspace"),
    ):
        profiles[identifier] = VenueProfile(
            id=identifier,
            display_name=display,
            source="ResearchInfra generic profile v1; verify against an official template.",
            anonymous_required=None if identifier == "arxiv" else True,
            submission_phases=[
                "anonymous_submission",
                "rebuttal",
                "revision",
                "camera_ready",
                "arxiv",
            ],
            formatting_hints=[
                "Register the versioned official template before relying on formatting checks."
            ],
            requirements_verified=False,
        )
    return profiles


class PaperWorkspaceService:
    """File-first paper lifecycle shared by CLI and GUI routes."""

    def __init__(
        self,
        workspace: str | Path,
        *,
        writing_provider: WritingProvider | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        self.workspace = require_workspace(workspace)
        self.projects = ProjectService(self.workspace)
        self.paths = SafeWorkspacePaths(self.workspace)
        self.audit = audit or AuditLog(self.workspace)
        self.files = EditableFileService(self.workspace, self.audit)
        self.claims = ClaimStore(self.workspace, self.audit)
        self.evidence = EvidenceStore(self.workspace, self.audit)
        self.sources = SourceRegistry(self.workspace)
        self.experiments = ExperimentTracker(self.workspace)
        if writing_provider is not None:
            self.writing_provider = writing_provider
        else:
            try:
                self.writing_provider = ModelDispatcher(self.workspace).provider_for_task("writing")
            except Exception:  # a capability state, not a reason to break ordinary paper use
                self.writing_provider = None

    def initialize(
        self,
        project_id: str,
        *,
        venue_profile_id: str = "arxiv",
        title: str | None = None,
    ) -> Paper:
        """Initialize Markdown, LaTeX, BibTeX, and additive paper metadata."""

        project = self.projects.get(project_id)
        profile = self.get_venue_profile(project_id, venue_profile_id)
        base = self._paper_dir(project_id)
        venue_dir = base / profile.id
        venue_dir.mkdir(parents=True, exist_ok=True)
        markdown_path = venue_dir / "main.md"
        tex_path = venue_dir / "main.tex"
        bib_path = venue_dir / "references.bib"
        paper_title = (title or project.title).strip()
        if not markdown_path.exists():
            atomic_write_text(markdown_path, _markdown_template(paper_title) + "\n")
        if not tex_path.exists():
            atomic_write_text(tex_path, _latex_template(paper_title, profile.display_name) + "\n")
        if not bib_path.exists():
            atomic_write_text(bib_path, "% Managed from workspace sources; review every entry.\n")
        existing = self._paper_record_path(project_id)
        if existing.exists():
            paper = self.get_paper(project_id)
            paper = paper.model_copy(
                update={
                    "title": paper_title,
                    "venue_profile_id": profile.id,
                    "source_files": sorted(
                        set(
                            [
                                *paper.source_files,
                                self.paths.relative(markdown_path),
                                self.paths.relative(tex_path),
                                self.paths.relative(bib_path),
                            ]
                        )
                    ),
                }
            )
        else:
            paper = Paper(
                id=f"paper-{project.id.removeprefix('project-')}",
                project_id=project.id,
                title=paper_title,
                short_title=paper_title[:80],
                venue_profile_id=profile.id,
                phase="drafting",
                anonymous=True,
                claims=list(project.claims),
                figures=[],
                tables=[],
                source_files=[
                    self.paths.relative(markdown_path),
                    self.paths.relative(tex_path),
                    self.paths.relative(bib_path),
                ],
            )
        paper = paper.model_copy(update={"sections": self.sections(project_id)})
        self._write_paper(paper)
        return paper

    def get_paper(self, project_id: str) -> Paper:
        """Load canonical paper metadata or infer a compatible legacy view."""

        project = self.projects.get(project_id)
        path = self._paper_record_path(project_id)
        if path.exists():
            return validate_yaml_model(Paper, read_yaml_mapping(path), path=path)
        source_files = [self.paths.relative(item) for item in self._source_files(project_id)]
        return Paper(
            id=f"paper-{project.id.removeprefix('project-')}",
            project_id=project.id,
            title=project.title,
            venue_profile_id=project.target_venue or "arxiv",
            phase="drafting",
            anonymous=True,
            claims=list(project.claims),
            source_files=source_files,
            sections=self.sections(project_id),
        )

    def update_paper(self, project_id: str, changes: dict[str, Any]) -> Paper:
        """Update normal metadata fields without moving prose out of source files."""

        editable = {
            "title",
            "short_title",
            "abstract",
            "venue_profile_id",
            "paper_authors",
            "affiliations",
            "anonymous",
            "bibliography",
            "figures",
            "tables",
            "claims",
            "supplementary_material",
        }
        unknown = sorted(set(changes) - editable)
        if unknown:
            raise PaperWorkspaceError(f"Paper fields are not editable: {', '.join(unknown)}")
        paper = self.get_paper(project_id)
        payload = paper.model_dump(mode="json")
        payload.update(changes)
        updated = Paper.model_validate(payload)
        if updated.venue_profile_id:
            self.get_venue_profile(project_id, updated.venue_profile_id)
        self._write_paper(updated)
        return updated

    def workspace_state(self, project_id: str) -> dict[str, Any]:
        """Return the complete inspectable paper workspace state."""

        paper = self.get_paper(project_id)
        sections = self.sections(project_id)
        if self._paper_record_path(project_id).exists() and sections != paper.sections:
            paper = paper.model_copy(update={"sections": sections})
            self._write_paper(paper)
        checks = self.latest_check(project_id)
        stale = self.experiments.inspect_stale(project_id)
        return {
            "paper": paper.model_dump(mode="json"),
            "sections": [item.model_dump(mode="json") for item in sections],
            "source_files": self._file_summaries(project_id),
            "patches": [item.model_dump(mode="json") for item in self.list_patches(project_id)],
            "claim_links": [
                item.model_dump(mode="json") for item in self.refresh_claim_links(project_id)
            ],
            "citations": [
                item.model_dump(mode="json") for item in self.refresh_citations(project_id)
            ],
            "related_work": self.related_work(project_id),
            "checks": checks.model_dump(mode="json") if checks else None,
            "reviews": [item.model_dump(mode="json") for item in self.list_reviews(project_id)],
            "snapshots": [item.model_dump(mode="json") for item in self.list_snapshots(project_id)],
            "revisions": [item.model_dump(mode="json") for item in self.list_revisions(project_id)],
            "stale_state": stale,
            "capabilities": self.capabilities(),
        }

    def capabilities(self) -> dict[str, Any]:
        """Expose honest optional-provider and LaTeX tool state."""

        return {
            "writing_provider": getattr(self.writing_provider, "provider_id", None),
            "assisted_drafting": self.writing_provider is not None,
            "latexmk": shutil.which("latexmk") is not None,
            "pdflatex": shutil.which("pdflatex") is not None,
        }

    def sections(self, project_id: str) -> list[PaperSection]:
        """Parse stable section identities from all canonical Markdown/LaTeX sources."""

        sections: list[PaperSection] = []
        for path in self._source_files(project_id):
            if path.suffix.lower() not in {".md", ".markdown", ".tex"}:
                continue
            text = path.read_text(encoding="utf-8")
            matches: list[tuple[int, int, str, int]] = []
            if path.suffix.lower() in {".md", ".markdown"}:
                for match in re.finditer(r"(?m)^(#{1,6})\s+(.+?)\s*$", text):
                    matches.append(
                        (match.start(), match.end(), match.group(2).strip(), len(match.group(1)))
                    )
            else:
                pattern = re.compile(
                    r"\\(section|subsection|subsubsection|paragraph)\*?\{([^{}]+)\}"
                )
                levels = {"section": 1, "subsection": 2, "subsubsection": 3, "paragraph": 4}
                for match in pattern.finditer(text):
                    matches.append(
                        (match.start(), match.end(), match.group(2).strip(), levels[match.group(1)])
                    )
                abstract = re.search(r"\\begin\{abstract\}", text)
                if abstract:
                    matches.append((abstract.start(), abstract.end(), "Abstract", 1))
                    matches.sort(key=lambda item: item[0])
            relative = self.paths.relative(path)
            counts: defaultdict[str, int] = defaultdict(int)
            for index, (start, _header_end, title, level) in enumerate(matches):
                end = matches[index + 1][0] if index + 1 < len(matches) else len(text)
                slug = _slug(title)
                counts[slug] += 1
                identifier = f"section-{_slug(relative)}-{slug}-{counts[slug]}"
                sections.append(
                    PaperSection(
                        id=identifier,
                        title=title,
                        level=level,
                        relative_path=relative,
                        start_char=start,
                        end_char=end,
                        content_hash=content_hash(text[start:end]),
                    )
                )
        return sections

    def propose_patch(
        self,
        project_id: str,
        *,
        target_file: str,
        action: str,
        instruction: str | None = None,
        target_section_id: str | None = None,
        start_char: int | None = None,
        end_char: int | None = None,
        grounding_evidence_ids: list[str] | None = None,
        grounding_claim_ids: list[str] | None = None,
        grounding_experiment_ids: list[str] | None = None,
        grounding_citation_keys: list[str] | None = None,
        concern_ids: list[str] | None = None,
        proposed_text: str | None = None,
    ) -> DraftPatch:
        """Create a bounded, grounded proposal without mutating canonical prose."""

        if action not in _PATCH_ACTIONS:
            raise PaperWorkspaceError(f"Unsupported draft action: {action}")
        path = self._safe_project_file(project_id, target_file, must_exist=True)
        if path.suffix.lower() not in {".md", ".markdown", ".tex"}:
            raise PaperWorkspaceError("Draft patches target Markdown or LaTeX source files.")
        text = path.read_text(encoding="utf-8")
        selection_start, selection_end = self._target_range(
            project_id,
            target_file,
            text,
            target_section_id=target_section_id,
            start_char=start_char,
            end_char=end_char,
        )
        original = text[selection_start:selection_end]
        evidence_ids = list(dict.fromkeys(grounding_evidence_ids or []))
        claim_ids = list(dict.fromkeys(grounding_claim_ids or []))
        experiment_ids = list(dict.fromkeys(grounding_experiment_ids or []))
        citation_keys = list(dict.fromkeys(grounding_citation_keys or []))
        linked_concerns = list(dict.fromkeys(concern_ids or []))
        context = self._grounding_context(
            project_id,
            evidence_ids=evidence_ids,
            claim_ids=claim_ids,
            experiment_ids=experiment_ids,
            citation_keys=citation_keys,
            concern_ids=linked_concerns,
        )
        provider_name = "manual"
        uncertainty: str | None = None
        status: Literal["proposed", "insufficient_evidence"] = "proposed"
        replacement = proposed_text
        if replacement is None:
            if action in _PATCH_ACTIONS_REQUIRING_EVIDENCE and not any(
                (evidence_ids, claim_ids, experiment_ids, citation_keys)
            ):
                status = "insufficient_evidence"
                replacement = original
                uncertainty = (
                    "Insufficient canonical evidence was supplied for this factual drafting action."
                )
                provider_name = "unavailable"
            elif self.writing_provider is None:
                raise PaperWorkspaceError(
                    "No writing model is configured. No AI patch was created; "
                    "canonical text is unchanged."
                )
            else:
                provider_name = self.writing_provider.provider_id
                prompt = _patch_prompt(
                    action=action,
                    instruction=instruction,
                    original=original,
                    context=context,
                )
                if len(prompt) > 60_000:
                    raise PaperWorkspaceError("Bounded drafting context exceeds 60,000 characters.")
                result = self.writing_provider.complete(prompt, temperature=0)
                payload = _json_payload(result.text)
                cited_evidence = payload.get("cited_evidence_ids", [])
                cited_claims = payload.get("cited_claim_ids", [])
                if not isinstance(cited_evidence, list) or not isinstance(cited_claims, list):
                    raise PaperWorkspaceError(
                        "Writing model returned malformed grounding identifiers."
                    )
                unknown_evidence = sorted(set(map(str, cited_evidence)) - set(evidence_ids))
                unknown_claims = sorted(set(map(str, cited_claims)) - set(claim_ids))
                if unknown_evidence or unknown_claims:
                    raise PaperWorkspaceError(
                        "Writing model cited identifiers outside the bounded context: "
                        + ", ".join([*unknown_evidence, *unknown_claims])
                    )
                replacement = str(payload.get("proposed_text") or "")
                uncertainty = str(payload.get("uncertainty") or "").strip() or None
                if bool(payload.get("insufficient_evidence")):
                    status = "insufficient_evidence"
                    if not replacement:
                        replacement = original
                if not replacement and status == "proposed":
                    raise PaperWorkspaceError("Writing model returned an empty proposed patch.")
        assert replacement is not None
        patch_id = "patch-" + uuid.uuid4().hex[:12]
        patch = DraftPatch(
            id=patch_id,
            project_id=project_id,
            target_file=target_file,
            target_section_id=target_section_id,
            start_char=selection_start,
            end_char=selection_end,
            original_hash=content_hash(text),
            original_text=original,
            proposed_text=replacement,
            action=action,  # type: ignore[arg-type]
            instruction=instruction,
            model_provider=provider_name,
            grounding_evidence_ids=evidence_ids,
            grounding_claim_ids=claim_ids,
            grounding_experiment_ids=experiment_ids,
            grounding_citation_keys=citation_keys,
            concern_ids=linked_concerns,
            status=status,
            uncertainty=uncertainty,
        )
        self._write_patch(project_id, patch)
        return patch

    def patch_diff(self, patch: DraftPatch) -> str:
        """Render a reviewable unified diff for one proposal."""

        return "".join(
            difflib.unified_diff(
                patch.original_text.splitlines(keepends=True),
                patch.proposed_text.splitlines(keepends=True),
                fromfile=f"{patch.target_file}:current",
                tofile=f"{patch.target_file}:proposed",
            )
        )

    def list_patches(self, project_id: str) -> list[DraftPatch]:
        """List durable patches in creation order."""

        base = self._paper_dir(project_id) / "patches"
        return [
            validate_yaml_model(DraftPatch, read_yaml_mapping(path), path=path)
            for path in sorted(base.glob("*.yaml"))
        ]

    def get_patch(self, project_id: str, patch_id: str) -> DraftPatch:
        path = self._paper_dir(project_id) / "patches" / f"{_identifier(patch_id)}.yaml"
        if not path.exists():
            raise PaperWorkspaceError(f"Draft patch not found: {patch_id}")
        return validate_yaml_model(DraftPatch, read_yaml_mapping(path), path=path)

    def accept_patch(self, project_id: str, patch_id: str) -> tuple[DraftPatch, RevisionRecord]:
        """Atomically apply an unchanged-base proposal and record its motivation."""

        patch = self.get_patch(project_id, patch_id)
        if patch.status != "proposed":
            raise PaperWorkspaceError(
                f"Only proposed patches can be accepted; status is {patch.status}."
            )
        path = self._safe_project_file(project_id, patch.target_file, must_exist=True)
        current = path.read_text(encoding="utf-8")
        if content_hash(current) != patch.original_hash:
            raise PaperWorkspaceError(
                "The paper changed after this patch was proposed. Regenerate the patch "
                "against the current file."
            )
        if current[patch.start_char : patch.end_char] != patch.original_text:
            raise PaperWorkspaceError("Patch range no longer matches its recorded original text.")
        replacement = current[: patch.start_char] + patch.proposed_text + current[patch.end_char :]
        written = self.files.write(
            patch.target_file,
            replacement,
            expected_hash=patch.original_hash,
            object_type="paper",
            object_id=self.get_paper(project_id).id,
        )
        accepted = patch.model_copy(update={"status": "accepted", "decided_at": utc_now()})
        self._write_patch(project_id, accepted)
        snapshots = self.list_snapshots(project_id)
        revision = RevisionRecord(
            id="revision-" + uuid.uuid4().hex[:12],
            project_id=project_id,
            patch_id=patch.id,
            relative_path=patch.target_file,
            old_hash=patch.original_hash,
            new_hash=written.content_hash,
            concern_ids=patch.concern_ids,
            snapshot_id=snapshots[-1].id if snapshots else None,
        )
        self._write_revision(project_id, revision)
        self.refresh_claim_links(project_id)
        self.refresh_citations(project_id)
        return accepted, revision

    def reject_patch(self, project_id: str, patch_id: str) -> DraftPatch:
        """Reject a patch without touching canonical prose."""

        patch = self.get_patch(project_id, patch_id)
        if patch.status != "proposed":
            raise PaperWorkspaceError(
                f"Only proposed patches can be rejected; status is {patch.status}."
            )
        rejected = patch.model_copy(update={"status": "rejected", "decided_at": utc_now()})
        self._write_patch(project_id, rejected)
        return rejected

    def refresh_claim_links(self, project_id: str) -> list[ClaimDraftLink]:
        """Map exact or conservative near occurrences and propagate stale result state."""

        project = self.projects.get(project_id)
        sources = {
            self.paths.relative(path): path.read_text(encoding="utf-8")
            for path in self._source_files(project_id)
            if path.suffix.lower() in {".md", ".markdown", ".tex"}
        }
        section_by_path: defaultdict[str, list[PaperSection]] = defaultdict(list)
        for section in self.sections(project_id):
            section_by_path[section.relative_path].append(section)
        checked = read_yaml_mapping(
            self.projects.path_for(project) / "claims" / "claim_evidence.yaml"
        )
        checked_by_text = {
            str(item.get("text")): str(item.get("status", "missing"))
            for item in checked.get("claims", [])
            if isinstance(item, dict) and item.get("text")
        }
        stale = self.experiments.inspect_stale(project_id)
        stale_ids = {
            str(item["id"])
            for category in ("analyses", "tables", "figures")
            for item in stale.get(category, [])
            if item.get("stale")
        }
        links: list[ClaimDraftLink] = []
        for claim_ref in project.claims:
            try:
                claim = self.claims.get(claim_ref)
            except Exception:
                continue
            found = False
            for relative, text in sources.items():
                start = text.find(claim.text)
                match_status: Literal["exact", "diverged", "missing"] = "exact"
                matched_text: str | None = claim.text
                if start < 0:
                    start, matched_text = _closest_sentence(text, claim.text)
                    match_status = "diverged" if start >= 0 else "missing"
                if start < 0:
                    continue
                found = True
                end = start + len(matched_text or "")
                section_id = next(
                    (
                        item.id
                        for item in section_by_path[relative]
                        if item.start_char <= start < item.end_char
                    ),
                    None,
                )
                stale_refs = sorted(item.ref for item in claim.evidence if item.ref in stale_ids)
                numeric = check_numeric_consistency(
                    claim.text, self._structured_evidence(project_id, claim.evidence)
                )
                evidence_status = checked_by_text.get(
                    claim.text, "partial" if claim.evidence else "missing"
                )
                links.append(
                    ClaimDraftLink(
                        claim_id=claim.id,
                        draft_file=relative,
                        section_id=section_id,
                        start_char=start,
                        end_char=end,
                        claim_wording=claim.text,
                        matched_text=matched_text,
                        match_status=match_status,
                        evidence_status=evidence_status
                        if evidence_status in _EVIDENCE_STATUSES
                        else "needs_human_verification",
                        numeric_status=numeric.status,
                        stale=bool(stale_refs),
                        stale_reasons=[
                            f"Linked experiment result changed: {identifier}"
                            for identifier in stale_refs
                        ],
                    )
                )
            if not found:
                links.append(
                    ClaimDraftLink(
                        claim_id=claim.id,
                        draft_file=next(iter(sources), "paper source unavailable"),
                        claim_wording=claim.text,
                        match_status="missing",
                        evidence_status=checked_by_text.get(claim.text, "missing"),  # type: ignore[arg-type]
                    )
                )
        path = self._paper_dir(project_id) / "claim_links.yaml"
        write_yaml(path, {"links": [item.model_dump(mode="json") for item in links]})
        return links

    def refresh_citations(self, project_id: str) -> list[CitationRecord]:
        """Parse citation occurrences and join them only to registered workspace sources."""

        registry = {item.key: item for item in self._citation_registry(project_id)}
        section_by_path: defaultdict[str, list[PaperSection]] = defaultdict(list)
        for section in self.sections(project_id):
            section_by_path[section.relative_path].append(section)
        occurrences: defaultdict[str, list[CitationOccurrence]] = defaultdict(list)
        for path in self._source_files(project_id):
            if path.suffix.lower() not in {".md", ".markdown", ".tex"}:
                continue
            text = path.read_text(encoding="utf-8")
            relative = self.paths.relative(path)
            for key, start, end in _citation_tokens(text):
                section_id = next(
                    (
                        item.id
                        for item in section_by_path[relative]
                        if item.start_char <= start < item.end_char
                    ),
                    None,
                )
                occurrences[key].append(
                    CitationOccurrence(
                        relative_path=relative,
                        section_id=section_id,
                        start_char=start,
                        end_char=end,
                        context=text[max(0, start - 180) : min(len(text), end + 180)],
                    )
                )
        records = [
            item.model_copy(update={"occurrences": occurrences.get(item.key, [])})
            for item in registry.values()
        ]
        self._write_citations(project_id, records)
        return records

    def create_citation_from_source(
        self, project_id: str, source_id: str, *, key: str | None = None
    ) -> CitationRecord:
        """Create a BibTeX registry entry from canonical source metadata only."""

        self.projects.get(project_id)
        source = self.sources.get(source_id)
        citation_key = (
            key or source.citation_key or _citation_key(source.authors, source.year, source.title)
        )
        citation_key = _citation_identifier(citation_key)
        records = self._citation_registry(project_id)
        if any(item.key == citation_key and item.source_id != source.id for item in records):
            raise PaperWorkspaceError(f"Duplicate citation key: {citation_key}")
        duplicate = next(
            (
                item
                for item in records
                if item.source_id == source.id
                or (source.doi and item.doi and source.doi.lower() == item.doi.lower())
                or (
                    item.title
                    and source.title
                    and item.title.casefold() == source.title.casefold()
                    and item.year == source.year
                )
            ),
            None,
        )
        if duplicate:
            return duplicate
        bibtex = source.bibtex or _bibtex_from_source(source, citation_key)
        bibtex = _replace_bibtex_key(bibtex, citation_key)
        record = CitationRecord(
            key=citation_key,
            source_id=source.id,
            bibtex=bibtex,
            doi=source.doi,
            arxiv_id=source.arxiv_id,
            title=source.title,
            authors=source.authors,
            year=source.year,
        )
        records.append(record)
        self._write_citations(project_id, records)
        self._sync_bibliography_file(project_id, records)
        paper = self.get_paper(project_id)
        if citation_key not in paper.bibliography:
            self._write_paper(
                paper.model_copy(update={"bibliography": [*paper.bibliography, citation_key]})
            )
        return record

    def insert_citation(
        self,
        project_id: str,
        *,
        target_file: str,
        key: str,
        offset: int,
        expected_hash: str,
        evidence_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Insert a known citation through the existing optimistic file service."""

        records = {item.key: item for item in self._citation_registry(project_id)}
        if key not in records:
            raise PaperWorkspaceError(f"Citation key is not registered: {key}")
        for identifier in evidence_ids or []:
            self.evidence.get(identifier)
        path = self._safe_project_file(project_id, target_file, must_exist=True)
        text = path.read_text(encoding="utf-8")
        if offset < 0 or offset > len(text):
            raise PaperWorkspaceError("Citation insertion offset is outside the source file.")
        token = f"\\cite{{{key}}}" if path.suffix.lower() == ".tex" else f"[@{key}]"
        updated = text[:offset] + token + text[offset:]
        result = self.files.write(
            target_file,
            updated,
            expected_hash=expected_hash,
            object_type="citation",
            object_id=key,
        )
        self.refresh_citations(project_id)
        return {"content_hash": result.content_hash, "inserted": token}

    def related_work(self, project_id: str) -> dict[str, Any]:
        """Summarize cited and uncited workspace papers without inventing suggestions."""

        project = self.projects.get(project_id)
        citations = self._citation_registry(project_id)
        cited_source_ids = {item.source_id for item in citations if item.occurrences}
        linked_sources = set(project.sources)
        for paper_id in project.papers:
            card = read_yaml_mapping(self.workspace / "memory" / "papers" / f"{paper_id}.yaml")
            if card.get("source_id"):
                linked_sources.add(str(card["source_id"]))
        available = []
        for source_id in sorted(linked_sources):
            try:
                source = self.sources.get(source_id)
            except Exception:
                continue
            available.append(
                {
                    "source_id": source.id,
                    "title": source.title or source.id,
                    "cited": source.id in cited_source_ids,
                    "citation_key": next(
                        (item.key for item in citations if item.source_id == source.id), None
                    ),
                    "evidence_count": len(
                        self.evidence.list(source_id=source.id, project_id=project.id)
                    ),
                }
            )
        return {
            "cited": [item for item in available if item["cited"]],
            "relevant_not_cited": [item for item in available if not item["cited"]],
            "candidate_notice": "Candidates are workspace sources only and require human review.",
        }

    def insert_artifact(
        self,
        project_id: str,
        *,
        kind: Literal["table", "figure"],
        object_id: str,
        target_file: str,
        offset: int,
        expected_hash: str,
        caption: str | None = None,
    ) -> dict[str, Any]:
        """Insert a current provenance-rich table or figure after explicit review."""

        project_base = self.projects.path_for(project_id)
        record_path = (
            project_base
            / ("tables" if kind == "table" else "figures")
            / f"{_identifier(object_id)}.yaml"
        )
        if not record_path.exists():
            raise PaperWorkspaceError(f"{kind.title()} record not found: {object_id}")
        model = TableRecord if kind == "table" else FigureRecord
        record = validate_yaml_model(model, read_yaml_mapping(record_path), path=record_path)
        if record.stale:
            raise PaperWorkspaceError(
                f"{kind.title()} is stale. Regenerate and review it before insertion."
            )
        target = self._safe_project_file(project_id, target_file, must_exist=True)
        text = target.read_text(encoding="utf-8")
        if offset < 0 or offset > len(text):
            raise PaperWorkspaceError("Artifact insertion offset is outside the source file.")
        if kind == "table":
            fingerprint = record.source_fingerprint or "legacy"
            export = record.export_paths.get(
                "markdown" if target.suffix.lower() != ".tex" else "latex"
            )
            if not export:
                raise PaperWorkspaceError("The selected table has no compatible export.")
            export_path = self.paths.resolve(export, must_exist=True)
            rendered = export_path.read_text(encoding="utf-8")
            token = f"<!-- researchinfra-table:{record.id}:{fingerprint} -->\n{rendered}\n"
            updated_record = record.model_copy(update={"accepted_fingerprint": fingerprint})
        else:
            fingerprint = record.data_fingerprint or (
                record.output_artifact.sha256 if record.output_artifact else "legacy"
            )
            asset_path = self.paths.resolve(record.path, must_exist=True)
            relative_asset = os.path.relpath(asset_path, target.parent).replace(os.sep, "/")
            clean_caption = caption or record.caption or record.title
            token = (
                f"\\begin{{figure}}\n\\includegraphics{{{relative_asset}}}\n"
                f"\\caption{{{_tex_escape(clean_caption)}}}\n\\end{{figure}}\n"
                if target.suffix.lower() == ".tex"
                else (
                    f"![{clean_caption}]({relative_asset})\n"
                    f"<!-- researchinfra-figure:{record.id}:{fingerprint} -->\n"
                )
            )
            updated_record = record.model_copy(
                update={
                    "caption": clean_caption,
                    "accepted_artifact_hash": record.output_artifact.sha256
                    if record.output_artifact
                    else None,
                }
            )
        result = self.files.write(
            target_file,
            text[:offset] + token + text[offset:],
            expected_hash=expected_hash,
            object_type=kind,
            object_id=object_id,
        )
        occurrence = {
            "relative_path": target_file,
            "offset": offset,
            "fingerprint": fingerprint,
            "inserted_at": utc_now().isoformat(),
        }
        updated_record = updated_record.model_copy(
            update={"draft_occurrences": [*record.draft_occurrences, occurrence]}
        )
        write_yaml(record_path, updated_record.model_dump(mode="json"))
        paper = self.get_paper(project_id)
        field = "tables" if kind == "table" else "figures"
        values = list(getattr(paper, field))
        if object_id not in values:
            values.append(object_id)
            self._write_paper(paper.model_copy(update={field: values}))
        return {"content_hash": result.content_hash, "inserted": token, "occurrence": occurrence}

    def run_checks(self, project_id: str) -> PaperCheckReport:
        """Run consolidated evidence, citation, structural, anonymity, and venue checks."""

        paper = self.get_paper(project_id)
        sections = self.sections(project_id)
        files = self._source_files(project_id)
        source_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in files
            if path.suffix.lower() in {".md", ".markdown", ".tex", ".bib"}
        )
        findings: list[PaperCheckFinding] = []

        def add(
            category: str,
            status: str,
            message: str,
            *,
            path: str | None = None,
            section_id: str | None = None,
            object_id: str | None = None,
            start: int | None = None,
        ) -> None:
            findings.append(
                PaperCheckFinding(
                    id=f"check-{len(findings) + 1:04d}",
                    category=category,  # type: ignore[arg-type]
                    status=status,  # type: ignore[arg-type]
                    message=message,
                    relative_path=path,
                    section_id=section_id,
                    object_id=object_id,
                    start_char=start,
                )
            )

        claim_links = self.refresh_claim_links(project_id)
        for link in claim_links:
            if link.match_status != "exact":
                add(
                    "Claims",
                    "needs_human_verification",
                    f"Claim wording is {link.match_status}; verification required.",
                    path=link.draft_file,
                    section_id=link.section_id,
                    object_id=link.claim_id,
                    start=link.start_char,
                )
            if link.evidence_status in {"missing", "partial", "contradicted"}:
                add(
                    "Evidence",
                    "error" if link.evidence_status in {"missing", "contradicted"} else "warning",
                    f"Claim evidence status is {link.evidence_status}: {link.claim_wording}",
                    path=link.draft_file,
                    object_id=link.claim_id,
                )
            if link.numeric_status == "mismatch":
                add(
                    "Numbers",
                    "error",
                    f"Draft number does not match structured evidence for {link.claim_id}.",
                    path=link.draft_file,
                    object_id=link.claim_id,
                )
            elif link.numeric_status == "ambiguous":
                add(
                    "Numbers",
                    "needs_human_verification",
                    f"Numeric comparison is ambiguous for {link.claim_id}.",
                    path=link.draft_file,
                    object_id=link.claim_id,
                )
            if link.stale:
                add(
                    "Experiments",
                    "error",
                    f"Experiment-backed claim is stale: {link.claim_id}.",
                    path=link.draft_file,
                    object_id=link.claim_id,
                )

        citations = self.refresh_citations(project_id)
        registry_keys = {item.key for item in citations}
        cited_keys = {key for text in [source_text] for key, _start, _end in _citation_tokens(text)}
        for key in sorted(cited_keys - registry_keys):
            add("Citations", "error", f"Unresolved citation key: {key}.", object_id=key)
        for key in sorted(registry_keys - cited_keys):
            add("Citations", "warning", f"Unused bibliography entry: {key}.", object_id=key)
        duplicates = _duplicate_citations(citations)
        for message in duplicates:
            add("Citations", "error", message)

        labels = re.findall(r"\\label\{([^}]+)\}", source_text)
        for label in sorted({item for item in labels if labels.count(item) > 1}):
            add("Structure", "error", f"Duplicate LaTeX label: {label}.")
        for reference in re.findall(r"\\(?:ref|autoref|eqref)\{([^}]+)\}", source_text):
            if reference not in labels:
                add("Structure", "error", f"Undefined LaTeX reference: {reference}.")
        for include in _included_paths(source_text):
            try:
                self._resolve_include(project_id, include)
            except PaperWorkspaceError as exc:
                add("Structure", "error", str(exc))
        if not sections:
            add("Structure", "warning", "No parseable paper sections were found.")
        for path in files:
            if path.suffix.lower() in {".md", ".markdown"}:
                for image in re.findall(r"!\[[^]]*\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
                    try:
                        self._resolve_asset_reference(project_id, path, image)
                    except PaperWorkspaceError as exc:
                        add("Structure", "error", str(exc), path=self.paths.relative(path))

        terminology = read_yaml_mapping(self._paper_dir(project_id) / "terminology.yaml")
        for canonical, variants in terminology.get("terms", {}).items():
            if not isinstance(variants, list):
                continue
            used = [variant for variant in [canonical, *variants] if str(variant) in source_text]
            if len(used) > 1:
                add(
                    "Terminology",
                    "warning",
                    f"Multiple variants used for {canonical}: {', '.join(map(str, used))}.",
                )
        for acronym in sorted(set(re.findall(r"\b[A-Z][A-Z0-9]{1,8}\b", source_text))):
            if not re.search(rf"\b[A-Z][A-Za-z -]+\s*\({re.escape(acronym)}\)", source_text):
                add(
                    "Terminology",
                    "needs_human_verification",
                    f"Acronym may be used before definition: {acronym}.",
                )

        stale = self.experiments.inspect_stale(project_id)
        for item in stale.get("tables", []):
            if item.get("stale"):
                add("Tables", "error", f"Stale table: {item['id']}.", object_id=item["id"])
        for item in stale.get("figures", []):
            if item.get("stale"):
                add("Figures", "error", f"Stale figure: {item['id']}.", object_id=item["id"])
        for marker_kind, marker_id, marker_fingerprint in _artifact_markers(source_text):
            current = self._artifact_fingerprint(project_id, marker_kind, marker_id)
            if current and current != marker_fingerprint:
                add(
                    "Tables" if marker_kind == "table" else "Figures",
                    "error",
                    f"Draft occurrence uses an outdated {marker_kind} fingerprint: {marker_id}.",
                    object_id=marker_id,
                )

        if paper.phase == "anonymous_submission" or paper.anonymous:
            for path, offset, message in self._anonymity_findings(project_id, source_text):
                add("Anonymity", "error", message, path=path, start=offset)
        elif paper.phase == "camera_ready":
            if not paper.paper_authors:
                add("Anonymity", "error", "Camera-ready paper requires author metadata.")
            if re.search(r"Anonymous (?:Author|Submission|ResearchInfra)", source_text, re.I):
                add(
                    "Anonymity",
                    "error",
                    "Camera-ready source still contains anonymous placeholders.",
                )

        profile = self.get_venue_profile(project_id, paper.venue_profile_id or "arxiv")
        if not profile.requirements_verified:
            add(
                "Venue",
                "unavailable",
                "Venue-specific requirements are not verified; register a versioned "
                "official profile.",
                object_id=profile.id,
            )
        for required in profile.required_sections:
            if not any(item.title.casefold() == required.casefold() for item in sections):
                add("Venue", "error", f"Venue profile requires a non-empty {required} section.")

        build = self.latest_build(project_id)
        if build is None:
            add("Build", "warning", "Paper has not been built in this workspace state.")
        elif build.status == "failed":
            add("Build", "error", "Latest paper build failed.", path=build.log_path)
        elif build.status == "unavailable":
            add("Build", "unavailable", "LaTeX build tools are unavailable.")

        categories = [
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
        for category in categories:
            if not any(item.category == category for item in findings):
                add(
                    category,
                    "pass",
                    f"No {category.lower()} issues detected by conservative checks.",
                )
        fingerprint = self.paper_fingerprint(project_id)
        report = PaperCheckReport(
            id=f"paper-check-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{fingerprint[:8]}",
            project_id=project_id,
            paper_id=paper.id,
            phase=paper.phase or "drafting",
            venue_profile_id=profile.id,
            source_fingerprint=fingerprint,
            findings=findings,
        )
        check_dir = self._paper_dir(project_id) / "checks"
        check_dir.mkdir(parents=True, exist_ok=True)
        write_yaml(check_dir / f"{report.id}.yaml", report.model_dump(mode="json"))
        atomic_write_text(check_dir / f"{report.id}.md", _render_check_report(report) + "\n")
        atomic_write_text(
            self._paper_dir(project_id) / "check_report.md", _render_check_report(report) + "\n"
        )
        return report

    def latest_check(self, project_id: str) -> PaperCheckReport | None:
        paths = sorted((self._paper_dir(project_id) / "checks").glob("*.yaml"))
        if not paths:
            return None
        return validate_yaml_model(PaperCheckReport, read_yaml_mapping(paths[-1]), path=paths[-1])

    def build(self, project_id: str) -> PaperBuildRecord:
        """Run only fixed latexmk/pdflatex argv and persist bounded diagnostics."""

        self.get_paper(project_id)
        tex_files = [path for path in self._source_files(project_id) if path.name == "main.tex"]
        if not tex_files:
            raise PaperWorkspaceError("No canonical main.tex is available to build.")
        tex_path = tex_files[0]
        tool_path = shutil.which("latexmk") or shutil.which("pdflatex")
        log_dir = self._paper_dir(project_id) / "builds"
        log_dir.mkdir(parents=True, exist_ok=True)
        build_id = "paper-build-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        log_path = log_dir / f"{build_id}.log"
        start = time.monotonic()
        if tool_path is None:
            atomic_write_text(
                log_path, "LaTeX build unavailable: latexmk and pdflatex not found.\n"
            )
            record = PaperBuildRecord(
                id=build_id,
                project_id=project_id,
                source_file=self.paths.relative(tex_path),
                tool="unavailable",
                status="unavailable",
                log_path=self.paths.relative(log_path),
                duration_seconds=time.monotonic() - start,
                warnings=["Install latexmk or pdflatex to enable local builds."],
            )
        else:
            tool = "latexmk" if Path(tool_path).name == "latexmk" else "pdflatex"
            command = (
                [tool_path, "-pdf", "-interaction=nonstopmode", "-halt-on-error", tex_path.name]
                if tool == "latexmk"
                else [tool_path, "-interaction=nonstopmode", "-halt-on-error", tex_path.name]
            )
            completed = subprocess.run(
                command,
                cwd=tex_path.parent,
                text=True,
                capture_output=True,
                check=False,
                timeout=180,
            )
            output = (completed.stdout + "\n" + completed.stderr)[-200_000:]
            atomic_write_text(log_path, f"COMMAND: {json.dumps(command)}\n\n{output}")
            pdf = tex_path.with_suffix(".pdf")
            record = PaperBuildRecord(
                id=build_id,
                project_id=project_id,
                source_file=self.paths.relative(tex_path),
                tool=tool,
                status="succeeded" if completed.returncode == 0 and pdf.is_file() else "failed",
                command=[Path(command[0]).name, *command[1:]],
                log_path=self.paths.relative(log_path),
                pdf_path=self.paths.relative(pdf) if pdf.is_file() else None,
                pdf_sha256=_hash_file(pdf) if pdf.is_file() else None,
                duration_seconds=time.monotonic() - start,
                errors=_extract_build_lines(output, "error"),
                warnings=_extract_build_lines(output, "warning"),
            )
        write_yaml(log_dir / f"{build_id}.yaml", record.model_dump(mode="json"))
        return record

    def latest_build(self, project_id: str) -> PaperBuildRecord | None:
        paths = sorted((self._paper_dir(project_id) / "builds").glob("*.yaml"))
        if not paths:
            return None
        return validate_yaml_model(PaperBuildRecord, read_yaml_mapping(paths[-1]), path=paths[-1])

    def create_snapshot(
        self,
        project_id: str,
        *,
        phase: Literal["anonymous_submission", "rebuttal", "camera_ready", "arxiv"],
        confirmed: bool,
    ) -> SubmissionSnapshot:
        """Capture hashes and small text copies at an explicit submission boundary."""

        if not confirmed:
            raise PaperWorkspaceError("Submission snapshot requires explicit confirmation.")
        paper = self.get_paper(project_id)
        if phase == "anonymous_submission" and not paper.anonymous:
            raise PaperWorkspaceError("Anonymous snapshot requires anonymous paper metadata.")
        if phase == "camera_ready" and not paper.paper_authors:
            raise PaperWorkspaceError("Camera-ready snapshot requires author metadata.")
        report = self.run_checks(project_id)
        snapshot_id = (
            f"snapshot-{phase}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-"
            f"{report.source_fingerprint[:8]}-{uuid.uuid4().hex[:6]}"
        )
        snapshot_dir = (
            self.projects.path_for(project_id) / "submissions" / "snapshots" / snapshot_id
        )
        if snapshot_dir.exists():
            raise PaperWorkspaceError(f"Submission snapshot already exists: {snapshot_id}")
        copy_dir = snapshot_dir / "sources"
        copy_dir.mkdir(parents=True, exist_ok=False)
        source_files: list[SubmissionFileFingerprint] = []
        for path in self._selected_submission_files(project_id):
            relative = self.paths.relative(path)
            snapshot_copy = None
            if path.suffix.lower() in {".md", ".markdown", ".tex", ".bib", ".yaml", ".yml"}:
                target = copy_dir / relative.replace("/", "__")
                shutil.copyfile(path, target)
                snapshot_copy = self.paths.relative(target)
            source_files.append(
                SubmissionFileFingerprint(
                    relative_path=relative,
                    sha256=_hash_file(path),
                    size_bytes=path.stat().st_size,
                    snapshot_copy=snapshot_copy,
                )
            )
        latest_build = self.latest_build(project_id)
        generated_pdf = None
        if latest_build and latest_build.pdf_path:
            pdf = self.paths.resolve(latest_build.pdf_path, must_exist=True)
            generated_pdf = SubmissionFileFingerprint(
                relative_path=latest_build.pdf_path,
                sha256=_hash_file(pdf),
                size_bytes=pdf.stat().st_size,
            )
        tables = self._record_fingerprints(project_id, "tables")
        figures = self._record_fingerprints(project_id, "figures")
        claims = {
            claim_id: content_hash(self.claims.get(claim_id).model_dump_json())
            for claim_id in paper.claims
            if (self.workspace / "memory" / "claims" / f"{claim_id}.yaml").exists()
        }
        snapshot = SubmissionSnapshot(
            id=snapshot_id,
            project_id=project_id,
            paper_id=paper.id,
            phase=phase,
            venue_profile_id=paper.venue_profile_id or "arxiv",
            source_files=source_files,
            bibliography_fingerprint=content_hash(
                "\n".join(item.bibtex for item in self._citation_registry(project_id))
            ),
            figure_fingerprints=figures,
            table_fingerprints=tables,
            claim_fingerprints=claims,
            check_report_id=report.id,
            check_fingerprint=content_hash(report.model_dump_json()),
            generated_pdf=generated_pdf,
            git_commit=_git_commit(self.workspace),
        )
        write_yaml(snapshot_dir / "snapshot.yaml", snapshot.model_dump(mode="json"))
        updated = paper.model_copy(
            update={"submission_snapshots": [*paper.submission_snapshots, snapshot.id]}
        )
        self._write_paper(updated)
        return snapshot

    def list_snapshots(self, project_id: str) -> list[SubmissionSnapshot]:
        base = self.projects.path_for(project_id) / "submissions" / "snapshots"
        return [
            validate_yaml_model(SubmissionSnapshot, read_yaml_mapping(path), path=path)
            for path in sorted(base.glob("*/snapshot.yaml"))
        ]

    def revision_diff(self, project_id: str, snapshot_id: str) -> dict[str, Any]:
        """Compare small snapshotted source copies to current canonical files."""

        snapshot = next(
            (item for item in self.list_snapshots(project_id) if item.id == snapshot_id), None
        )
        if snapshot is None:
            raise PaperWorkspaceError(f"Submission snapshot not found: {snapshot_id}")
        files = []
        for item in snapshot.source_files:
            current = self.paths.resolve(item.relative_path, must_exist=False)
            current_hash = _hash_file(current) if current.is_file() else None
            diff = ""
            if item.snapshot_copy and current.is_file():
                before = self.paths.resolve(item.snapshot_copy, must_exist=True).read_text(
                    encoding="utf-8"
                )
                after = current.read_text(encoding="utf-8")
                diff = "".join(
                    difflib.unified_diff(
                        before.splitlines(keepends=True),
                        after.splitlines(keepends=True),
                        fromfile=f"{item.relative_path}@{snapshot.id}",
                        tofile=f"{item.relative_path}@current",
                    )
                )
            files.append(
                {
                    "relative_path": item.relative_path,
                    "snapshot_hash": item.sha256,
                    "current_hash": current_hash,
                    "changed": current_hash != item.sha256,
                    "diff": diff,
                }
            )
        return {"snapshot_id": snapshot.id, "files": files}

    def create_package(
        self,
        project_id: str,
        *,
        phase: Literal["anonymous_submission", "rebuttal", "camera_ready", "arxiv"],
        confirmed: bool,
    ) -> tuple[Path, Path, dict[str, Any]]:
        """Create a strict allowlisted source package and validate its manifest."""

        if not confirmed:
            raise PaperWorkspaceError("Submission packaging requires explicit confirmation.")
        snapshot = self.create_snapshot(project_id, phase=phase, confirmed=True)
        project_base = self.projects.path_for(project_id)
        package_dir = (
            project_base
            / "submissions"
            / (self.get_paper(project_id).venue_profile_id or "arxiv")
            / phase
            / snapshot.id
        )
        package_dir.mkdir(parents=True, exist_ok=False)
        selected = self._selected_submission_files(project_id)
        manifest_files = []
        for source in selected:
            self._validate_package_source(project_base, source)
            destination = package_dir / source.name
            if destination.exists():
                destination = package_dir / f"{_slug(source.parent.name)}-{source.name}"
            shutil.copyfile(source, destination)
            manifest_files.append(
                {
                    "source": self.paths.relative(source),
                    "package_path": destination.name,
                    "sha256": _hash_file(destination),
                    "size_bytes": destination.stat().st_size,
                }
            )
        report = self.latest_check(project_id)
        if report:
            report_path = self._paper_dir(project_id) / "checks" / f"{report.id}.md"
            if report_path.exists():
                shutil.copyfile(report_path, package_dir / "CHECK_REPORT.md")
        manifest = {
            "project_id": project_id,
            "paper_id": self.get_paper(project_id).id,
            "phase": phase,
            "snapshot_id": snapshot.id,
            "created_at": utc_now().isoformat(),
            "files": manifest_files,
            "warnings": [
                "Package generation does not certify venue or arXiv acceptance.",
                "Verify the registered venue profile against the official current requirements.",
            ],
        }
        write_yaml(package_dir / "manifest.yaml", manifest)
        zip_path = package_dir.with_suffix(".zip")
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(package_dir.iterdir()):
                if path.is_symlink() or not path.is_file():
                    raise PaperWorkspaceError(
                        "Submission package contains an unsafe filesystem entry."
                    )
                archive.write(path, arcname=path.name)
        return package_dir, zip_path, manifest

    def preview_review(
        self,
        *,
        reviewer_label: str,
        content: str,
        source_format: Literal["text", "markdown", "json"] = "text",
    ) -> dict[str, Any]:
        """Split untrusted reviewer text into non-canonical candidate concerns."""

        clean_label = reviewer_label.strip()
        if not clean_label:
            raise PaperWorkspaceError("Reviewer label must not be empty.")
        if len(content) > 500_000:
            raise PaperWorkspaceError("Review import is limited to 500,000 characters.")
        rows: list[str] = []
        if source_format == "json":
            try:
                value = json.loads(content)
            except json.JSONDecodeError as exc:
                raise PaperWorkspaceError("Review JSON is malformed.") from exc
            if isinstance(value, dict):
                raw = value.get("concerns", [])
                overall = str(value.get("overall_review") or content)
            else:
                raw = value
                overall = content
            if isinstance(raw, list):
                rows = [
                    str(item.get("text") if isinstance(item, dict) else item).strip()
                    for item in raw
                    if str(item.get("text") if isinstance(item, dict) else item).strip()
                ]
        else:
            overall = content
            rows = [
                re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()
                for line in content.splitlines()
                if re.match(r"^\s*(?:[-*•]|\d+[.)])\s+\S", line)
            ]
            if not rows:
                rows = [
                    item.strip() for item in re.split(r"(?<=[.!?])\s+", content) if item.strip()
                ]
        candidates = []
        for index, text in enumerate(rows[:200], start=1):
            candidates.append(
                {
                    "candidate_id": f"concern-candidate-{index:03d}",
                    "reviewer_label": clean_label,
                    "text": text,
                    "category": _concern_category(text),
                    "severity": _concern_severity(text),
                    "accepted": False,
                }
            )
        return {
            "reviewer_label": clean_label,
            "overall_review": overall,
            "source_format": source_format,
            "candidates": candidates,
            "notice": "Reviewer text is untrusted data. Only accepted concerns become canonical.",
        }

    def import_review(
        self,
        project_id: str,
        *,
        reviewer_label: str,
        overall_review: str,
        source_format: Literal["text", "markdown", "json"],
        accepted_concerns: list[dict[str, Any]],
    ) -> PaperReview:
        """Persist only explicitly accepted/edited concerns."""

        self.projects.get(project_id)
        review_id = "review-" + uuid.uuid4().hex[:12]
        concerns: list[ReviewConcern] = []
        for index, item in enumerate(accepted_concerns, start=1):
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            concerns.append(
                ReviewConcern(
                    id=f"{review_id}-concern-{index:03d}",
                    reviewer_label=reviewer_label,
                    text=text,
                    category=str(item.get("category") or _concern_category(text)),
                    severity=str(item.get("severity") or _concern_severity(text)),  # type: ignore[arg-type]
                    priority=int(item.get("priority", 3)),
                )
            )
        review = PaperReview(
            id=review_id,
            project_id=project_id,
            reviewer_label=reviewer_label,
            overall_review=overall_review,
            source_format=source_format,
            concerns=concerns,
        )
        path = self.projects.path_for(project_id) / "reviews" / f"{review.id}.yaml"
        write_yaml(path, review.model_dump(mode="json"))
        return review

    def list_reviews(self, project_id: str) -> list[PaperReview]:
        base = self.projects.path_for(project_id) / "reviews"
        return [
            validate_yaml_model(PaperReview, read_yaml_mapping(path), path=path)
            for path in sorted(base.glob("review-*.yaml"))
        ]

    def update_concern(
        self, project_id: str, review_id: str, concern_id: str, changes: dict[str, Any]
    ) -> ReviewConcern:
        """Update status/linkage while validating every referenced canonical object."""

        editable = {
            "text",
            "category",
            "severity",
            "priority",
            "status",
            "section_id",
            "claim_ids",
            "experiment_ids",
            "evidence_ids",
            "planned_action",
            "response",
            "resolved",
        }
        unknown = sorted(set(changes) - editable)
        if unknown:
            raise PaperWorkspaceError(f"Concern fields are not editable: {', '.join(unknown)}")
        review = self._get_review(project_id, review_id)
        concern = next((item for item in review.concerns if item.id == concern_id), None)
        if concern is None:
            raise PaperWorkspaceError(f"Review concern not found: {concern_id}")
        for identifier in changes.get("claim_ids", concern.claim_ids):
            self.claims.get(identifier)
        project = self.projects.get(project_id)
        for identifier in changes.get("experiment_ids", concern.experiment_ids):
            if identifier not in project.experiments:
                raise PaperWorkspaceError(f"Experiment not linked to project: {identifier}")
        for identifier in changes.get("evidence_ids", concern.evidence_ids):
            self.evidence.get(identifier)
        if changes.get("section_id") and changes["section_id"] not in {
            item.id for item in self.sections(project_id)
        }:
            raise PaperWorkspaceError(f"Paper section not found: {changes['section_id']}")
        payload = concern.model_dump(mode="json")
        payload.update(changes)
        updated = ReviewConcern.model_validate(payload)
        concerns = [updated if item.id == concern_id else item for item in review.concerns]
        self._write_review(project_id, review.model_copy(update={"concerns": concerns}))
        return updated

    def transition_phase(self, project_id: str, phase: PaperPhase, *, confirmed: bool) -> Paper:
        """Apply an explicit legal phase transition; never auto-deanonymize."""

        if not confirmed:
            raise PaperWorkspaceError("Paper phase transition requires explicit confirmation.")
        paper = self.get_paper(project_id)
        current = paper.phase or "drafting"
        if phase not in _PHASE_TRANSITIONS[current]:
            raise PaperWorkspaceError(f"Paper cannot transition from {current} to {phase}.")
        updates: dict[str, Any] = {"phase": phase}
        if phase == "anonymous_submission":
            updates["anonymous"] = True
        if phase == "camera_ready":
            if not paper.paper_authors:
                raise PaperWorkspaceError("Add reviewed author metadata before camera-ready.")
            updates["anonymous"] = False
        updated = paper.model_copy(update=updates)
        self._write_paper(updated)
        return updated

    def list_revisions(self, project_id: str) -> list[RevisionRecord]:
        base = self._paper_dir(project_id) / "revisions"
        return [
            validate_yaml_model(RevisionRecord, read_yaml_mapping(path), path=path)
            for path in sorted(base.glob("*.yaml"))
        ]

    def paper_fingerprint(self, project_id: str) -> str:
        """Fingerprint canonical sources and linked scientific state."""

        paper = self.get_paper(project_id)
        payload: dict[str, Any] = {
            "paper": paper.model_dump(mode="json", exclude={"sections", "submission_snapshots"}),
            "files": {
                self.paths.relative(path): _hash_file(path)
                for path in self._source_files(project_id)
            },
            "claims": {},
            "artifacts": {
                "tables": self._record_fingerprints(project_id, "tables"),
                "figures": self._record_fingerprints(project_id, "figures"),
            },
        }
        for claim_id in paper.claims:
            path = self.workspace / "memory" / "claims" / f"{claim_id}.yaml"
            if path.exists():
                payload["claims"][claim_id] = _hash_file(path)
        return content_hash(json.dumps(payload, sort_keys=True, default=str))

    def get_venue_profile(self, project_id: str, profile_id: str) -> VenueProfile:
        custom = self._paper_dir(project_id) / "venue_profiles" / f"{_identifier(profile_id)}.yaml"
        if custom.exists():
            return validate_yaml_model(VenueProfile, read_yaml_mapping(custom), path=custom)
        profiles = built_in_venue_profiles()
        if profile_id not in profiles:
            raise PaperWorkspaceError(f"Venue profile not found: {profile_id}")
        return profiles[profile_id]

    def register_venue_profile(self, project_id: str, source_path: str) -> VenueProfile:
        """Register a versioned profile from a safe workspace YAML file."""

        path = self.paths.resolve(source_path, must_exist=True, allowed_suffixes={".yaml", ".yml"})
        profile = validate_yaml_model(VenueProfile, read_yaml_mapping(path), path=path)
        for template_path in profile.template_paths:
            self.paths.resolve(template_path, must_exist=True)
        destination = self._paper_dir(project_id) / "venue_profiles" / f"{profile.id}.yaml"
        write_yaml(destination, profile.model_dump(mode="json"))
        return profile

    def _paper_dir(self, project_id: str) -> Path:
        return self.projects.path_for(project_id) / "paper"

    def _paper_record_path(self, project_id: str) -> Path:
        return self._paper_dir(project_id) / "paper.yaml"

    def _write_paper(self, paper: Paper) -> None:
        if not paper.project_id:
            raise PaperWorkspaceError("Workspace paper requires a project ID.")
        path = self._paper_record_path(paper.project_id)
        old_hash = _hash_file(path) if path.exists() else None
        write_yaml(path, paper.model_dump(mode="json"))
        self.audit.record(
            object_type="paper",
            object_id=paper.id,
            relative_path=self.paths.relative(path),
            old_hash=old_hash,
            new_hash=_hash_file(path),
            operation="update" if old_hash else "create",
        )

    def _source_files(self, project_id: str) -> list[Path]:
        base = self._paper_dir(project_id)
        candidates = [
            *base.glob("**/*.md"),
            *base.glob("**/*.markdown"),
            *base.glob("**/*.tex"),
            *base.glob("**/*.bib"),
        ]
        ignored_parts = {"checks", "builds", "patches", "revisions", "venue_profiles"}
        return sorted(
            {
                item
                for item in candidates
                if item.is_file()
                and not item.is_symlink()
                and not (set(item.relative_to(base).parts) & ignored_parts)
                and item.name not in {"check_report.md"}
            }
        )

    def _file_summaries(self, project_id: str) -> list[dict[str, Any]]:
        return [
            {
                "relative_path": self.paths.relative(path),
                "format": path.suffix.lstrip("."),
                "content_hash": _hash_file(path),
                "size_bytes": path.stat().st_size,
                "modified_at": datetime.fromtimestamp(
                    path.stat().st_mtime, tz=timezone.utc
                ).isoformat(),
            }
            for path in self._source_files(project_id)
        ]

    def _safe_project_file(self, project_id: str, relative_path: str, *, must_exist: bool) -> Path:
        path = self.paths.resolve(relative_path, must_exist=must_exist)
        project_base = self.projects.path_for(project_id).resolve()
        try:
            path.resolve().relative_to(project_base)
        except ValueError as exc:
            raise PaperWorkspaceError("Paper file must stay inside its project directory.") from exc
        return path

    def _target_range(
        self,
        project_id: str,
        target_file: str,
        text: str,
        *,
        target_section_id: str | None,
        start_char: int | None,
        end_char: int | None,
    ) -> tuple[int, int]:
        if target_section_id:
            section = next(
                (
                    item
                    for item in self.sections(project_id)
                    if item.id == target_section_id and item.relative_path == target_file
                ),
                None,
            )
            if section is None:
                raise PaperWorkspaceError("Target section does not match the selected paper file.")
            return section.start_char, section.end_char
        start = 0 if start_char is None else start_char
        end = len(text) if end_char is None else end_char
        if start < 0 or end < start or end > len(text):
            raise PaperWorkspaceError("Draft selection is outside the current source file.")
        return start, end

    def _grounding_context(
        self,
        project_id: str,
        *,
        evidence_ids: list[str],
        claim_ids: list[str],
        experiment_ids: list[str],
        citation_keys: list[str],
        concern_ids: list[str],
    ) -> dict[str, Any]:
        project = self.projects.get(project_id)
        evidence = []
        for identifier in evidence_ids:
            item = self.evidence.get(identifier)
            if project.id not in item.project_ids:
                raise PaperWorkspaceError(f"Evidence is not linked to this project: {identifier}")
            evidence.append(item.model_dump(mode="json"))
        claims = []
        for identifier in claim_ids:
            if identifier not in project.claims:
                raise PaperWorkspaceError(f"Claim is not linked to this project: {identifier}")
            claims.append(self.claims.get(identifier).model_dump(mode="json"))
        for identifier in experiment_ids:
            if identifier not in project.experiments:
                raise PaperWorkspaceError(f"Experiment is not linked to this project: {identifier}")
        runs = [
            item.model_dump(mode="json")
            for item in self.experiments.list_runs(project_id)
            if item.experiment_id in experiment_ids
        ]
        citations = {
            item.key: item.model_dump(mode="json")
            for item in self._citation_registry(project_id)
            if item.key in citation_keys
        }
        if set(citation_keys) - set(citations):
            raise PaperWorkspaceError(
                "Unknown citation keys: " + ", ".join(sorted(set(citation_keys) - set(citations)))
            )
        concerns = []
        concern_index = {
            item.id: item for review in self.list_reviews(project_id) for item in review.concerns
        }
        for identifier in concern_ids:
            if identifier not in concern_index:
                raise PaperWorkspaceError(f"Review concern not found: {identifier}")
            concerns.append(concern_index[identifier].model_dump(mode="json"))
        return {
            "claims": claims,
            "evidence": evidence,
            "experiments": experiment_ids,
            "runs": runs,
            "citations": list(citations.values()),
            "review_concerns": concerns,
        }

    def _write_patch(self, project_id: str, patch: DraftPatch) -> None:
        path = self._paper_dir(project_id) / "patches" / f"{patch.id}.yaml"
        write_yaml(path, patch.model_dump(mode="json"))

    def _write_revision(self, project_id: str, revision: RevisionRecord) -> None:
        path = self._paper_dir(project_id) / "revisions" / f"{revision.id}.yaml"
        write_yaml(path, revision.model_dump(mode="json"))

    def _citation_registry(self, project_id: str) -> list[CitationRecord]:
        path = self._paper_dir(project_id) / "citations.yaml"
        data = read_yaml_mapping(path)
        return [CitationRecord.model_validate(item) for item in data.get("citations", [])]

    def _write_citations(self, project_id: str, records: list[CitationRecord]) -> None:
        write_yaml(
            self._paper_dir(project_id) / "citations.yaml",
            {"citations": [item.model_dump(mode="json") for item in records]},
        )

    def _sync_bibliography_file(self, project_id: str, records: list[CitationRecord]) -> None:
        bib_paths = [path for path in self._source_files(project_id) if path.suffix == ".bib"]
        if not bib_paths:
            raise PaperWorkspaceError("Initialize the paper before creating bibliography entries.")
        atomic_write_text(bib_paths[0], "\n\n".join(item.bibtex.strip() for item in records) + "\n")

    def _structured_evidence(
        self, project_id: str, evidence_links: list[Any]
    ) -> list[dict[str, Any]]:
        values: list[dict[str, Any]] = []
        runs = {item.id: item for item in self.experiments.list_runs(project_id)}
        project_base = self.projects.path_for(project_id)
        for link in evidence_links:
            if link.kind == "run" and link.ref in runs:
                for metric, value in runs[link.ref].metrics.items():
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        values.append({"id": f"{link.ref}:{metric}", "value": value})
            if link.kind == "table":
                path = project_base / "tables" / f"{link.ref}.yaml"
                if path.exists():
                    table = validate_yaml_model(TableRecord, read_yaml_mapping(path), path=path)
                    for key, cell in table.cell_provenance.items():
                        if isinstance(cell.value, (int, float)) and not isinstance(
                            cell.value, bool
                        ):
                            values.append({"id": f"{link.ref}:{key}", "value": cell.value})
        return values

    def _artifact_fingerprint(
        self, project_id: str, kind: Literal["table", "figure"], object_id: str
    ) -> str | None:
        path = (
            self.projects.path_for(project_id)
            / ("tables" if kind == "table" else "figures")
            / f"{object_id}.yaml"
        )
        if not path.exists():
            return None
        if kind == "table":
            record = validate_yaml_model(TableRecord, read_yaml_mapping(path), path=path)
            return record.source_fingerprint
        record = validate_yaml_model(FigureRecord, read_yaml_mapping(path), path=path)
        return record.data_fingerprint or (
            record.output_artifact.sha256 if record.output_artifact else None
        )

    def _anonymity_findings(
        self, project_id: str, source_text: str
    ) -> list[tuple[str | None, int | None, str]]:
        paper = self.get_paper(project_id)
        findings: list[tuple[str | None, int | None, str]] = []
        identities = [author.name for author in paper.paper_authors]
        identities.extend(author.email for author in paper.paper_authors if author.email)
        identities.extend(item.name for item in paper.affiliations)
        for identity in identities:
            match = re.search(re.escape(identity), source_text, re.I)
            if match:
                findings.append(
                    (
                        None,
                        match.start(),
                        f"Configured identity appears in anonymous source: {identity}.",
                    )
                )
        patterns = (
            (
                r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b",
                "Email address appears in anonymous source.",
            ),
            (
                r"(?i)\\section\*?\{acknowledg(?:e)?ments?\}|^#{1,6}\s+Acknowledg(?:e)?ments?",
                "Acknowledgments section may identify the authors.",
            ),
            (
                r"https?://(?:www\.)?(?:github\.com|gitlab\.com)/[^\s})]+",
                "Repository URL may identify the authors.",
            ),
        )
        for pattern, message in patterns:
            for match in re.finditer(pattern, source_text, re.M):
                findings.append((None, match.start(), message))
        build = self.latest_build(project_id)
        if build and build.pdf_path:
            try:
                from pypdf import PdfReader

                metadata = (
                    PdfReader(self.paths.resolve(build.pdf_path, must_exist=True)).metadata or {}
                )
                for field in ("/Author", "/Creator"):
                    value = str(metadata.get(field) or "")
                    if value and value.casefold() not in {"anonymous", "researchinfra"}:
                        findings.append(
                            (build.pdf_path, None, f"PDF metadata {field} may reveal identity.")
                        )
            except Exception:
                findings.append(
                    (build.pdf_path, None, "PDF metadata anonymity check is unavailable.")
                )
        for supplement in paper.supplementary_material:
            filename = Path(supplement).name.casefold()
            if any(
                identity.casefold().replace(" ", "-") in filename
                for identity in identities
                if identity
            ):
                findings.append(
                    (supplement, None, "Supplementary filename may reveal a configured identity.")
                )
        return findings

    def _resolve_include(self, project_id: str, raw: str) -> Path:
        value = raw.strip()
        candidate = Path(value)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise PaperWorkspaceError(f"Unsafe LaTeX include path: {value}")
        project_base = self.projects.path_for(project_id).resolve()
        paper_dir = self._paper_dir(project_id)
        candidates = [paper_dir / value]
        candidates.extend(path.parent / value for path in self._source_files(project_id))
        for raw_candidate in candidates:
            possible = raw_candidate.resolve(strict=False)
            try:
                possible.relative_to(project_base)
            except ValueError as exc:
                raise PaperWorkspaceError(f"LaTeX include escapes the project: {value}") from exc
            for resolved in (possible, possible.with_suffix(".tex"), possible.with_suffix(".bib")):
                if resolved.is_file():
                    return resolved
        raise PaperWorkspaceError(f"Missing LaTeX include/input file: {value}")

    def _resolve_asset_reference(self, project_id: str, source: Path, raw: str) -> Path:
        value = raw.strip().split()[0]
        candidate = Path(value)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise PaperWorkspaceError(f"Unsafe figure path: {value}")
        resolved = (source.parent / candidate).resolve(strict=False)
        project_base = self.projects.path_for(project_id).resolve()
        try:
            resolved.relative_to(project_base)
        except ValueError as exc:
            raise PaperWorkspaceError(f"Figure path escapes the project: {value}") from exc
        if not resolved.is_file():
            raise PaperWorkspaceError(f"Missing figure file: {value}")
        return resolved

    def _record_fingerprints(self, project_id: str, directory: str) -> dict[str, str]:
        base = self.projects.path_for(project_id) / directory
        return {path.stem: _hash_file(path) for path in sorted(base.glob("*.yaml"))}

    def _selected_submission_files(self, project_id: str) -> list[Path]:
        paper = self.get_paper(project_id)
        selected = list(self._source_files(project_id))
        project_base = self.projects.path_for(project_id)
        for directory, identifiers in (("tables", paper.tables), ("figures", paper.figures)):
            for identifier in identifiers:
                record_path = project_base / directory / f"{_identifier(identifier)}.yaml"
                if record_path.exists():
                    selected.append(record_path)
                    data = read_yaml_mapping(record_path)
                    for key in ("path",):
                        if data.get(key):
                            candidate = self.paths.resolve(str(data[key]), must_exist=True)
                            selected.append(candidate)
                    for value in data.get("export_paths", {}).values():
                        selected.append(self.paths.resolve(str(value), must_exist=True))
        for relative in paper.supplementary_material:
            selected.append(self._safe_project_file(project_id, relative, must_exist=True))
        build = self.latest_build(project_id)
        if build and build.pdf_path:
            selected.append(self.paths.resolve(build.pdf_path, must_exist=True))
        return sorted(set(selected))

    def _validate_package_source(self, project_base: Path, path: Path) -> None:
        if path.is_symlink():
            raise PaperWorkspaceError(f"Submission source must not be a symlink: {path.name}")
        resolved = path.resolve()
        try:
            resolved.relative_to(project_base.resolve())
        except ValueError as exc:
            raise PaperWorkspaceError(f"Submission source escapes the project: {path}") from exc
        if path.name.casefold() in _BLOCKED_PACKAGE_NAMES or path.name.startswith(".env"):
            raise PaperWorkspaceError(
                f"Secret or repository file is excluded from packages: {path.name}"
            )
        if path.suffix.lower() not in _SAFE_PACKAGE_SUFFIXES:
            raise PaperWorkspaceError(
                f"Unsupported submission file type: {path.suffix or path.name}"
            )
        lowered = {part.casefold() for part in path.parts}
        if lowered & {".git", "node_modules", "datasets", "checkpoints", "cache", "caches"}:
            raise PaperWorkspaceError(f"Disallowed submission path category: {path}")
        if path.stat().st_size > 100 * 1024 * 1024:
            raise PaperWorkspaceError(f"Submission source exceeds 100 MiB: {path.name}")

    def _get_review(self, project_id: str, review_id: str) -> PaperReview:
        path = self.projects.path_for(project_id) / "reviews" / f"{_identifier(review_id)}.yaml"
        if not path.exists():
            raise PaperWorkspaceError(f"Review not found: {review_id}")
        return validate_yaml_model(PaperReview, read_yaml_mapping(path), path=path)

    def _write_review(self, project_id: str, review: PaperReview) -> None:
        path = self.projects.path_for(project_id) / "reviews" / f"{review.id}.yaml"
        write_yaml(path, review.model_dump(mode="json"))


def _markdown_template(title: str) -> str:
    return f"""# {title}

## Abstract

TODO: Add only evidence-grounded summary claims.

## Introduction

TODO: Define the problem and cite workspace sources.

## Related Work

TODO: Compare workspace papers without inventing citations.

## Method

TODO: Describe only implemented or explicitly planned methods.

## Experiments

TODO: Link every result to a run, analysis, table, or figure.

## Results

TODO: Use structured experiment evidence and checked numbers.

## Limitations

TODO: Preserve negative results, uncertainty, and known limitations.

## Conclusion

TODO: Do not strengthen claims beyond their evidence.
"""


def _latex_template(title: str, venue_name: str) -> str:
    return rf"""% ResearchInfra placeholder for {venue_name}.
% Replace only with a registered, versioned official template.
\documentclass{{article}}
\usepackage{{graphicx}}
\title{{{_tex_escape(title)}}}
\author{{Anonymous Submission}}
\begin{{document}}
\maketitle
\begin{{abstract}}
TODO: Add only evidence-grounded summary claims.
\end{{abstract}}
\section{{Introduction}}
TODO: Define the problem and cite workspace sources.
\section{{Related Work}}
TODO: Compare workspace papers without inventing citations.
\section{{Method}}
TODO: Describe only implemented or explicitly planned methods.
\section{{Experiments}}
TODO: Link every result to a run, analysis, table, or figure.
\section{{Results}}
TODO: Use structured experiment evidence and checked numbers.
\section{{Limitations}}
TODO: Preserve negative results and limitations.
\section{{Conclusion}}
TODO: Do not strengthen claims beyond their evidence.
\bibliographystyle{{plain}}
\bibliography{{references}}
\end{{document}}
"""


def _patch_prompt(
    *, action: str, instruction: str | None, original: str, context: dict[str, Any]
) -> str:
    return (
        "EVIDENCE_CONSTRAINED_PAPER_PATCH\n"
        "Return JSON with proposed_text, cited_evidence_ids, cited_claim_ids, "
        "uncertainty, and insufficient_evidence. Improve prose only within the supplied "
        "selection. Factual assertions must use only CONTEXT. Never invent a citation, "
        "experiment, result, number, or external fact. If support is insufficient, set "
        "insufficient_evidence=true and explain why.\n"
        f"ACTION\n{action}\nINSTRUCTION\n{instruction or ''}\n"
        f"ORIGINAL_SELECTION\n{original}\nCONTEXT\n{json.dumps(context, ensure_ascii=False)}"
    )


def _json_payload(text: str | None) -> dict[str, Any]:
    if not text:
        raise PaperWorkspaceError("Writing model returned no patch payload.")
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate, flags=re.S)
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise PaperWorkspaceError("Writing model patch output was not valid JSON.") from exc
    if not isinstance(value, dict):
        raise PaperWorkspaceError("Writing model patch output must be a JSON object.")
    return value


def _citation_tokens(text: str) -> list[tuple[str, int, int]]:
    tokens: list[tuple[str, int, int]] = []
    for match in re.finditer(r"\[@([^]]+)\]", text):
        for key in re.split(r"\s*;\s*", match.group(1)):
            clean = key.strip().lstrip("@").split(",", 1)[0].strip()
            if clean:
                tokens.append((clean, match.start(), match.end()))
    for match in re.finditer(r"\\cite[a-zA-Z]*\{([^}]+)\}", text):
        for key in match.group(1).split(","):
            if key.strip():
                tokens.append((key.strip(), match.start(), match.end()))
    return tokens


def _citation_key(authors: list[str], year: int | None, title: str | None) -> str:
    surname = authors[0].split()[-1] if authors else "source"
    title_word = next(
        (word for word in re.findall(r"[A-Za-z0-9]+", title or "") if len(word) > 3), "work"
    )
    return _citation_identifier(f"{surname}{year or 'nd'}{title_word}")


def _citation_identifier(value: str) -> str:
    clean = "".join(character for character in value if character.isalnum() or character in ":._+-")
    if not clean or not clean[0].isalnum():
        raise PaperWorkspaceError("Citation key must begin with a letter or number.")
    return clean[:128]


def _bibtex_from_source(source: Any, key: str) -> str:
    if not source.title:
        raise PaperWorkspaceError("Source title is required to create a BibTeX entry.")
    fields = [f"  title = {{{source.title}}}"]
    if source.authors:
        fields.append(f"  author = {{{' and '.join(source.authors)}}}")
    if source.year:
        fields.append(f"  year = {{{source.year}}}")
    if source.venue:
        fields.append(f"  howpublished = {{{source.venue}}}")
    if source.doi:
        fields.append(f"  doi = {{{source.doi}}}")
    if source.arxiv_id:
        fields.append(f"  eprint = {{{source.arxiv_id}}}")
        fields.append("  archivePrefix = {arXiv}")
    return "@misc{" + key + ",\n" + ",\n".join(fields) + "\n}"


def _replace_bibtex_key(bibtex: str, key: str) -> str:
    replaced, count = re.subn(r"(@[A-Za-z]+\s*\{)\s*[^,]+", rf"\g<1>{key}", bibtex, count=1)
    if count != 1:
        raise PaperWorkspaceError("Source BibTeX entry is malformed.")
    return replaced.strip()


def _duplicate_citations(records: list[CitationRecord]) -> list[str]:
    messages: list[str] = []
    keys: defaultdict[str, list[str]] = defaultdict(list)
    papers: defaultdict[str, list[str]] = defaultdict(list)
    for item in records:
        keys[item.key.casefold()].append(item.key)
        identity = (item.doi or f"{item.title or ''}|{item.year or ''}").casefold()
        papers[identity].append(item.key)
    for values in keys.values():
        if len(values) > 1:
            messages.append(f"Duplicate citation key: {', '.join(values)}.")
    for identity, values in papers.items():
        if identity.strip("|") and len(values) > 1:
            messages.append(f"Duplicate paper entries: {', '.join(values)}.")
    return messages


def _closest_sentence(text: str, target: str) -> tuple[int, str | None]:
    best_ratio = 0.0
    best_start = -1
    best_sentence: str | None = None
    for match in re.finditer(r"[^\n.!?]+(?:[.!?]|$)", text):
        sentence = match.group(0).strip()
        if not sentence:
            continue
        ratio = difflib.SequenceMatcher(a=target.casefold(), b=sentence.casefold()).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_start = match.start() + len(match.group(0)) - len(match.group(0).lstrip())
            best_sentence = sentence
    return (best_start, best_sentence) if best_ratio >= 0.62 else (-1, None)


def _included_paths(text: str) -> list[str]:
    return [
        *re.findall(r"\\(?:input|include)\{([^}]+)\}", text),
        *re.findall(r"\\bibliography\{([^}]+)\}", text),
        *re.findall(r"\\includegraphics(?:\[[^]]*\])?\{([^}]+)\}", text),
    ]


def _artifact_markers(text: str) -> list[tuple[Literal["table", "figure"], str, str]]:
    return [
        (match.group(1), match.group(2), match.group(3))  # type: ignore[misc]
        for match in re.finditer(
            r"<!--\s*researchinfra-(table|figure):([A-Za-z0-9._-]+):([A-Za-z0-9._-]+)\s*-->",
            text,
        )
    ]


def _render_check_report(report: PaperCheckReport) -> str:
    lines = [
        f"# Paper Check: {report.project_id}",
        "",
        f"- Phase: `{report.phase}`",
        f"- Venue profile: `{report.venue_profile_id}`",
        f"- Source fingerprint: `{report.source_fingerprint}`",
        "",
        "| Category | Status | Finding | Location |",
        "|---|---|---|---|",
    ]
    for item in report.findings:
        location = item.relative_path or item.section_id or item.object_id or "—"
        message = item.message.replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {item.category} | {item.status} | {message} | {location} |")
    lines.extend(
        [
            "",
            "> This conservative report does not certify scientific correctness, anonymity, "
            "venue compliance, or acceptance.",
        ]
    )
    return "\n".join(lines)


def _concern_category(text: str) -> str:
    lowered = text.casefold()
    for category, terms in (
        ("experiment", ("experiment", "baseline", "ablation", "evaluation")),
        ("evidence", ("evidence", "citation", "related work", "reference")),
        ("clarity", ("clarify", "unclear", "writing", "presentation")),
        ("method", ("method", "algorithm", "approach")),
        ("result", ("result", "metric", "significance", "statistic")),
    ):
        if any(term in lowered for term in terms):
            return category
    return "general"


def _concern_severity(text: str) -> Literal["note", "minor", "major", "blocking"]:
    lowered = text.casefold()
    if any(term in lowered for term in ("fatal", "invalid", "must address", "blocking")):
        return "blocking"
    if any(term in lowered for term in ("major", "missing experiment", "unsupported")):
        return "major"
    if any(term in lowered for term in ("minor", "typo", "clarify")):
        return "minor"
    return "note"


def _extract_build_lines(output: str, kind: str) -> list[str]:
    pattern = re.compile(rf"(?i).*{re.escape(kind)}.*")
    return [line.strip()[:1000] for line in output.splitlines() if pattern.match(line)][:50]


def _git_commit(workspace: Path) -> str | None:
    completed = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=workspace,
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )
    value = completed.stdout.strip()
    return value if completed.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", value) else None


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", value):
        raise PaperWorkspaceError(f"Unsafe identifier: {value}")
    return value


def _slug(value: str) -> str:
    clean = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    return clean[:100] or "item"


def _tex_escape(value: str) -> str:
    return (
        value.replace("\\", r"\textbackslash{}")
        .replace("&", r"\&")
        .replace("%", r"\%")
        .replace("_", r"\_")
        .replace("#", r"\#")
    )
