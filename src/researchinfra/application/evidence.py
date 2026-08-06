"""Durable evidence spans and claim records backed by canonical YAML files."""

from __future__ import annotations

import hashlib
from pathlib import Path

from researchinfra.application.storage import AuditLog
from researchinfra.documents import DocumentNotFoundError, DocumentStore
from researchinfra.schemas import Claim, SavedEvidenceSpan
from researchinfra.sources import SourceRegistry
from researchinfra.workspace_files import (
    content_hash,
    read_yaml_mapping,
    validate_yaml_model,
    write_yaml,
)


class EvidenceStoreError(RuntimeError):
    """Raised when an evidence span cannot be validated or stored."""


class EvidenceStore:
    """Persist exact extracted-text excerpts under ``memory/evidence``."""

    def __init__(self, workspace: str | Path, audit: AuditLog | None = None) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.base = self.workspace / "memory" / "evidence"
        self.documents = DocumentStore(self.workspace)
        self.sources = SourceRegistry(self.workspace)
        self.audit = audit or AuditLog(self.workspace)

    def list(
        self,
        *,
        source_id: str | None = None,
        document_id: str | None = None,
        project_id: str | None = None,
        tag: str | None = None,
    ) -> list[SavedEvidenceSpan]:
        records: list[SavedEvidenceSpan] = []
        if not self.base.exists():
            return records
        for path in sorted(self.base.glob("*.yaml")):
            record = validate_yaml_model(
                SavedEvidenceSpan,
                read_yaml_mapping(path),
                path=path,
            )
            if source_id and record.source_id != source_id:
                continue
            if document_id and record.document_id != document_id:
                continue
            if project_id and project_id not in record.project_ids:
                continue
            if tag and tag not in record.tags:
                continue
            records.append(record)
        return sorted(records, key=lambda item: item.created_at)

    def get(self, evidence_id: str) -> SavedEvidenceSpan:
        path = self.base / f"{evidence_id}.yaml"
        if not path.exists():
            raise EvidenceStoreError(f"Evidence span not found: {evidence_id}")
        return validate_yaml_model(
            SavedEvidenceSpan,
            read_yaml_mapping(path),
            path=path,
        )

    def create(
        self,
        *,
        source_id: str,
        document_id: str,
        quote: str,
        section: str | None = None,
        chunk_id: str | None = None,
        start_char: int | None = None,
        end_char: int | None = None,
        note: str | None = None,
        tags: list[str] | None = None,
        project_ids: list[str] | None = None,
    ) -> SavedEvidenceSpan:
        document = self.documents.get(document_id)
        if document.source_id != source_id:
            raise EvidenceStoreError("Document and source references do not match.")
        self.sources.get(source_id)
        text = self.documents.read_text(document)
        clean_quote = quote.strip()
        if not clean_quote:
            raise EvidenceStoreError("Evidence quote must not be empty.")
        if start_char is not None or end_char is not None:
            if start_char is None or end_char is None or end_char <= start_char:
                raise EvidenceStoreError("Evidence offsets must form a valid character range.")
            if text[start_char:end_char] != quote:
                raise EvidenceStoreError("Evidence quote does not match the supplied offsets.")
        elif clean_quote not in text:
            raise EvidenceStoreError("Evidence quote was not found in the extracted document.")
        if chunk_id and not any(chunk.id == chunk_id for chunk in document.chunks):
            raise EvidenceStoreError(f"Document chunk not found: {chunk_id}")

        digest_input = "|".join(
            [document_id, chunk_id or "", str(start_char), str(end_char), clean_quote]
        )
        evidence_id = "evidence-" + hashlib.sha256(digest_input.encode("utf-8")).hexdigest()[:12]
        record = SavedEvidenceSpan(
            id=evidence_id,
            source_id=source_id,
            document_id=document_id,
            section=section,
            chunk_id=chunk_id,
            quote=quote,
            start_char=start_char,
            end_char=end_char,
            note=note,
            tags=tags or [],
            project_ids=project_ids or [],
        )
        path = self.base / f"{record.id}.yaml"
        old_hash = content_hash(path.read_bytes()) if path.exists() else None
        write_yaml(path, record.model_dump(mode="json"))
        self.audit.record(
            object_type="evidence_span",
            object_id=record.id,
            relative_path=str(path.relative_to(self.workspace)),
            old_hash=old_hash,
            new_hash=content_hash(path.read_bytes()),
            operation="update" if old_hash else "create",
        )
        return record


class ClaimStore:
    """Persist manually managed claims without replacing conservative checks."""

    def __init__(self, workspace: str | Path, audit: AuditLog | None = None) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.base = self.workspace / "memory" / "claims"
        self.audit = audit or AuditLog(self.workspace)

    def list(self) -> list[Claim]:
        claims: list[Claim] = []
        if not self.base.exists():
            return claims
        for path in sorted(self.base.glob("*.yaml")):
            claims.append(validate_yaml_model(Claim, read_yaml_mapping(path), path=path))
        return sorted(claims, key=lambda item: item.created_at)

    def get(self, claim_id: str) -> Claim:
        path = self.base / f"{claim_id}.yaml"
        if not path.exists():
            raise EvidenceStoreError(f"Claim not found: {claim_id}")
        return validate_yaml_model(Claim, read_yaml_mapping(path), path=path)

    def write(self, claim: Claim) -> Claim:
        path = self.base / f"{claim.id}.yaml"
        old_hash = content_hash(path.read_bytes()) if path.exists() else None
        write_yaml(path, claim.model_dump(mode="json"))
        self.audit.record(
            object_type="claim",
            object_id=claim.id,
            relative_path=str(path.relative_to(self.workspace)),
            old_hash=old_hash,
            new_hash=content_hash(path.read_bytes()),
            operation="update" if old_hash else "create",
        )
        return claim


def ensure_document_exists(store: DocumentStore, document_id: str) -> None:
    """Translate a document lookup into an evidence-oriented error."""

    try:
        store.get(document_id)
    except DocumentNotFoundError as exc:
        raise EvidenceStoreError(str(exc)) from exc
