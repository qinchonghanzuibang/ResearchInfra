"""Preview-first, durable research import services shared by CLI and GUI."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from pypdf import PdfReader

from researchinfra.application.storage import AuditLog, SafeWorkspacePaths
from researchinfra.documents import DocumentError, DocumentExtractor, DocumentStore
from researchinfra.indexing import WorkspaceIndex
from researchinfra.models.adapters import redact_sensitive_text
from researchinfra.schemas import (
    DuplicateMatch,
    ImportBatch,
    ImportBatchItem,
    ImportCandidate,
    ImportInputType,
    Source,
    utc_now,
)
from researchinfra.sources import SourceNotFoundError, SourceRegistry
from researchinfra.workflows import ProjectService
from researchinfra.workspace import require_workspace
from researchinfra.workspace_files import atomic_write_text, read_yaml_mapping, write_yaml


class ImportServiceError(RuntimeError):
    """Base error for safe user-facing import failures."""


class ImportLimitError(ImportServiceError):
    """Raised when configured upload or download limits are exceeded."""


class ImportParseError(ImportServiceError):
    """Raised when a bibliography cannot produce trustworthy candidates."""


class ImportBatchNotFoundError(ImportServiceError):
    """Raised when a batch or candidate does not exist."""


class ImportRemoteError(ImportServiceError):
    """Raised for bounded, sanitized remote metadata/download failures."""


class ImportLimits:
    """Configurable limits with conservative local-product defaults."""

    def __init__(
        self,
        *,
        max_file_bytes: int = 100 * 1024 * 1024,
        max_batch_bytes: int = 500 * 1024 * 1024,
        max_items: int = 100,
        max_remote_bytes: int = 100 * 1024 * 1024,
    ) -> None:
        self.max_file_bytes = max_file_bytes
        self.max_batch_bytes = max_batch_bytes
        self.max_items = max_items
        self.max_remote_bytes = max_remote_bytes

    def as_dict(self) -> dict[str, int]:
        return {
            "max_file_bytes": self.max_file_bytes,
            "max_batch_bytes": self.max_batch_bytes,
            "max_items": self.max_items,
            "max_remote_bytes": self.max_remote_bytes,
        }


class _BoundedRedirectHandler(HTTPRedirectHandler):
    max_redirections = 5
    max_repeats = 2


RemoteFetcher = Callable[[str, int], tuple[bytes, str]]


def fetch_remote(url: str, max_bytes: int) -> tuple[bytes, str]:
    """Fetch one HTTP(S) resource with retries, redirect and size limits."""

    normalized = validate_remote_url(url)
    request = Request(
        normalized,
        headers={
            "User-Agent": "ResearchInfra/0.1 (+https://github.com/qinchonghanzuibang/ResearchInfra)",
            "Accept": (
                "application/json, application/atom+xml, text/html, application/pdf, */*;q=0.5"
            ),
        },
    )
    opener = build_opener(_BoundedRedirectHandler())
    last: Exception | None = None
    for attempt in range(3):
        try:
            with opener.open(request, timeout=20) as response:  # noqa: S310
                length = response.headers.get("Content-Length")
                if length and int(length) > max_bytes:
                    raise ImportLimitError(
                        f"Remote content exceeds the {max_bytes // (1024 * 1024)} MiB limit."
                    )
                chunks: list[bytes] = []
                total = 0
                while True:
                    chunk = response.read(min(1024 * 1024, max_bytes + 1 - total))
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise ImportLimitError(
                            f"Remote content exceeds the {max_bytes // (1024 * 1024)} MiB limit."
                        )
                    chunks.append(chunk)
                return b"".join(chunks), response.headers.get_content_type()
        except ImportLimitError:
            raise
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            last = exc
            if attempt < 2:
                time.sleep(0.2 * (attempt + 1))
    message = getattr(last, "reason", None) or getattr(last, "code", None) or "request failed"
    raise ImportRemoteError(f"Remote request failed: {message}") from last


def validate_remote_url(value: str) -> str:
    clean = value.strip()
    parsed = urlparse(clean)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ImportServiceError("Only well-formed HTTP and HTTPS URLs are supported.")
    if parsed.username or parsed.password:
        raise ImportServiceError("URLs containing embedded credentials are not allowed.")
    return clean


def normalize_doi(value: str | None) -> str | None:
    if not value:
        return None
    clean = unquote(value.strip()).lower()
    clean = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", clean)
    clean = re.sub(r"^doi:\s*", "", clean).strip().rstrip(".,;)")
    return clean if re.fullmatch(r"10\.\d{4,9}/\S+", clean) else None


def normalize_arxiv_id(value: str | None) -> str | None:
    if not value:
        return None
    clean = value.strip()
    parsed = urlparse(clean)
    if parsed.netloc.lower() in {"arxiv.org", "www.arxiv.org"}:
        clean = re.sub(r"^/(?:abs|pdf)/", "", parsed.path)
    clean = re.sub(r"^arxiv:\s*", "", clean, flags=re.IGNORECASE)
    clean = clean.removesuffix(".pdf").split("?", 1)[0]
    if re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?", clean):
        return clean
    if re.fullmatch(r"[a-z-]+(?:\.[A-Z]{2})?/\d{7}(v\d+)?", clean, flags=re.IGNORECASE):
        return clean
    return None


def normalize_title(value: str | None) -> str:
    if not value:
        return ""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    normalized = " ".join(re.sub(r"[^\w]+", " ", normalized, flags=re.UNICODE).split())
    return normalized


def sanitize_upload_name(value: str) -> str:
    """Return one harmless Unicode basename, discarding browser path fragments."""

    name = value.replace("\\", "/").split("/")[-1].strip().replace("\x00", "")
    name = unicodedata.normalize("NFC", name)
    name = re.sub(r"[\x00-\x1f\x7f]", "", name)
    name = re.sub(r"[/:]", "-", name)
    name = name.lstrip(". ")[:180]
    return name or "untitled-import"


def redact_external_paths(value: Any) -> Any:
    """Preserve imported metadata while removing host-specific absolute paths."""

    if isinstance(value, dict):
        return {str(key): redact_external_paths(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_external_paths(item) for item in value]
    if isinstance(value, tuple):
        return [redact_external_paths(item) for item in value]
    if not isinstance(value, str):
        return value
    clean = value.strip()
    parsed = urlparse(clean)
    if parsed.scheme.lower() in {"http", "https"}:
        return value
    if parsed.scheme.lower() == "file":
        return sanitize_upload_name(unquote(parsed.path))
    if clean.startswith(("/", "~/", "~\\", "\\\\")) or re.match(r"^[A-Za-z]:[\\/]", clean):
        return sanitize_upload_name(clean)
    return value


class BatchStore:
    """Atomic YAML persistence for canonical import batches."""

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = require_workspace(workspace)
        self.base = self.workspace / "imports" / "batches"

    def list(self) -> list[ImportBatch]:
        if not self.base.exists():
            return []
        batches = [self._read(path) for path in sorted(self.base.glob("*.yaml"))]
        return sorted(batches, key=lambda item: item.created_at, reverse=True)

    def get(self, batch_id: str) -> ImportBatch:
        path = self.base / f"{batch_id}.yaml"
        if not path.is_file():
            raise ImportBatchNotFoundError(f"Import batch not found: {batch_id}")
        return self._read(path)

    def write(self, batch: ImportBatch) -> ImportBatch:
        items = batch.items
        updated = batch.model_copy(
            update={
                "updated_at": utc_now(),
                "candidate_count": len(items),
                "imported_count": sum(
                    item.status in {"completed", "completed_with_warnings"} for item in items
                ),
                "skipped_count": sum(item.status in {"skipped", "cancelled"} for item in items),
                "duplicate_count": sum(item.candidate.duplicate is not None for item in items),
                "failed_count": sum(item.status in {"failed", "interrupted"} for item in items),
            }
        )
        self.base.mkdir(parents=True, exist_ok=True)
        write_yaml(self.base / f"{batch.id}.yaml", updated.model_dump(mode="json"))
        return updated

    def _read(self, path: Path) -> ImportBatch:
        try:
            return ImportBatch.model_validate(read_yaml_mapping(path))
        except Exception as exc:
            raise ImportServiceError(f"Malformed import batch record: {path.name}") from exc


class DuplicateDetector:
    """Deterministic identifier, hash and conservative title duplicate matching."""

    def __init__(self, sources: SourceRegistry) -> None:
        self.sources = sources

    def match(self, candidate: ImportCandidate) -> DuplicateMatch | None:
        candidate_doi = normalize_doi(candidate.doi)
        candidate_arxiv = normalize_arxiv_id(candidate.arxiv_id)
        for source in self.sources.list():
            if candidate.file_sha256 and source.file_sha256 == candidate.file_sha256:
                return DuplicateMatch(
                    source_id=source.id,
                    confidence="high",
                    reasons=["Identical SHA-256 file content"],
                    compared_identifiers={"sha256": candidate.file_sha256},
                )
            source_doi = normalize_doi(source.doi or source.external_id)
            if candidate_doi and source_doi == candidate_doi:
                return DuplicateMatch(
                    source_id=source.id,
                    confidence="high",
                    reasons=["Exact normalized DOI"],
                    compared_identifiers={"doi": candidate_doi},
                )
            source_arxiv = normalize_arxiv_id(source.arxiv_id or source.external_id)
            if candidate_arxiv and source_arxiv == candidate_arxiv:
                return DuplicateMatch(
                    source_id=source.id,
                    confidence="high",
                    reasons=["Exact normalized arXiv identifier"],
                    compared_identifiers={"arxiv_id": candidate_arxiv},
                )

        title = normalize_title(candidate.title)
        if not title:
            return None
        candidate_authors = _author_keys(candidate.authors)
        for source in self.sources.list():
            if normalize_title(source.title) != title:
                continue
            if candidate.year and source.year and candidate.year != source.year:
                continue
            source_authors = _author_keys(source.authors)
            if (
                candidate_authors
                and source_authors
                and not candidate_authors.intersection(source_authors)
            ):
                continue
            reasons = ["Normalized title matches"]
            if candidate.year and source.year:
                reasons.append("Publication year matches")
            if candidate_authors and source_authors:
                reasons.append("Author names overlap")
            return DuplicateMatch(
                source_id=source.id,
                confidence="possible",
                reasons=reasons,
                compared_identifiers={"normalized_title": title},
            )
        return None


class ImportService:
    """Analyze, preview and safely commit imports for one workspace."""

    def __init__(
        self,
        workspace: str | Path,
        *,
        limits: ImportLimits | None = None,
        remote_fetcher: RemoteFetcher | None = None,
    ) -> None:
        self.workspace = require_workspace(workspace)
        self.paths = SafeWorkspacePaths(self.workspace)
        self.limits = limits or ImportLimits()
        self.fetcher = remote_fetcher or fetch_remote
        self.sources = SourceRegistry(self.workspace)
        self.documents = DocumentStore(self.workspace)
        self.projects = ProjectService(self.workspace)
        self.index = WorkspaceIndex(self.workspace)
        self.audit = AuditLog(self.workspace)
        self.batches = BatchStore(self.workspace)
        self.detector = DuplicateDetector(self.sources)
        self.staging = self.workspace / ".researchinfra" / "import-staging"
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="researchinfra-import")
        self._futures: dict[str, Future[None]] = {}
        self._lock = threading.RLock()
        self.recover_interrupted()

    def capabilities(self) -> dict[str, Any]:
        return {
            "formats": [
                "pdf",
                "markdown",
                "text",
                "html",
                "bibtex",
                "ris",
                "csl-json",
                "zotero-json",
            ],
            "remote": ["arxiv", "doi", "url"],
            "duplicate_actions": ["skip", "merge", "distinct"],
            "limits": self.limits.as_dict(),
            "folder_selection": True,
            "archives": False,
        }

    def analyze_files(self, paths: Iterable[str | Path]) -> ImportBatch:
        values = [Path(path).expanduser().resolve() for path in paths]
        uploads: list[tuple[str, str, BinaryIO]] = []
        handles: list[BinaryIO] = []
        try:
            for path in values:
                handle = path.open("rb")
                handles.append(handle)
                uploads.append((path.name, path.name, handle))
            return self.analyze_uploads(uploads)
        finally:
            for handle in handles:
                handle.close()

    def analyze_uploads(self, uploads: list[tuple[str, str, BinaryIO]]) -> ImportBatch:
        if not uploads:
            raise ImportServiceError("Select at least one supported file.")
        if len(uploads) > self.limits.max_items:
            raise ImportLimitError(f"A batch may contain at most {self.limits.max_items} files.")
        batch = self._new_batch("files", f"{len(uploads)} uploaded file(s)")
        input_files: list[dict[str, Any]] = []
        candidates: list[ImportCandidate] = []
        total = 0
        try:
            for original_name, relative_name, stream in uploads:
                safe_name = sanitize_upload_name(relative_name or original_name)
                staged, size, digest = self._stage_stream(batch.id, safe_name, stream)
                total += size
                if total > self.limits.max_batch_bytes:
                    raise ImportLimitError(
                        "The upload batch exceeds "
                        f"{self.limits.max_batch_bytes // (1024 * 1024)} MiB."
                    )
                suffix = Path(safe_name).suffix.lower()
                descriptor = {
                    "name": safe_name,
                    "size_bytes": size,
                    "sha256": digest,
                    "staged_path": self.paths.relative(staged),
                    "preserve": suffix in {".bib", ".ris", ".json"},
                }
                input_files.append(descriptor)
                if suffix in {".bib", ".ris", ".json"}:
                    text = staged.read_text(encoding="utf-8")
                    parsed = parse_bibliography(text, filename=safe_name)
                    for raw in parsed:
                        candidates.append(
                            self._candidate_from_metadata(batch.id, raw, len(candidates))
                        )
                elif suffix in {".pdf", ".md", ".markdown", ".txt", ".text", ".html", ".htm"}:
                    candidates.append(
                        self._candidate_from_file(
                            batch.id,
                            staged=staged,
                            safe_name=safe_name,
                            size=size,
                            digest=digest,
                            index=len(candidates),
                        )
                    )
                else:
                    raise ImportParseError(f"Unsupported import file type: {suffix or '(none)'}")
            if not candidates:
                raise ImportParseError("The selected files contained no importable records.")
            items = [
                ImportBatchItem(candidate=self._with_duplicate(candidate))
                for candidate in candidates
            ]
            return self.batches.write(
                batch.model_copy(update={"items": items, "input_files": input_files})
            )
        except Exception:
            shutil.rmtree(self.staging / batch.id, ignore_errors=True)
            raise

    def analyze_bibliography(
        self, content: str, *, filename: str = "bibliography.bib"
    ) -> ImportBatch:
        stream = _BytesReader(content.encode("utf-8"))
        return self.analyze_uploads([(filename, filename, stream)])

    def analyze_arxiv(self, values: list[str], *, download_pdf: bool = True) -> ImportBatch:
        identifiers = [normalize_arxiv_id(value) for value in values if value.strip()]
        if not identifiers or any(identifier is None for identifier in identifiers):
            raise ImportParseError("One or more arXiv identifiers or URLs are invalid.")
        if len(identifiers) > self.limits.max_items:
            raise ImportLimitError(f"A batch may contain at most {self.limits.max_items} items.")
        joined = ",".join(identifier for identifier in identifiers if identifier)
        data, _ = self.fetcher(
            f"https://export.arxiv.org/api/query?id_list={quote(joined)}",
            min(self.limits.max_remote_bytes, 5 * 1024 * 1024),
        )
        candidates = parse_arxiv_metadata(data.decode("utf-8", errors="replace"))
        if not candidates:
            raise ImportRemoteError("The arXiv metadata service returned no matching papers.")
        batch = self._new_batch("arxiv", f"{len(identifiers)} arXiv identifier(s)")
        normalized: list[ImportCandidate] = []
        for index, raw in enumerate(candidates):
            candidate = self._candidate_from_metadata(batch.id, raw, index)
            candidate = candidate.model_copy(
                update={
                    "download_pdf": download_pdf,
                    "remote_pdf_url": raw.get("remote_pdf_url"),
                    "attachment_available": bool(raw.get("remote_pdf_url")),
                }
            )
            normalized.append(self._with_duplicate(candidate))
        return self.batches.write(
            batch.model_copy(
                update={"items": [ImportBatchItem(candidate=item) for item in normalized]}
            )
        )

    def analyze_dois(self, values: list[str], *, download_pdf: bool = False) -> ImportBatch:
        dois = [normalize_doi(value) for value in values if value.strip()]
        if not dois or any(doi is None for doi in dois):
            raise ImportParseError("One or more DOI values or URLs are invalid.")
        if len(dois) > self.limits.max_items:
            raise ImportLimitError(f"A batch may contain at most {self.limits.max_items} items.")
        batch = self._new_batch("doi", f"{len(dois)} DOI value(s)")
        candidates: list[ImportCandidate] = []
        for index, doi in enumerate(dois):
            data, _ = self.fetcher(
                f"https://api.crossref.org/works/{quote(str(doi), safe='')}",
                min(self.limits.max_remote_bytes, 5 * 1024 * 1024),
            )
            raw = parse_crossref_metadata(json.loads(data.decode("utf-8")))
            candidate = self._candidate_from_metadata(batch.id, raw, index).model_copy(
                update={
                    "download_pdf": download_pdf and bool(raw.get("remote_pdf_url")),
                    "remote_pdf_url": raw.get("remote_pdf_url"),
                    "attachment_available": bool(raw.get("remote_pdf_url")),
                }
            )
            candidates.append(self._with_duplicate(candidate))
        return self.batches.write(
            batch.model_copy(
                update={"items": [ImportBatchItem(candidate=item) for item in candidates]}
            )
        )

    def analyze_url(self, value: str, *, download: bool = False) -> ImportBatch:
        url = validate_remote_url(value)
        data, content_type = self.fetcher(url, self.limits.max_remote_bytes)
        batch = self._new_batch("url", urlparse(url).netloc)
        staged_path: str | None = None
        digest: str | None = None
        upload_name: str | None = None
        title = urlparse(url).path.rstrip("/").split("/")[-1] or urlparse(url).netloc
        warnings: list[str] = []
        attachment = download or content_type == "application/pdf"
        if attachment:
            upload_name = sanitize_upload_name(title or "download")
            if content_type == "application/pdf" and not upload_name.lower().endswith(".pdf"):
                upload_name += ".pdf"
            staged, _, digest = self._stage_stream(batch.id, upload_name, _BytesReader(data))
            staged_path = self.paths.relative(staged)
        elif content_type == "text/html":
            match = re.search(
                r"<title[^>]*>(.*?)</title>", data.decode("utf-8", errors="replace"), re.I | re.S
            )
            if match:
                title = " ".join(re.sub(r"<[^>]+>", " ", match.group(1)).split())
        else:
            warnings.append(f"URL returned {content_type}; it will be imported as metadata only.")
        candidate = ImportCandidate(
            id=self._candidate_id(batch.id, 0, title),
            title=title,
            source_type="web" if content_type != "application/pdf" else "paper",
            url=url,
            attachment_available=attachment,
            staged_path=staged_path,
            upload_name=upload_name,
            size_bytes=len(data) if attachment else None,
            file_sha256=digest,
            warnings=warnings,
            raw_metadata={"content_type": content_type, "source": "url"},
        )
        return self.batches.write(
            batch.model_copy(
                update={"items": [ImportBatchItem(candidate=self._with_duplicate(candidate))]}
            )
        )

    def update_candidate(
        self, batch_id: str, candidate_id: str, changes: dict[str, Any]
    ) -> ImportBatch:
        editable = {
            "selected",
            "title",
            "authors",
            "year",
            "venue",
            "doi",
            "arxiv_id",
            "url",
            "abstract",
            "keywords",
            "tags",
            "citation_key",
            "duplicate_action",
            "replace_fields",
            "project_id",
            "download_pdf",
        }
        unexpected = sorted(set(changes) - editable)
        if unexpected:
            raise ImportServiceError(f"Candidate fields are not editable: {', '.join(unexpected)}")
        with self._lock:
            batch = self.batches.get(batch_id)
            if batch.status != "preview":
                raise ImportServiceError("Only preview candidates can be edited.")
            found = False
            items: list[ImportBatchItem] = []
            for item in batch.items:
                if item.candidate.id != candidate_id:
                    items.append(item)
                    continue
                found = True
                payload = item.candidate.model_dump()
                payload.update(changes)
                candidate = self._with_duplicate(ImportCandidate.model_validate(payload))
                items.append(item.model_copy(update={"candidate": candidate}))
            if not found:
                raise ImportBatchNotFoundError(f"Import candidate not found: {candidate_id}")
            return self.batches.write(batch.model_copy(update={"items": items}))

    def commit(self, batch_id: str, *, background: bool = True) -> ImportBatch:
        with self._lock:
            batch = self.batches.get(batch_id)
            if batch.status not in {"preview", "failed", "interrupted"}:
                return batch
            items = [
                item.model_copy(
                    update={
                        "status": "queued" if item.candidate.selected else "skipped",
                        "operation": "Waiting to import"
                        if item.candidate.selected
                        else "Not selected",
                        "error": None,
                    }
                )
                for item in batch.items
            ]
            batch = self.batches.write(
                batch.model_copy(update={"status": "queued", "items": items, "error": None})
            )
            if background:
                self._futures[batch_id] = self.executor.submit(self._process_batch, batch_id)
            else:
                self._process_batch(batch_id)
            return self.batches.get(batch_id)

    def retry(
        self, batch_id: str, *, candidate_id: str | None = None, background: bool = True
    ) -> ImportBatch:
        with self._lock:
            batch = self.batches.get(batch_id)
            items: list[ImportBatchItem] = []
            matched = candidate_id is None
            for item in batch.items:
                if candidate_id is not None and item.candidate.id != candidate_id:
                    items.append(item)
                    continue
                matched = True
                if item.status not in {"failed", "interrupted", "cancelled"}:
                    items.append(item)
                    continue
                items.append(
                    item.model_copy(
                        update={
                            "status": "queued",
                            "operation": "Queued for retry",
                            "error": None,
                            "retryable": False,
                            "retry_count": item.retry_count + 1,
                        }
                    )
                )
            if not matched:
                raise ImportBatchNotFoundError(f"Import candidate not found: {candidate_id}")
            batch = self.batches.write(
                batch.model_copy(update={"status": "queued", "items": items})
            )
            if background:
                self._futures[batch_id] = self.executor.submit(self._process_batch, batch_id)
            else:
                self._process_batch(batch_id)
            return self.batches.get(batch_id)

    def cancel(self, batch_id: str, *, candidate_id: str | None = None) -> ImportBatch:
        with self._lock:
            batch = self.batches.get(batch_id)
            items: list[ImportBatchItem] = []
            matched = candidate_id is None
            for item in batch.items:
                if candidate_id is not None and item.candidate.id != candidate_id:
                    items.append(item)
                    continue
                matched = True
                if item.status in {"preview", "queued", "interrupted", "failed"}:
                    items.append(
                        item.model_copy(
                            update={
                                "status": "cancelled",
                                "operation": "Cancelled",
                                "retryable": True,
                            }
                        )
                    )
                else:
                    items.append(item)
            if not matched:
                raise ImportBatchNotFoundError(f"Import candidate not found: {candidate_id}")
            status = (
                "cancelled" if all(item.status == "cancelled" for item in items) else batch.status
            )
            return self.batches.write(batch.model_copy(update={"status": status, "items": items}))

    def wait(self, batch_id: str, *, timeout: float = 30) -> ImportBatch:
        future = self._futures.get(batch_id)
        if future is not None:
            future.result(timeout=timeout)
        return self.batches.get(batch_id)

    def recover_interrupted(self) -> None:
        for batch in self.batches.list():
            changed = False
            items: list[ImportBatchItem] = []
            for item in batch.items:
                if item.status in {
                    "queued",
                    "copying",
                    "registered",
                    "enriching",
                    "extracting",
                    "indexing",
                }:
                    changed = True
                    items.append(
                        item.model_copy(
                            update={
                                "status": "interrupted",
                                "operation": "Interrupted by application restart",
                                "retryable": True,
                            }
                        )
                    )
                else:
                    items.append(item)
            if changed or batch.status in {"queued", "processing"}:
                self.batches.write(
                    batch.model_copy(update={"status": "interrupted", "items": items})
                )

    def _process_batch(self, batch_id: str) -> None:
        with self._lock:
            batch = self.batches.get(batch_id)
            batch = self.batches.write(batch.model_copy(update={"status": "processing"}))
        self._preserve_bibliography_inputs(batch)
        for item in list(self.batches.get(batch_id).items):
            if item.status != "queued":
                continue
            self._process_item(batch_id, item.candidate.id)
        with self._lock:
            batch = self.batches.get(batch_id)
            active = [item for item in batch.items if item.candidate.selected]
            if any(item.status in {"failed", "interrupted"} for item in active):
                status = (
                    "completed_with_warnings"
                    if any(
                        item.status in {"completed", "completed_with_warnings"} for item in active
                    )
                    else "failed"
                )
            elif any(item.status == "completed_with_warnings" for item in active):
                status = "completed_with_warnings"
            elif active and all(
                item.status in {"completed", "skipped", "cancelled"} for item in active
            ):
                status = "completed"
            else:
                status = "cancelled"
            try:
                if any(item.status in {"completed", "completed_with_warnings"} for item in active):
                    self.index.rebuild()
            except Exception as exc:
                status = "completed_with_warnings"
                batch = batch.model_copy(
                    update={"warnings": [*batch.warnings, self._safe_error(exc)]}
                )
            self.batches.write(batch.model_copy(update={"status": status}))
            shutil.rmtree(self.staging / batch_id, ignore_errors=True)

    def _process_item(self, batch_id: str, candidate_id: str) -> None:
        try:
            item = self._get_item(batch_id, candidate_id)
            candidate = item.candidate
            if item.source_id:
                try:
                    source = self.sources.get(item.source_id)
                except SourceNotFoundError:
                    source = self._register_candidate(batch_id, candidate)
                document = self.documents.find_by_source_id(source.id)
                if document is None and source.local is not None:
                    document = DocumentExtractor(self.workspace).extract(source.id)
                self._finish_item(batch_id, candidate_id, source, document)
                return
            if candidate.duplicate and candidate.duplicate_action == "skip":
                self._replace_item(
                    batch_id,
                    candidate_id,
                    status="skipped",
                    operation=f"Skipped duplicate of {candidate.duplicate.source_id}",
                    source_id=candidate.duplicate.source_id,
                )
                return
            if candidate.duplicate and candidate.duplicate_action == "merge":
                self._replace_item(
                    batch_id, candidate_id, status="registered", operation="Merging metadata"
                )
                source = self._merge_candidate(candidate)
                self._finish_item(
                    batch_id, candidate_id, source, self.documents.find_by_source_id(source.id)
                )
                return

            self._replace_item(
                batch_id, candidate_id, status="copying", operation="Copying managed source"
            )
            if candidate.remote_pdf_url and candidate.download_pdf and not candidate.staged_path:
                data, content_type = self.fetcher(
                    candidate.remote_pdf_url, self.limits.max_remote_bytes
                )
                if content_type != "application/pdf" and not data.startswith(b"%PDF"):
                    raise ImportRemoteError("The advertised open attachment was not a PDF.")
                name = sanitize_upload_name(f"{candidate.title or candidate.id}.pdf")
                staged, size, digest = self._stage_stream(batch_id, name, _BytesReader(data))
                candidate = candidate.model_copy(
                    update={
                        "staged_path": self.paths.relative(staged),
                        "upload_name": name,
                        "size_bytes": size,
                        "file_sha256": digest,
                        "attachment_available": True,
                    }
                )
                self._replace_candidate(batch_id, candidate)
            self._replace_item(
                batch_id,
                candidate_id,
                status="registered",
                operation="Registering canonical source",
            )
            source = self._register_candidate(batch_id, candidate)
            self._replace_item(
                batch_id,
                candidate_id,
                status="extracting",
                operation="Extracting text" if source.local is not None else "Metadata-only source",
                source_id=source.id,
            )
            document = None
            warnings = list(candidate.warnings)
            if source.local is not None and Path(source.local.path).suffix.lower() in {
                ".pdf",
                ".md",
                ".markdown",
                ".txt",
                ".text",
                ".html",
                ".htm",
            }:
                try:
                    document = DocumentExtractor(self.workspace).extract(source.id)
                    warnings.extend(document.warnings)
                except DocumentError as exc:
                    warnings.append(self._safe_error(exc))
            self._replace_item(
                batch_id,
                candidate_id,
                status="indexing",
                operation="Queued for index refresh",
                source_id=source.id,
                document_id=document.id if document else None,
                warnings=warnings,
            )
            self._finish_item(batch_id, candidate_id, source, document, warnings=warnings)
        except Exception as exc:
            self._replace_item(
                batch_id,
                candidate_id,
                status="failed",
                operation="Import failed",
                error=self._safe_error(exc),
                retryable=True,
            )

    def _finish_item(
        self,
        batch_id: str,
        candidate_id: str,
        source: Source,
        document: Any,
        *,
        warnings: list[str] | None = None,
    ) -> None:
        values = warnings or []
        self._replace_item(
            batch_id,
            candidate_id,
            status="completed_with_warnings" if values else "completed",
            operation="Import completed",
            source_id=source.id,
            document_id=document.id if document else None,
            warnings=values,
            retryable=False,
            error=None,
        )

    def _register_candidate(self, batch_id: str, candidate: ImportCandidate) -> Source:
        target: str
        managed_path: Path | None = None
        if candidate.staged_path:
            staged = self.paths.resolve(candidate.staged_path, must_exist=True)
            managed_path = self._promote_file(
                staged,
                digest=candidate.file_sha256 or _sha256_path(staged),
                filename=candidate.upload_name or staged.name,
            )
            target = str(managed_path)
        elif candidate.url:
            target = candidate.url
        elif candidate.doi:
            target = f"https://doi.org/{candidate.doi}"
        elif candidate.arxiv_id:
            target = f"https://arxiv.org/abs/{candidate.arxiv_id}"
        else:
            metadata_path = self.workspace / "sources" / "metadata" / f"{candidate.id}.json"
            metadata_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(
                metadata_path,
                json.dumps(candidate.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
            )
            target = str(metadata_path)
        digest = hashlib.sha256(f"{batch_id}:{candidate.id}".encode()).hexdigest()[:12]
        source_id = f"src-{digest}"
        duplicate_of = candidate.duplicate.source_id if candidate.duplicate else None
        provenance = {
            "import": {
                "batch_id": batch_id,
                "candidate_id": candidate.id,
                "input_name": candidate.upload_name,
                "size_bytes": candidate.size_bytes,
                "sha256": candidate.file_sha256,
            },
            "original": candidate.raw_metadata,
        }
        source = self.sources.add(
            target,
            source_id=source_id,
            source_type=candidate.source_type,
            title=candidate.title,
            tags=candidate.tags,
            abstract=candidate.abstract,
            authors=candidate.authors,
            external_id=(
                f"doi:{candidate.doi}"
                if candidate.doi
                else f"arxiv:{candidate.arxiv_id}"
                if candidate.arxiv_id
                else None
            ),
            doi=candidate.doi,
            arxiv_id=candidate.arxiv_id,
            citation_key=candidate.citation_key,
            venue=candidate.venue,
            year=candidate.year,
            keywords=candidate.keywords,
            pdf_url=candidate.remote_pdf_url,
            raw_metadata=provenance,
            import_batch_id=batch_id,
            file_sha256=candidate.file_sha256,
            duplicate_of=duplicate_of,
        )
        if candidate.project_id:
            project = self.projects.get(candidate.project_id)
            if source.id not in project.sources:
                self.projects.update(project.id, sources=[*project.sources, source.id])
        registry = self.workspace / ".researchinfra" / "sources.yaml"
        self.audit.record(
            object_type="import_source",
            object_id=source.id,
            relative_path=self.paths.relative(registry),
            old_hash=None,
            new_hash=source.file_sha256,
            operation="import_register",
        )
        if managed_path:
            self.audit.record(
                object_type="import_file",
                object_id=source.id,
                relative_path=self.paths.relative(managed_path),
                old_hash=None,
                new_hash=candidate.file_sha256,
                operation="atomic_promote",
            )
        return source

    def _merge_candidate(self, candidate: ImportCandidate) -> Source:
        if not candidate.duplicate:
            raise ImportServiceError("A metadata merge requires a selected duplicate.")
        source = self.sources.get(candidate.duplicate.source_id)
        payload = source.model_dump()
        candidate_values: dict[str, Any] = {
            "title": candidate.title,
            "authors": candidate.authors,
            "year": candidate.year,
            "venue": candidate.venue,
            "doi": candidate.doi,
            "arxiv_id": candidate.arxiv_id,
            "citation_key": candidate.citation_key,
            "abstract": candidate.abstract,
            "keywords": candidate.keywords,
            "url": candidate.url,
        }
        for field, value in candidate_values.items():
            if field == "url" or value in (None, "", []):
                continue
            if not payload.get(field) or field in candidate.replace_fields:
                payload[field] = value
        payload["tags"] = list(dict.fromkeys([*source.tags, *candidate.tags]))
        raw = dict(source.raw_metadata)
        provenance = raw.get("import_provenance", [])
        if not isinstance(provenance, list):
            provenance = [provenance]
        provenance.append({"candidate_id": candidate.id, "metadata": candidate.raw_metadata})
        raw["import_provenance"] = provenance
        payload["raw_metadata"] = raw
        return self.sources.update(Source.model_validate(payload))

    def _preserve_bibliography_inputs(self, batch: ImportBatch) -> None:
        managed = list(batch.managed_inputs)
        for record in batch.input_files:
            if not record.get("preserve") or not record.get("staged_path"):
                continue
            try:
                staged = self.paths.resolve(str(record["staged_path"]), must_exist=True)
                promoted = self._promote_file(
                    staged,
                    digest=str(record.get("sha256") or _sha256_path(staged)),
                    filename=str(record.get("name") or staged.name),
                )
                relative = self.paths.relative(promoted)
                if relative not in managed:
                    managed.append(relative)
            except FileNotFoundError:
                continue
        if managed != batch.managed_inputs:
            self.batches.write(batch.model_copy(update={"managed_inputs": managed}))

    def _promote_file(self, staged: Path, *, digest: str, filename: str) -> Path:
        safe_name = sanitize_upload_name(filename)
        destination_dir = self.workspace / "sources" / "files" / digest[:2]
        destination_dir.mkdir(parents=True, exist_ok=True)
        existing = next(destination_dir.glob(f"{digest[:16]}-*"), None)
        if existing and existing.is_file() and _sha256_path(existing) == digest:
            staged.unlink(missing_ok=True)
            return existing
        destination = destination_dir / f"{digest[:16]}-{safe_name}"
        if destination.exists() and _sha256_path(destination) != digest:
            destination = destination_dir / f"{digest}-{safe_name}"
        if destination.exists():
            staged.unlink(missing_ok=True)
            return destination
        os.replace(staged, destination)
        os.chmod(destination, 0o644)
        return destination

    def _stage_stream(
        self, batch_id: str, filename: str, stream: BinaryIO
    ) -> tuple[Path, int, str]:
        directory = self.staging / batch_id
        directory.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            dir=directory, prefix=".upload-", suffix=".part"
        )
        digest = hashlib.sha256()
        total = 0
        try:
            with os.fdopen(descriptor, "wb") as handle:
                while True:
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > self.limits.max_file_bytes:
                        raise ImportLimitError(
                            f"{sanitize_upload_name(filename)} exceeds the "
                            f"{self.limits.max_file_bytes // (1024 * 1024)} MiB file limit."
                        )
                    digest.update(chunk)
                    handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            final = directory / f"{uuid.uuid4().hex}-{sanitize_upload_name(filename)}"
            os.replace(temporary_name, final)
            return final, total, digest.hexdigest()
        except Exception:
            Path(temporary_name).unlink(missing_ok=True)
            raise

    def _candidate_from_file(
        self,
        batch_id: str,
        *,
        staged: Path,
        safe_name: str,
        size: int,
        digest: str,
        index: int,
    ) -> ImportCandidate:
        suffix = staged.suffix.lower()
        title = Path(safe_name).stem.replace("_", " ").replace("-", " ").strip()
        authors: list[str] = []
        warnings: list[str] = []
        if suffix == ".pdf":
            try:
                metadata = PdfReader(staged).metadata
                if metadata:
                    title = str(metadata.title or title)
                    authors = [str(metadata.author)] if metadata.author else []
            except Exception:
                warnings.append(
                    "PDF metadata could not be read; the filename is used as its title."
                )
        source_type = "paper" if suffix == ".pdf" else "note"
        return ImportCandidate(
            id=self._candidate_id(batch_id, index, safe_name),
            title=title or "Untitled import",
            authors=authors,
            source_type=source_type,
            attachment_available=True,
            staged_path=self.paths.relative(staged),
            upload_name=safe_name,
            size_bytes=size,
            file_sha256=digest,
            warnings=warnings,
            raw_metadata={"format": suffix.lstrip("."), "upload_name": safe_name},
        )

    def _candidate_from_metadata(
        self, batch_id: str, raw: dict[str, Any], index: int
    ) -> ImportCandidate:
        doi = normalize_doi(_string(raw.get("doi")))
        arxiv_id = normalize_arxiv_id(_string(raw.get("arxiv_id")))
        warnings = list(raw.get("warnings", []))
        if not raw.get("title"):
            warnings.append("Title is missing and should be corrected before import.")
        return ImportCandidate(
            id=self._candidate_id(batch_id, index, _string(raw.get("title")) or str(index)),
            title=_string(raw.get("title")),
            authors=[str(value) for value in raw.get("authors", []) if str(value).strip()],
            year=_integer(raw.get("year")),
            venue=_string(raw.get("venue")),
            source_type="paper",
            doi=doi,
            arxiv_id=arxiv_id,
            url=_string(raw.get("url")),
            abstract=_string(raw.get("abstract")),
            keywords=[str(value) for value in raw.get("keywords", []) if str(value).strip()],
            tags=[str(value) for value in raw.get("tags", []) if str(value).strip()],
            citation_key=_string(raw.get("citation_key")),
            remote_pdf_url=_string(raw.get("remote_pdf_url")),
            attachment_available=bool(raw.get("remote_pdf_url") or raw.get("attachment")),
            upload_name=_string(raw.get("attachment")),
            raw_metadata={
                "format": raw.get("format", "bibliography"),
                "original": redact_external_paths(raw.get("raw", raw)),
            },
            warnings=warnings,
        )

    def _with_duplicate(self, candidate: ImportCandidate) -> ImportCandidate:
        match = self.detector.match(candidate)
        if match is not None and candidate.duplicate is not None:
            action = candidate.duplicate_action
        else:
            action = "skip" if match and match.confidence == "high" else "distinct"
        return candidate.model_copy(update={"duplicate": match, "duplicate_action": action})

    @staticmethod
    def _new_batch(input_type: ImportInputType, descriptor: str) -> ImportBatch:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        return ImportBatch(
            id=f"import-{timestamp}-{uuid.uuid4().hex[:8]}",
            input_type=input_type,
            source_descriptor=descriptor[:200],
        )

    @staticmethod
    def _candidate_id(batch_id: str, index: int, value: str) -> str:
        digest = hashlib.sha256(f"{batch_id}:{index}:{value}".encode()).hexdigest()[:12]
        return f"candidate-{digest}"

    def _get_item(self, batch_id: str, candidate_id: str) -> ImportBatchItem:
        batch = self.batches.get(batch_id)
        item = next((item for item in batch.items if item.candidate.id == candidate_id), None)
        if item is None:
            raise ImportBatchNotFoundError(f"Import candidate not found: {candidate_id}")
        return item

    def _replace_candidate(self, batch_id: str, candidate: ImportCandidate) -> None:
        with self._lock:
            batch = self.batches.get(batch_id)
            items = [
                item.model_copy(update={"candidate": candidate})
                if item.candidate.id == candidate.id
                else item
                for item in batch.items
            ]
            self.batches.write(batch.model_copy(update={"items": items}))

    def _replace_item(self, batch_id: str, candidate_id: str, **changes: Any) -> None:
        with self._lock:
            batch = self.batches.get(batch_id)
            items = [
                item.model_copy(update=changes) if item.candidate.id == candidate_id else item
                for item in batch.items
            ]
            self.batches.write(batch.model_copy(update={"items": items}))

    def _safe_error(self, exc: Exception) -> str:
        message = str(exc).replace(str(self.workspace), "<workspace>")
        return redact_sensitive_text(message).splitlines()[0][:400]


def parse_bibliography(content: str, *, filename: str) -> list[dict[str, Any]]:
    suffix = Path(filename).suffix.lower()
    if suffix == ".bib":
        return parse_bibtex(content)
    if suffix == ".ris":
        return parse_ris(content)
    if suffix == ".json":
        return parse_csl_or_zotero_json(content)
    raise ImportParseError(f"Unsupported bibliography format: {suffix or '(none)'}")


def parse_bibtex(content: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    cursor = 0
    while True:
        match = re.search(r"@([A-Za-z]+)\s*([\{(])", content[cursor:])
        if not match:
            break
        start = cursor + match.end()
        opener = match.group(2)
        closer = "}" if opener == "{" else ")"
        depth = 1
        quote_open = False
        index = start
        while index < len(content) and depth:
            char = content[index]
            if char == '"' and (index == 0 or content[index - 1] != "\\"):
                quote_open = not quote_open
            elif not quote_open:
                if char == opener:
                    depth += 1
                elif char == closer:
                    depth -= 1
            index += 1
        if depth:
            raise ImportParseError("Malformed BibTeX: an entry is not closed.")
        body = content[start : index - 1].strip()
        parts = _split_top_level(body)
        if not parts or not parts[0].strip():
            raise ImportParseError("Malformed BibTeX: an entry is missing its citation key.")
        citation_key = parts[0].strip()
        fields: dict[str, str] = {}
        for part in parts[1:]:
            if not part.strip():
                continue
            if "=" not in part:
                raise ImportParseError(f"Malformed BibTeX field in {citation_key}.")
            key, value = part.split("=", 1)
            fields[key.strip().lower()] = _unwrap_bibliography_value(value)
        authors = [
            value.strip()
            for value in re.split(r"\s+and\s+", fields.get("author", ""))
            if value.strip()
        ]
        keywords = [
            value.strip()
            for value in re.split(r"[,;]", fields.get("keywords", ""))
            if value.strip()
        ]
        entries.append(
            {
                "format": "bibtex",
                "title": fields.get("title"),
                "authors": authors,
                "year": _integer(fields.get("year")),
                "venue": fields.get("journal")
                or fields.get("booktitle")
                or fields.get("publisher"),
                "doi": fields.get("doi"),
                "arxiv_id": fields.get("eprint")
                if fields.get("archiveprefix", "").lower() == "arxiv"
                else None,
                "url": fields.get("url"),
                "abstract": fields.get("abstract"),
                "keywords": keywords,
                "citation_key": citation_key,
                "attachment": _attachment_basename(fields.get("file")),
                "raw": {"entry_type": match.group(1).lower(), "fields": fields},
            }
        )
        cursor = index
    if not entries:
        raise ImportParseError("No valid BibTeX entries were found.")
    return entries


def parse_ris(content: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    current: dict[str, list[str]] = {}
    for line in content.splitlines():
        match = re.match(r"^([A-Z0-9]{2})\s*-\s?(.*)$", line.strip())
        if not match:
            if line.strip():
                raise ImportParseError("Malformed RIS: expected a two-letter field tag.")
            continue
        tag, value = match.groups()
        if tag == "TY" and current:
            raise ImportParseError("Malformed RIS: a record started before the previous ER tag.")
        current.setdefault(tag, []).append(value.strip())
        if tag == "ER":
            entries.append(_ris_record(current))
            current = {}
    if current:
        raise ImportParseError("Malformed RIS: the final record is missing ER.")
    if not entries:
        raise ImportParseError("No valid RIS records were found.")
    return entries


def _ris_record(fields: dict[str, list[str]]) -> dict[str, Any]:
    def first(*keys: str) -> str | None:
        return next((fields[key][0] for key in keys if fields.get(key)), None)

    date = first("PY", "Y1", "DA")
    year_match = re.search(r"\d{4}", date or "")
    return {
        "format": "ris",
        "title": first("TI", "T1", "CT"),
        "authors": [*fields.get("AU", []), *fields.get("A1", [])],
        "year": int(year_match.group()) if year_match else None,
        "venue": first("JO", "JF", "T2", "PB"),
        "doi": first("DO"),
        "url": first("UR", "L1"),
        "abstract": first("AB", "N2"),
        "keywords": fields.get("KW", []),
        "citation_key": first("ID"),
        "attachment": _attachment_basename(first("L1", "L2")),
        "raw": fields,
    }


def parse_csl_or_zotero_json(content: str) -> list[dict[str, Any]]:
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ImportParseError("Malformed bibliography JSON.") from exc
    records = payload.get("items", []) if isinstance(payload, dict) else payload
    if not isinstance(records, list) or not records:
        raise ImportParseError("No CSL or Zotero JSON records were found.")
    parsed: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            raise ImportParseError("Bibliography JSON entries must be objects.")
        creators = record.get("author") or record.get("creators") or []
        authors: list[str] = []
        for creator in creators if isinstance(creators, list) else []:
            if not isinstance(creator, dict):
                continue
            literal = creator.get("literal") or creator.get("name")
            if literal:
                authors.append(str(literal))
            else:
                name = " ".join(
                    str(value).strip()
                    for value in (
                        creator.get("firstName") or creator.get("given"),
                        creator.get("lastName") or creator.get("family"),
                    )
                    if value
                )
                if name:
                    authors.append(name)
        issued = record.get("issued")
        year = None
        if isinstance(issued, dict):
            parts = issued.get("date-parts", [])
            if parts and isinstance(parts[0], list) and parts[0]:
                year = _integer(parts[0][0])
        year = year or _integer(record.get("year")) or _integer(str(record.get("date", ""))[:4])
        tags = record.get("tags", [])
        tag_values = (
            [str(tag.get("tag")) if isinstance(tag, dict) else str(tag) for tag in tags if tag]
            if isinstance(tags, list)
            else []
        )
        attachments = record.get("attachments", [])
        attachment = None
        if isinstance(attachments, list):
            attachment = next(
                (
                    _attachment_basename(str(item.get("path") or item.get("filename") or ""))
                    for item in attachments
                    if isinstance(item, dict) and (item.get("path") or item.get("filename"))
                ),
                None,
            )
        parsed.append(
            {
                "format": "zotero-json" if "creators" in record else "csl-json",
                "title": record.get("title"),
                "authors": authors,
                "year": year,
                "venue": record.get("container-title")
                or record.get("publicationTitle")
                or record.get("publisher"),
                "doi": record.get("DOI") or record.get("doi"),
                "arxiv_id": record.get("arxiv") or record.get("arXiv"),
                "url": record.get("URL") or record.get("url"),
                "abstract": record.get("abstract") or record.get("abstractNote"),
                "keywords": record.get("keyword", [])
                if isinstance(record.get("keyword"), list)
                else [],
                "tags": tag_values,
                "citation_key": record.get("citation-key")
                or record.get("citationKey")
                or record.get("key"),
                "attachment": attachment,
                "raw": record,
            }
        )
    return parsed


def parse_arxiv_metadata(content: str) -> list[dict[str, Any]]:
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise ImportRemoteError("The arXiv metadata response was malformed.") from exc
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    records: list[dict[str, Any]] = []
    for entry in root.findall("atom:entry", ns):
        identifier = normalize_arxiv_id(_xml_text(entry.find("atom:id", ns)))
        links = entry.findall("atom:link", ns)
        pdf = next((link.get("href") for link in links if link.get("title") == "pdf"), None)
        published = _xml_text(entry.find("atom:published", ns))
        records.append(
            {
                "format": "arxiv",
                "title": _collapse(_xml_text(entry.find("atom:title", ns))),
                "authors": [
                    _collapse(_xml_text(author.find("atom:name", ns)))
                    for author in entry.findall("atom:author", ns)
                    if _xml_text(author.find("atom:name", ns))
                ],
                "year": _integer((published or "")[:4]),
                "arxiv_id": identifier,
                "url": f"https://arxiv.org/abs/{identifier}" if identifier else None,
                "abstract": _collapse(_xml_text(entry.find("atom:summary", ns))),
                "remote_pdf_url": pdf
                or (f"https://arxiv.org/pdf/{identifier}" if identifier else None),
                "raw": {"published": published},
            }
        )
    return records


def parse_crossref_metadata(payload: dict[str, Any]) -> dict[str, Any]:
    message = payload.get("message", payload)
    if not isinstance(message, dict):
        raise ImportRemoteError("The DOI metadata response was malformed.")
    authors = [
        " ".join(
            str(value).strip() for value in (author.get("given"), author.get("family")) if value
        )
        for author in message.get("author", [])
        if isinstance(author, dict)
    ]
    date_parts = (message.get("published") or message.get("issued") or {}).get("date-parts", [])
    year = _integer(date_parts[0][0]) if date_parts and date_parts[0] else None
    links = message.get("link", [])
    pdf = next(
        (
            link.get("URL")
            for link in links
            if isinstance(link, dict) and link.get("content-type") == "application/pdf"
        ),
        None,
    )
    title = message.get("title", [])
    container = message.get("container-title", [])
    return {
        "format": "crossref",
        "title": title[0] if isinstance(title, list) and title else title,
        "authors": [author for author in authors if author],
        "year": year,
        "venue": container[0] if isinstance(container, list) and container else container,
        "doi": message.get("DOI"),
        "url": message.get("URL")
        or (f"https://doi.org/{message.get('DOI')}" if message.get("DOI") else None),
        "abstract": message.get("abstract"),
        "keywords": message.get("subject", []),
        "remote_pdf_url": pdf,
        "raw": message,
    }


class _BytesReader:
    def __init__(self, value: bytes) -> None:
        self.value = value
        self.offset = 0

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            size = len(self.value) - self.offset
        chunk = self.value[self.offset : self.offset + size]
        self.offset += len(chunk)
        return chunk


def _split_top_level(value: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    quoted = False
    for index, char in enumerate(value):
        if char == '"' and (index == 0 or value[index - 1] != "\\"):
            quoted = not quoted
        elif not quoted and char in "{(":
            depth += 1
        elif not quoted and char in "})":
            depth = max(0, depth - 1)
        if char == "," and not quoted and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return parts


def _unwrap_bibliography_value(value: str) -> str:
    clean = value.strip().rstrip(",").strip()
    while len(clean) >= 2 and ((clean[0], clean[-1]) in {("{", "}"), ('"', '"')}):
        clean = clean[1:-1].strip()
    return _collapse(clean.replace("\\&", "&").replace("{", "").replace("}", "")) or ""


def _attachment_basename(value: str | None) -> str | None:
    if not value:
        return None
    candidate = value.split(";", 1)[0].split(":", 1)[0]
    return sanitize_upload_name(candidate) if candidate else None


def _author_keys(values: list[str]) -> set[str]:
    keys: set[str] = set()
    for value in values:
        parts = normalize_title(value).split()
        if parts:
            keys.add(parts[-1])
    return keys


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _string(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _integer(value: Any) -> int | None:
    if value is None:
        return None
    match = re.search(r"\d{4}", str(value))
    return int(match.group()) if match else None


def _collapse(value: str | None) -> str | None:
    return " ".join(value.split()) if value else None


def _xml_text(element: ET.Element | None) -> str | None:
    return element.text.strip() if element is not None and element.text else None
