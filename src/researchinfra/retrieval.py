"""Disposable lexical/semantic retrieval and grounded research workflows."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
from array import array
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from researchinfra.application.evidence import ClaimStore, EvidenceStore
from researchinfra.application.storage import SafeWorkspacePaths
from researchinfra.documents import DocumentStore
from researchinfra.indexing import WorkspaceIndex
from researchinfra.model_registry import ModelRegistry, ModelRegistryError
from researchinfra.models.adapters import provider_class, redact_sensitive_text
from researchinfra.models.base import ModelProviderConfigurationError, ModelProviderResult
from researchinfra.models.dispatcher import ModelDispatcher
from researchinfra.schemas import (
    AssistantCitation,
    CandidateClaim,
    EvidenceSuggestion,
    GroundedAssistantAnswer,
    LiteratureComparison,
    LiteratureComparisonCell,
    ModelProviderConfig,
    NumericConsistencyResult,
    RetrievalHit,
    RetrievalMode,
    RetrievalUnit,
)
from researchinfra.sources import SourceRegistry
from researchinfra.workflows import ProjectService
from researchinfra.workspace import require_workspace
from researchinfra.workspace_files import content_hash, read_yaml_mapping, write_yaml


class RetrievalError(RuntimeError):
    """Base error for derived retrieval operations."""


class SemanticUnavailableError(RetrievalError):
    """Raised when a requested provider capability is unavailable."""


class GroundingError(RetrievalError):
    """Raised when generated output violates the workspace grounding contract."""


class EmbeddingProvider(Protocol):
    """Minimal provider contract used by the disposable semantic index."""

    provider_id: str
    model: str

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one finite, fixed-dimensional vector per input string."""


class ChatProvider(Protocol):
    """Subset of the existing model provider contract needed for structured output."""

    provider_id: str

    def complete(self, prompt: str, **kwargs: Any) -> ModelProviderResult:
        """Return a structured completion."""


class DeterministicEmbeddingProvider:
    """Deterministic hashing embedder used only by automated tests and dogfooding."""

    provider_id = "deterministic-test-provider"
    model = "hashing-v1"

    def __init__(self, dimensions: int = 96) -> None:
        self.dimensions = dimensions

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vector = [0.0] * self.dimensions
            for token in _terms(text):
                digest = hashlib.sha256(token.encode("utf-8")).digest()
                index = int.from_bytes(digest[:4], "big") % self.dimensions
                vector[index] += -1.0 if digest[4] & 1 else 1.0
            norm = math.sqrt(sum(value * value for value in vector)) or 1.0
            vectors.append([value / norm for value in vector])
        return vectors


class DeterministicChatProvider:
    """Explicit test-only structured provider; never selected without an opt-in env flag."""

    provider_id = "deterministic-test-provider"

    def complete(self, prompt: str, **kwargs: Any) -> ModelProviderResult:
        if "CANDIDATE_CLAIMS" in prompt:
            draft = prompt.split("DRAFT_TEXT\n", 1)[-1]
            sentence = next(
                (item.strip() for item in re.split(r"(?<=[.!?])\s+", draft) if item.strip()),
                draft.strip(),
            )
            payload: Any = {
                "candidates": [
                    {
                        "original_text": sentence,
                        "candidate_text": sentence,
                        "claim_type": _claim_type(sentence),
                    }
                ]
                if sentence
                else []
            }
        else:
            identifiers = re.findall(r'"unit_id"\s*:\s*"([^"]+)"', prompt)
            payload = {
                "answer": "The retrieved workspace evidence directly addresses the question.",
                "cited_evidence_ids": identifiers[:2],
                "uncertainty": "Review the cited excerpts before making a support decision.",
                "insufficient_evidence": not bool(identifiers),
            }
        return ModelProviderResult(text=json.dumps(payload), raw={"test_only": True})


class OpenAICompatibleEmbeddingProvider:
    """Embedding client for OpenAI-compatible ``/embeddings`` endpoints."""

    def __init__(self, config: ModelProviderConfig) -> None:
        self.config = config
        self.provider_id = config.id
        configured_model = config.parameters.get("embedding_model")
        self.model = str(
            os.environ.get("OPENAI_EMBEDDING_MODEL") or configured_model or "text-embedding-3-small"
        )
        self.base_url = str(
            os.environ.get("OPENAI_BASE_URL") or config.base_url or "https://api.openai.com/v1"
        ).rstrip("/")
        self.timeout = float(config.parameters.get("timeout", 60))
        configured_dimensions = config.parameters.get("embedding_dimensions")
        self.dimensions = int(configured_dimensions) if configured_dimensions else None
        self.last_usage: dict[str, int | float] = {}

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise SemanticUnavailableError(
                "OpenAI-compatible embeddings require OPENAI_API_KEY. "
                "The lexical index remains available."
            )
        payload = {"model": self.model, "input": list(texts)}
        if self.dimensions is not None:
            payload["dimensions"] = self.dimensions
        request = Request(
            f"{self.base_url}/embeddings",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        data = _request_json(request, timeout=self.timeout)
        usage = data.get("usage")
        if isinstance(usage, dict):
            self.last_usage = {
                str(key): value for key, value in usage.items() if isinstance(value, (int, float))
            }
        rows = data.get("data")
        if not isinstance(rows, list):
            raise RetrievalError("Embedding endpoint returned no data array.")
        ordered = sorted(
            (row for row in rows if isinstance(row, dict)),
            key=lambda row: int(row.get("index", 0)),
        )
        vectors = [row.get("embedding") for row in ordered]
        validated = _validate_vectors(vectors, expected=len(texts))
        _validate_configured_dimension(validated, self.dimensions)
        return validated


class OllamaEmbeddingProvider:
    """Local embedding client for Ollama's ``/api/embed`` endpoint."""

    def __init__(self, config: ModelProviderConfig) -> None:
        self.config = config
        self.provider_id = config.id
        configured_model = config.parameters.get("embedding_model")
        self.model = str(
            os.environ.get("OLLAMA_EMBEDDING_MODEL") or configured_model or config.model or ""
        )
        self.base_url = str(
            os.environ.get("OLLAMA_BASE_URL") or config.base_url or "http://127.0.0.1:11434"
        ).rstrip("/")
        self.timeout = float(config.parameters.get("timeout", 60))
        configured_dimensions = config.parameters.get("embedding_dimensions")
        self.dimensions = int(configured_dimensions) if configured_dimensions else None
        self.last_usage: dict[str, int | float] = {}

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not self.model:
            raise SemanticUnavailableError(
                "Ollama embeddings require an embedding model in provider configuration."
            )
        request = Request(
            f"{self.base_url}/api/embed",
            data=json.dumps({"model": self.model, "input": list(texts)}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        data = _request_json(request, timeout=self.timeout)
        self.last_usage = {
            str(key): value
            for key, value in data.items()
            if key.endswith("_duration") and isinstance(value, (int, float))
        }
        validated = _validate_vectors(data.get("embeddings"), expected=len(texts))
        _validate_configured_dimension(validated, self.dimensions)
        return validated


class ConfiguredAdapterEmbeddingProvider:
    """Expose any embedding-capable built-in adapter to the retrieval cache."""

    def __init__(self, config: ModelProviderConfig) -> None:
        self.config = config
        self.provider_id = config.id
        self.adapter = provider_class(config.provider)(config)
        status = self.adapter.status()  # type: ignore[attr-defined]
        configured_model = config.parameters.get("embedding_model")
        self.model = str(configured_model or status.get("model") or config.model or "")
        configured_dimensions = config.parameters.get("embedding_dimensions")
        self.dimensions = int(configured_dimensions) if configured_dimensions else None

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = self.adapter.embed(list(texts))
        validated = _validate_vectors(vectors, expected=len(texts))
        _validate_configured_dimension(validated, self.dimensions)
        return validated


def resolve_embedding_provider(workspace: str | Path) -> EmbeddingProvider | None:
    """Resolve an explicitly configured embedding provider without exposing credentials."""

    if os.environ.get("RESEARCHINFRA_TEST_EMBEDDINGS") == "deterministic":
        return DeterministicEmbeddingProvider()
    try:
        config = ModelRegistry(workspace).provider_for_execution(task="embedding")
    except ModelRegistryError as exc:
        raise SemanticUnavailableError(str(exc)) from exc
    if config is None:
        return None
    if config.provider == "openai-compatible":
        return OpenAICompatibleEmbeddingProvider(config)
    if config.provider == "ollama":
        return OllamaEmbeddingProvider(config)
    if config.provider in {"litellm", "openrouter", "vllm"}:
        return ConfiguredAdapterEmbeddingProvider(config)
    raise SemanticUnavailableError(
        f"Provider `{config.provider}` does not expose an embedding adapter. "
        "Keyword search remains available."
    )


def resolve_chat_provider(workspace: str | Path) -> ChatProvider | None:
    """Resolve the existing executable chat provider or an explicit deterministic test provider."""

    if os.environ.get("RESEARCHINFRA_TEST_CHAT") == "deterministic":
        return DeterministicChatProvider()
    return ModelDispatcher(workspace).provider_for_task("reasoning")


class RetrievalCorpus:
    """Build navigation-safe units directly from canonical workspace state."""

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = require_workspace(workspace)
        self.paths = SafeWorkspacePaths(self.workspace)
        self.sources = SourceRegistry(self.workspace)
        self.documents = DocumentStore(self.workspace)
        self.evidence = EvidenceStore(self.workspace)
        self.claims = ClaimStore(self.workspace)
        self.projects = ProjectService(self.workspace)

    def units(self) -> list[RetrievalUnit]:
        units: list[RetrievalUnit] = []
        projects = self.projects.list()
        source_projects: dict[str, list[str]] = {}
        claim_projects: dict[str, list[str]] = {}
        for project in projects:
            for source_id in project.sources:
                source_projects.setdefault(source_id, []).append(project.id)
            for claim_id in project.claims:
                claim_projects.setdefault(claim_id, []).append(project.id)

        for source in self.sources.list():
            content = "\n".join(
                item
                for item in [
                    source.title or "",
                    ", ".join(source.authors),
                    source.abstract or "",
                    source.venue or "",
                    source.doi or "",
                    source.arxiv_id or "",
                    source.citation_key or "",
                    " ".join(source.tags + source.keywords),
                ]
                if item
            )
            if content:
                units.append(
                    _unit(
                        unit_id=f"source:{source.id}",
                        object_id=source.id,
                        object_type="source",
                        title=source.title or source.id,
                        content=content,
                        relative_path=".researchinfra/sources.yaml",
                        project_ids=source_projects.get(source.id, []),
                        source_id=source.id,
                        authors=source.authors,
                        year=source.year,
                        tags=source.tags,
                    )
                )

        for document in self.documents.list():
            project_ids = source_projects.get(document.source_id, [])
            if document.chunks:
                for chunk in document.chunks:
                    units.append(
                        _unit(
                            unit_id=f"document:{document.id}:{chunk.id}",
                            object_id=document.id,
                            object_type="document_chunk",
                            title=document.title or document.id,
                            content=chunk.text,
                            relative_path=document.text_path,
                            project_ids=project_ids,
                            source_id=document.source_id,
                            document_id=document.id,
                            chunk_id=chunk.id,
                            start_char=chunk.start_char,
                            end_char=chunk.end_char,
                        )
                    )
            else:
                text = self.documents.read_text(document)
                if text.strip():
                    units.append(
                        _unit(
                            unit_id=f"document:{document.id}:body",
                            object_id=document.id,
                            object_type="document_chunk",
                            title=document.title or document.id,
                            content=text,
                            relative_path=document.text_path,
                            project_ids=project_ids,
                            source_id=document.source_id,
                            document_id=document.id,
                            start_char=0,
                            end_char=len(text),
                        )
                    )

        for evidence in self.evidence.list():
            units.append(
                _unit(
                    unit_id=f"evidence:{evidence.id}",
                    object_id=evidence.id,
                    object_type="evidence_span",
                    title=evidence.note or f"Evidence from {evidence.document_id}",
                    content="\n".join(
                        item for item in [evidence.quote, evidence.note or ""] if item
                    ),
                    relative_path=f"memory/evidence/{evidence.id}.yaml",
                    project_ids=evidence.project_ids,
                    source_id=evidence.source_id,
                    document_id=evidence.document_id,
                    chunk_id=evidence.chunk_id,
                    start_char=evidence.start_char,
                    end_char=evidence.end_char,
                    tags=evidence.tags,
                )
            )

        for kind, directory in (("reading", "readings"), ("paper", "papers"), ("idea", "ideas")):
            for path in sorted((self.workspace / "memory" / directory).rglob("*.yaml")):
                data = read_yaml_mapping(path)
                identifier = str(data.get("id") or path.stem)
                title = str(data.get("title") or data.get("name") or identifier)
                related_project_ids = [
                    project.id
                    for project in projects
                    if identifier
                    in getattr(project, directory if directory != "papers" else "papers")
                ]
                text = json.dumps(data, ensure_ascii=False, default=str)
                markdown = path.with_suffix(".md")
                if markdown.exists():
                    text += "\n" + markdown.read_text(encoding="utf-8")
                units.append(
                    _unit(
                        unit_id=f"{kind}:{identifier}",
                        object_id=identifier,
                        object_type=kind,
                        title=title,
                        content=text,
                        relative_path=self.paths.relative(path),
                        project_ids=related_project_ids,
                        source_id=str(data.get("source_id")) if data.get("source_id") else None,
                        tags=[str(item) for item in data.get("tags", [])],
                    )
                )

        for path in sorted((self.workspace / "memory").rglob("*")):
            if path.suffix.lower() not in {".md", ".tex"} or path.with_suffix(".yaml").exists():
                continue
            if "documents" in path.parts:
                # Managed document text is already represented by its exact chunks.
                continue
            text = path.read_text(encoding="utf-8")
            if not text.strip():
                continue
            relative_path = self.paths.relative(path)
            related_project_ids: list[str] = []
            if "readings" in path.parts:
                reading_id = path.parent.name
                related_project_ids = [
                    project.id for project in projects if reading_id in project.readings
                ]
            units.append(
                _unit(
                    unit_id=f"memory:{relative_path}",
                    object_id=path.stem,
                    object_type="reading_note" if "readings" in path.parts else "memory_note",
                    title=_text_title(text, path),
                    content=text,
                    relative_path=relative_path,
                    project_ids=related_project_ids,
                )
            )

        for project in projects:
            project_path = self.projects.path_for(project)
            project_content = "\n".join(
                item
                for item in [
                    project.title,
                    project.description or "",
                    project.thesis or "",
                    project.research_question or "",
                    project.motivation or "",
                    "\n".join(project.open_questions),
                    "\n".join(project.decisions),
                    "\n".join(project.risks),
                    "\n".join(project.next_actions),
                ]
                if item
            )
            units.append(
                _unit(
                    unit_id=f"project:{project.id}",
                    object_id=project.id,
                    object_type="project",
                    title=project.title,
                    content=project_content,
                    relative_path=self.paths.relative(project_path / "project.yaml"),
                    project_ids=[project.id],
                )
            )
            paper_dir = project_path / "paper"
            for path in sorted(
                {
                    *paper_dir.glob("**/*.md"),
                    *paper_dir.glob("**/*.markdown"),
                    *paper_dir.glob("**/*.tex"),
                }
            ):
                if set(path.relative_to(paper_dir).parts) & {
                    "builds",
                    "checks",
                    "patches",
                    "revisions",
                }:
                    continue
                text = path.read_text(encoding="utf-8")
                relative = self.paths.relative(path)
                for index, section in enumerate(_paper_sections(text, path), start=1):
                    section_id = (
                        "paper-section-"
                        + hashlib.sha256(
                            f"{relative}:{section['title']}:{index}".encode()
                        ).hexdigest()[:12]
                    )
                    units.append(
                        _unit(
                            unit_id=f"paper_section:{project.id}:{section_id}",
                            object_id=section_id,
                            object_type="paper_section",
                            title=section["title"],
                            content=section["content"],
                            relative_path=relative,
                            project_ids=[project.id],
                            start_char=section["start_char"],
                            end_char=section["end_char"],
                        )
                    )
            citations = read_yaml_mapping(paper_dir / "citations.yaml").get("citations", [])
            for citation in citations:
                if not isinstance(citation, dict) or not citation.get("key"):
                    continue
                contexts = "\n".join(
                    str(item.get("context") or "")
                    for item in citation.get("occurrences", [])
                    if isinstance(item, dict)
                )
                units.append(
                    _unit(
                        unit_id=f"citation:{project.id}:{citation['key']}",
                        object_id=str(citation["key"]),
                        object_type="citation_context",
                        title=str(citation.get("title") or citation["key"]),
                        content="\n".join(
                            filter(
                                None,
                                [
                                    str(citation.get("bibtex") or ""),
                                    contexts,
                                ],
                            )
                        ),
                        relative_path=self.paths.relative(paper_dir / "citations.yaml"),
                        project_ids=[project.id],
                        source_id=str(citation.get("source_id") or "") or None,
                    )
                )
            for path in sorted((project_path / "reviews").glob("review-*.yaml")):
                review = read_yaml_mapping(path)
                review_id = str(review.get("id") or path.stem)
                units.append(
                    _unit(
                        unit_id=f"review:{project.id}:{review_id}",
                        object_id=review_id,
                        object_type="review",
                        title=str(review.get("reviewer_label") or review_id),
                        content=str(review.get("overall_review") or ""),
                        relative_path=self.paths.relative(path),
                        project_ids=[project.id],
                    )
                )
                for concern in review.get("concerns", []):
                    if not isinstance(concern, dict) or not concern.get("id"):
                        continue
                    response = str(concern.get("response") or "")
                    units.append(
                        _unit(
                            unit_id=f"review_concern:{project.id}:{concern['id']}",
                            object_id=str(concern["id"]),
                            object_type="review_concern",
                            title=str(concern.get("text") or concern["id"])[:160],
                            content="\n".join(
                                filter(None, [str(concern.get("text") or ""), response])
                            ),
                            relative_path=self.paths.relative(path),
                            project_ids=[project.id],
                        )
                    )
            for path in sorted(
                (project_path / "submissions" / "snapshots").glob("*/snapshot.yaml")
            ):
                snapshot = read_yaml_mapping(path)
                snapshot_id = str(snapshot.get("id") or path.parent.name)
                units.append(
                    _unit(
                        unit_id=f"submission_snapshot:{project.id}:{snapshot_id}",
                        object_id=snapshot_id,
                        object_type="submission_snapshot",
                        title=f"{snapshot.get('phase', 'submission')} snapshot",
                        content=json.dumps(snapshot, ensure_ascii=False, default=str),
                        relative_path=self.paths.relative(path),
                        project_ids=[project.id],
                    )
                )
            for path in sorted(
                {
                    *project_path.glob("draft/*.md"),
                    *project_path.glob("draft/*.tex"),
                    *project_path.glob("experiments/**/*.yaml"),
                    *project_path.glob("tables/*.yaml"),
                    *project_path.glob("figures/*.yaml"),
                }
            ):
                try:
                    text = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                if not text.strip():
                    continue
                object_type = _path_object_type(path)
                units.append(
                    _unit(
                        unit_id=f"{object_type}:{project.id}:{self.paths.relative(path)}",
                        object_id=f"{object_type}:{path.stem}",
                        object_type=object_type,
                        title=_text_title(text, path),
                        content=text,
                        relative_path=self.paths.relative(path),
                        project_ids=[project.id],
                    )
                )

        for claim in self.claims.list():
            units.append(
                _unit(
                    unit_id=f"claim:{claim.id}",
                    object_id=claim.id,
                    object_type="claim",
                    title=claim.text[:160],
                    content="\n".join(
                        [
                            claim.text,
                            *claim.open_questions,
                            *[item.note or "" for item in claim.evidence],
                        ]
                    ),
                    relative_path=f"memory/claims/{claim.id}.yaml",
                    project_ids=claim_projects.get(claim.id, []),
                )
            )
        return sorted(units, key=lambda unit: unit.id)


class RetrievalIndex:
    """Rebuildable FTS5 and embedding store under ``.researchinfra/cache``."""

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = require_workspace(workspace)
        self.cache_dir = self.workspace / ".researchinfra" / "cache"
        self.path = self.cache_dir / "retrieval.sqlite3"
        self.corpus = RetrievalCorpus(self.workspace)

    def rebuild_lexical(self) -> dict[str, Any]:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        units = self.corpus.units()
        with sqlite3.connect(self.path) as connection:
            fts_enabled = self._ensure_schema(connection)
            connection.execute("BEGIN IMMEDIATE")
            if fts_enabled:
                connection.execute("DELETE FROM units_fts")
            connection.execute("DELETE FROM units")
            for unit in units:
                cursor = connection.execute(
                    """
                    INSERT INTO units(
                        unit_id, object_id, object_type, title, content, relative_path,
                        project_ids, source_id, document_id, chunk_id, start_char, end_char,
                        authors, year, tags, content_hash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        unit.id,
                        unit.object_id,
                        unit.object_type,
                        unit.title,
                        unit.content,
                        unit.relative_path,
                        json.dumps(unit.project_ids),
                        unit.source_id,
                        unit.document_id,
                        unit.chunk_id,
                        unit.start_char,
                        unit.end_char,
                        json.dumps(unit.authors),
                        unit.year,
                        json.dumps(unit.tags),
                        unit.content_hash,
                    ),
                )
                if fts_enabled:
                    connection.execute(
                        "INSERT INTO units_fts(rowid, title, content, object_id) "
                        "VALUES (?, ?, ?, ?)",
                        (cursor.lastrowid, unit.title, unit.content, unit.object_id),
                    )
            connection.execute(
                "DELETE FROM embeddings WHERE unit_id NOT IN (SELECT unit_id FROM units)"
            )
            metadata = {
                "lexical_fingerprint": WorkspaceIndex(self.workspace).workspace_fingerprint(),
                "lexical_built_at": datetime.now(timezone.utc).isoformat(),
                "fts_enabled": "1" if fts_enabled else "0",
            }
            connection.executemany(
                "INSERT OR REPLACE INTO metadata(key, value) VALUES (?, ?)", metadata.items()
            )
            connection.commit()
        return self.status()

    def ensure_fresh(self) -> None:
        if not self.path.exists():
            self.rebuild_lexical()
            return
        with sqlite3.connect(self.path) as connection:
            self._ensure_schema(connection)
            fingerprint = _metadata(connection).get("lexical_fingerprint")
        if fingerprint != WorkspaceIndex(self.workspace).workspace_fingerprint():
            self.rebuild_lexical()

    def rebuild_semantic(
        self,
        provider: EmbeddingProvider,
        *,
        batch_size: int = 32,
    ) -> dict[str, Any]:
        self.ensure_fresh()
        with sqlite3.connect(self.path) as connection:
            connection.row_factory = sqlite3.Row
            self._ensure_schema(connection)
            expected_dimension = getattr(provider, "dimensions", None)
            dimension_clause = " OR e.dimension != ?" if expected_dimension is not None else ""
            parameters: list[Any] = [provider.provider_id, provider.model]
            if expected_dimension is not None:
                parameters.append(expected_dimension)
            rows = connection.execute(
                f"""
                SELECT u.unit_id, u.content, u.content_hash
                FROM units u
                LEFT JOIN embeddings e
                  ON e.unit_id = u.unit_id AND e.provider_id = ? AND e.model = ?
                WHERE e.unit_id IS NULL OR e.content_hash != u.content_hash{dimension_clause}
                ORDER BY u.unit_id
                """,
                parameters,
            ).fetchall()
            for start in range(0, len(rows), batch_size):
                batch = rows[start : start + batch_size]
                vectors = provider.embed([str(row["content"]) for row in batch])
                vectors = _validate_vectors(vectors, expected=len(batch))
                connection.executemany(
                    """
                    INSERT OR REPLACE INTO embeddings(
                        unit_id, provider_id, model, dimension, content_hash, vector, embedded_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            row["unit_id"],
                            provider.provider_id,
                            provider.model,
                            len(vector),
                            row["content_hash"],
                            array("f", vector).tobytes(),
                            datetime.now(timezone.utc).isoformat(),
                        )
                        for row, vector in zip(batch, vectors, strict=True)
                    ],
                )
                connection.commit()
            connection.execute(
                "DELETE FROM embeddings WHERE provider_id = ? AND model != ?",
                (provider.provider_id, provider.model),
            )
            connection.commit()
        return self.status(provider)

    def keyword_search(
        self,
        query: str,
        *,
        filters: dict[str, Any] | None = None,
        limit: int = 50,
    ) -> list[RetrievalHit]:
        self.ensure_fresh()
        clean_query = query.strip()
        if not clean_query:
            return []
        filters = filters or {}
        with sqlite3.connect(self.path) as connection:
            connection.row_factory = sqlite3.Row
            fts_enabled = _metadata(connection).get("fts_enabled") == "1"
            where, parameters = _filter_sql(filters)
            if fts_enabled:
                tokens = [token.replace('"', "") for token in clean_query.split() if token]
                match_query = " AND ".join(f'"{token}"*' for token in tokens)
                try:
                    rows = connection.execute(
                        f"""
                        SELECT u.*, snippet(units_fts, 1, '<mark>', '</mark>', ' … ', 36) excerpt,
                               bm25(units_fts) lexical_score
                        FROM units_fts
                        JOIN units u ON u.row_id = units_fts.rowid
                        WHERE units_fts MATCH ?{where}
                        ORDER BY lexical_score
                        LIMIT ?
                        """,
                        [match_query, *parameters, limit],
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = _like_search(connection, clean_query, where, parameters, limit)
            else:
                rows = _like_search(connection, clean_query, where, parameters, limit)
        return [
            _row_hit(row, excerpt=str(row["excerpt"]), lexical_rank=index, score=1.0 / index)
            for index, row in enumerate(rows, start=1)
        ]

    def semantic_search(
        self,
        query: str,
        provider: EmbeddingProvider,
        *,
        filters: dict[str, Any] | None = None,
        limit: int = 50,
    ) -> list[RetrievalHit]:
        self.ensure_fresh()
        query_vectors = _validate_vectors(provider.embed([query]), expected=1)
        query_vector = query_vectors[0]
        filters = filters or {}
        with sqlite3.connect(self.path) as connection:
            connection.row_factory = sqlite3.Row
            where, parameters = _filter_sql(filters, prefix="u")
            rows = connection.execute(
                f"""
                SELECT u.*, e.dimension, e.vector
                FROM embeddings e JOIN units u ON u.unit_id = e.unit_id
                WHERE e.provider_id = ? AND e.model = ? AND e.content_hash = u.content_hash{where}
                """,
                [provider.provider_id, provider.model, *parameters],
            ).fetchall()
        scored: list[tuple[float, sqlite3.Row]] = []
        for row in rows:
            vector = list(array("f", row["vector"]))
            if len(vector) != len(query_vector):
                continue
            score = _cosine(query_vector, vector)
            if score > 0.1:
                scored.append((score, row))
        scored.sort(key=lambda item: (-item[0], str(item[1]["unit_id"])))
        return [
            _row_hit(
                row,
                excerpt=_excerpt(str(row["content"]), query),
                semantic_rank=index,
                score=score,
            )
            for index, (score, row) in enumerate(scored[:limit], start=1)
        ]

    def search(
        self,
        query: str,
        *,
        mode: RetrievalMode = "keyword",
        filters: dict[str, Any] | None = None,
        provider: EmbeddingProvider | None = None,
        limit: int = 50,
    ) -> tuple[list[RetrievalHit], RetrievalMode, list[str]]:
        warnings: list[str] = []
        if mode == "keyword":
            hits = self.keyword_search(query, filters=filters, limit=limit)
            return _combined_ranks(hits), "keyword", warnings
        if provider is None:
            warnings.append("Semantic retrieval is unavailable; keyword results are shown.")
            hits = self.keyword_search(query, filters=filters, limit=limit)
            return _combined_ranks(hits), "keyword", warnings
        semantic_status = self.status(provider)
        if semantic_status["embedded_units"] == 0 or semantic_status["stale_units"]:
            warnings.append(
                "Semantic index is missing or stale; rebuild it before semantic search."
            )
            if mode == "semantic":
                return [], "semantic", warnings
            hits = self.keyword_search(query, filters=filters, limit=limit)
            return _combined_ranks(hits), "keyword", warnings
        semantic = self.semantic_search(query, provider, filters=filters, limit=limit * 4)
        if mode == "semantic":
            return _combined_ranks(semantic[:limit]), "semantic", warnings
        lexical = self.keyword_search(query, filters=filters, limit=limit * 4)
        fused = _reciprocal_rank_fusion(lexical, semantic, limit=limit)
        return fused, "hybrid", warnings

    def status(self, provider: EmbeddingProvider | None = None) -> dict[str, Any]:
        if not self.path.exists():
            return {
                "lexical_state": "missing",
                "fts_enabled": False,
                "unit_count": 0,
                "lexical_fresh": False,
                "semantic_state": "unavailable" if provider is None else "missing",
                "provider": provider.provider_id if provider else None,
                "model": provider.model if provider else None,
                "embedded_units": 0,
                "stale_units": 0,
            }
        try:
            with sqlite3.connect(self.path) as connection:
                self._ensure_schema(connection)
                metadata = _metadata(connection)
                unit_count = int(connection.execute("SELECT count(*) FROM units").fetchone()[0])
                embedded = 0
                stale = unit_count
                if provider is not None:
                    expected_dimension = getattr(provider, "dimensions", None)
                    dimension_sql = " AND e.dimension = ?" if expected_dimension else ""
                    parameters: list[Any] = [provider.provider_id, provider.model]
                    if expected_dimension:
                        parameters.append(expected_dimension)
                    embedded = int(
                        connection.execute(
                            f"""
                            SELECT count(*) FROM embeddings e JOIN units u ON u.unit_id = e.unit_id
                            WHERE e.provider_id = ? AND e.model = ?
                              AND e.content_hash = u.content_hash{dimension_sql}
                            """,
                            parameters,
                        ).fetchone()[0]
                    )
                    stale = max(0, unit_count - embedded)
        except sqlite3.DatabaseError:
            return {
                "lexical_state": "invalid",
                "fts_enabled": False,
                "unit_count": 0,
                "lexical_fresh": False,
                "semantic_state": "invalid",
                "provider": provider.provider_id if provider else None,
                "model": provider.model if provider else None,
                "embedded_units": 0,
                "stale_units": 0,
            }
        lexical_fresh = (
            metadata.get("lexical_fingerprint")
            == WorkspaceIndex(self.workspace).workspace_fingerprint()
        )
        semantic_state = "unavailable"
        if provider is not None:
            if embedded and stale == 0:
                semantic_state = "ready"
            elif embedded:
                semantic_state = "stale"
            else:
                semantic_state = "missing"
        return {
            "lexical_state": "ready",
            "fts_enabled": metadata.get("fts_enabled") == "1",
            "unit_count": unit_count,
            "lexical_fresh": lexical_fresh,
            "lexical_built_at": metadata.get("lexical_built_at"),
            "semantic_state": semantic_state,
            "provider": provider.provider_id if provider else None,
            "model": provider.model if provider else None,
            "embedded_units": embedded,
            "stale_units": stale if provider is not None else unit_count,
            "last_usage": getattr(provider, "last_usage", {}) if provider else {},
        }

    def unit(self, unit_id: str) -> RetrievalUnit:
        self.ensure_fresh()
        with sqlite3.connect(self.path) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute("SELECT * FROM units WHERE unit_id = ?", (unit_id,)).fetchone()
        if row is None:
            raise RetrievalError(f"Retrieval unit not found: {unit_id}")
        return _row_unit(row)

    def units_for_documents(self, document_ids: Sequence[str]) -> list[RetrievalUnit]:
        self.ensure_fresh()
        placeholders = ",".join("?" for _ in document_ids)
        if not placeholders:
            return []
        with sqlite3.connect(self.path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                f"SELECT * FROM units WHERE document_id IN ({placeholders}) ORDER BY unit_id",
                list(document_ids),
            ).fetchall()
        return [_row_unit(row) for row in rows]

    def _ensure_schema(self, connection: sqlite3.Connection) -> bool:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS units (
                row_id INTEGER PRIMARY KEY,
                unit_id TEXT NOT NULL UNIQUE,
                object_id TEXT NOT NULL,
                object_type TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                relative_path TEXT NOT NULL,
                project_ids TEXT NOT NULL,
                source_id TEXT,
                document_id TEXT,
                chunk_id TEXT,
                start_char INTEGER,
                end_char INTEGER,
                authors TEXT NOT NULL,
                year INTEGER,
                tags TEXT NOT NULL,
                content_hash TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_units_object_type ON units(object_type);
            CREATE INDEX IF NOT EXISTS idx_units_source_id ON units(source_id);
            CREATE INDEX IF NOT EXISTS idx_units_document_id ON units(document_id);
            CREATE TABLE IF NOT EXISTS embeddings (
                unit_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model TEXT NOT NULL,
                dimension INTEGER NOT NULL,
                content_hash TEXT NOT NULL,
                vector BLOB NOT NULL,
                embedded_at TEXT NOT NULL,
                PRIMARY KEY(unit_id, provider_id, model)
            );
            CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """
        )
        try:
            connection.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS units_fts USING fts5(
                    title, content, object_id, content='units', content_rowid='row_id'
                )
                """
            )
        except sqlite3.OperationalError:
            return False
        return True


class SemanticEvidenceEngine:
    """Shared retrieval, assistant, claim suggestion, and comparison service."""

    def __init__(
        self,
        workspace: str | Path,
        *,
        embedding_provider: EmbeddingProvider | None = None,
        chat_provider: ChatProvider | None = None,
    ) -> None:
        self.workspace = require_workspace(workspace)
        self.paths = SafeWorkspacePaths(self.workspace)
        self.index = RetrievalIndex(self.workspace)
        self.capability_warnings: list[str] = []
        if embedding_provider is not None:
            self.embedding_provider = embedding_provider
        else:
            try:
                self.embedding_provider = resolve_embedding_provider(self.workspace)
            except SemanticUnavailableError as exc:
                self.embedding_provider = None
                self.capability_warnings.append(str(exc))
        if chat_provider is not None:
            self.chat_provider = chat_provider
        else:
            try:
                self.chat_provider = resolve_chat_provider(self.workspace)
            except ModelProviderConfigurationError as exc:
                self.chat_provider = None
                self.capability_warnings.append(str(exc))
        self.documents = DocumentStore(self.workspace)
        self.projects = ProjectService(self.workspace)

    def status(self) -> dict[str, Any]:
        status = self.index.status(self.embedding_provider)
        status["chat_provider"] = getattr(self.chat_provider, "provider_id", None)
        status["chat_available"] = self.chat_provider is not None
        status["warnings"] = self.capability_warnings
        return status

    def search(
        self,
        query: str,
        *,
        mode: RetrievalMode = "hybrid",
        project_id: str | None = None,
        source_id: str | None = None,
        object_type: str | None = None,
        author: str | None = None,
        year: int | None = None,
        tag: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        filters = {
            key: value
            for key, value in {
                "project_id": project_id,
                "source_id": source_id,
                "object_type": object_type,
                "author": author,
                "year": year,
                "tag": tag,
            }.items()
            if value is not None
        }
        hits, effective_mode, warnings = self.index.search(
            query,
            mode=mode,
            filters=filters,
            provider=self.embedding_provider,
            limit=max(1, min(limit, 200)),
        )
        return {
            "query": query,
            "requested_mode": mode,
            "effective_mode": effective_mode,
            "items": [
                {
                    **hit.model_dump(mode="json"),
                    "snippet": hit.excerpt,
                    "project_id": hit.project_ids[0] if hit.project_ids else None,
                }
                for hit in hits
            ],
            "total": len(hits),
            "warnings": warnings,
            "semantic_available": self.embedding_provider is not None,
        }

    def rebuild_lexical(self) -> dict[str, Any]:
        return self.index.rebuild_lexical()

    def rebuild_semantic(self) -> dict[str, Any]:
        if self.embedding_provider is None:
            raise SemanticUnavailableError(
                "No embedding provider is configured. Keyword search remains available."
            )
        return self.index.rebuild_semantic(self.embedding_provider)

    def ask(
        self,
        question: str,
        *,
        project_id: str | None = None,
        mode: RetrievalMode = "hybrid",
        limit: int = 8,
        context_questions: Sequence[str] | None = None,
    ) -> GroundedAssistantAnswer:
        prior_questions = [item.strip() for item in context_questions or [] if item.strip()][-3:]
        retrieval_query = " ".join([*prior_questions, question])
        retrieval = self.search(
            retrieval_query,
            mode=mode,
            project_id=project_id,
            limit=limit,
        )
        hits = [_validated_hit(item) for item in retrieval["items"]]
        if not hits:
            return GroundedAssistantAnswer(
                answer="Insufficient workspace evidence was retrieved to answer this question.",
                insufficient_evidence=True,
                uncertainty="Import or save relevant evidence, then try again.",
                retrieval_mode=retrieval["effective_mode"],
                project_id=project_id,
            )
        context = [
            {
                "unit_id": hit.unit_id,
                "object_id": hit.object_id,
                "object_type": hit.object_type,
                "excerpt": _strip_marks(hit.excerpt),
            }
            for hit in hits
        ]
        if self.chat_provider is None:
            citations = [_citation(hit) for hit in hits[:3]]
            answer = "Workspace evidence retrieved:\n" + "\n".join(
                f"- {_strip_marks(hit.excerpt)} [{hit.unit_id}]" for hit in hits[:3]
            )
            return GroundedAssistantAnswer(
                answer=answer,
                citations=citations,
                uncertainty="This is an extractive synthesis; review cited evidence before use.",
                retrieval_mode=retrieval["effective_mode"],
                project_id=project_id,
            )
        prompt = (
            "Return JSON with answer, cited_evidence_ids, uncertainty, and "
            "insufficient_evidence. Use only the supplied workspace evidence. "
            "Do not use outside knowledge or cite unknown IDs.\n"
            f"PRIOR_QUESTIONS_NOT_EVIDENCE\n{json.dumps(prior_questions, ensure_ascii=False)}\n"
            f"QUESTION\n{question}\nEVIDENCE\n{json.dumps(context, ensure_ascii=False)}"
        )
        result = self.chat_provider.complete(prompt, temperature=0)
        payload = _structured_payload(result.text)
        cited_ids = payload.get("cited_evidence_ids", [])
        if not isinstance(cited_ids, list) or not all(isinstance(item, str) for item in cited_ids):
            raise GroundingError("Assistant output contained malformed citation IDs.")
        known = {hit.unit_id: hit for hit in hits}
        unknown = sorted(set(cited_ids) - set(known))
        if unknown:
            raise GroundingError(
                "Assistant output cited evidence outside the retrieval context: "
                + ", ".join(unknown)
            )
        insufficient = bool(payload.get("insufficient_evidence", False))
        answer = str(payload.get("answer") or "").strip()
        if answer and not insufficient and not cited_ids:
            raise GroundingError(
                "A grounded factual answer must cite retrieved workspace evidence."
            )
        return GroundedAssistantAnswer(
            answer=answer
            or "Insufficient workspace evidence was retrieved to answer this question.",
            citations=[_citation(known[identifier]) for identifier in cited_ids],
            uncertainty=str(payload.get("uncertainty") or "") or None,
            insufficient_evidence=insufficient,
            retrieval_mode=retrieval["effective_mode"],
            project_id=project_id,
            provider=self.chat_provider.provider_id,
        )

    def suggest_evidence(
        self,
        claim_text: str,
        *,
        project_id: str,
        limit: int = 12,
    ) -> list[EvidenceSuggestion]:
        retrieval = self.search(claim_text, mode="hybrid", project_id=project_id, limit=limit)
        claim_terms = set(_terms(claim_text))
        suggestions: list[EvidenceSuggestion] = []
        for item in retrieval["items"]:
            hit = _validated_hit(item)
            excerpt = _strip_marks(hit.excerpt)
            overlap = claim_terms & set(_terms(excerpt))
            contradiction = bool(
                re.search(
                    r"\b(no|not|never|failed|decrease[ds]?|worse|contradict)\b",
                    excerpt,
                    re.I,
                )
            )
            if contradiction and overlap:
                label = "potentially_contradictory"
                rationale = "The excerpt overlaps the claim but contains a contradiction cue."
            elif len(overlap) >= 2:
                label = "potentially_supporting"
                rationale = "The excerpt shares multiple substantive terms with the claim."
            else:
                label = "related_unclear"
                rationale = "The excerpt is related, but support direction requires human review."
            suggestions.append(
                EvidenceSuggestion(hit=hit, suggestion=label, rationale=rationale)  # type: ignore[arg-type]
            )
        return suggestions

    def extract_candidate_claims(
        self,
        *,
        project_id: str,
        relative_path: str,
    ) -> list[CandidateClaim]:
        project = self.projects.get(project_id)
        project_root = self.projects.path_for(project)
        path = self.paths.resolve(relative_path, must_exist=True)
        if project_root not in path.parents or path.suffix.lower() not in {".md", ".tex"}:
            raise RetrievalError(
                "Candidate claims may only be extracted from project Markdown/LaTeX files."
            )
        if self.chat_provider is None:
            raise SemanticUnavailableError(
                "Candidate claim extraction requires a configured chat model. "
                "No claims were created."
            )
        text = path.read_text(encoding="utf-8")
        if len(text) > 200_000:
            raise RetrievalError("Candidate claim extraction is limited to 200,000 characters.")
        prompt = (
            "CANDIDATE_CLAIMS\nReturn JSON with a candidates array. Each item must contain "
            "original_text copied exactly from the draft, candidate_text, and claim_type. "
            "Do not invent claims.\nDRAFT_TEXT\n" + text
        )
        result = self.chat_provider.complete(prompt, temperature=0)
        payload = _structured_payload(result.text)
        rows = payload.get("candidates", [])
        if not isinstance(rows, list):
            raise GroundingError("Candidate claim output must contain a candidates array.")
        candidates: list[CandidateClaim] = []
        cursor = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            original = str(row.get("original_text") or "")
            candidate_text = str(row.get("candidate_text") or "").strip()
            if not original or not candidate_text:
                continue
            start = text.find(original, cursor)
            if start < 0:
                start = text.find(original)
            if start < 0:
                raise GroundingError(
                    "Candidate claim original text was not found in the source draft."
                )
            cursor = start + len(original)
            claim_type = str(row.get("claim_type") or _claim_type(candidate_text))
            if claim_type not in _CLAIM_TYPES:
                claim_type = "qualitative"
            digest = hashlib.sha256(
                f"{relative_path}|{start}|{original}|{candidate_text}".encode()
            ).hexdigest()[:12]
            candidates.append(
                CandidateClaim(
                    id=f"candidate-claim-{digest}",
                    project_id=project_id,
                    source_draft=relative_path,
                    start_char=start,
                    end_char=start + len(original),
                    original_text=original,
                    candidate_text=candidate_text,
                    claim_type=claim_type,  # type: ignore[arg-type]
                    extraction_model=self.chat_provider.provider_id,
                )
            )
        return candidates

    def validate_candidate(self, candidate: CandidateClaim) -> None:
        project = self.projects.get(candidate.project_id)
        project_root = self.projects.path_for(project)
        path = self.paths.resolve(candidate.source_draft, must_exist=True)
        if project_root not in path.parents:
            raise GroundingError("Candidate claim draft is outside its project.")
        text = path.read_text(encoding="utf-8")
        if text[candidate.start_char : candidate.end_char] != candidate.original_text:
            raise GroundingError("Candidate claim provenance no longer matches the draft.")

    def compare_literature(
        self,
        document_ids: Sequence[str],
        *,
        project_id: str | None = None,
    ) -> LiteratureComparison:
        unique_ids = list(dict.fromkeys(document_ids))
        if len(unique_ids) < 2:
            raise RetrievalError("Select at least two documents to compare.")
        documents = [self.documents.get(document_id) for document_id in unique_ids]
        if project_id:
            self.projects.get(project_id)
        units = self.index.units_for_documents(unique_ids)
        by_document: dict[str, list[RetrievalUnit]] = {identifier: [] for identifier in unique_ids}
        for unit in units:
            if unit.document_id:
                by_document[unit.document_id].append(unit)
        fields = list(_COMPARISON_KEYWORDS)
        matrix: dict[str, dict[str, LiteratureComparisonCell]] = {}
        for document in documents:
            cells: dict[str, LiteratureComparisonCell] = {}
            candidates = by_document.get(document.id, [])
            for field, keywords in _COMPARISON_KEYWORDS.items():
                selected = next(
                    (
                        unit
                        for unit in candidates
                        if any(keyword in unit.content.casefold() for keyword in keywords)
                    ),
                    None,
                )
                if selected is None:
                    cells[field] = LiteratureComparisonCell()
                    continue
                hit = RetrievalHit(
                    unit_id=selected.id,
                    object_id=selected.object_id,
                    object_type=selected.object_type,
                    title=selected.title,
                    excerpt=_excerpt(selected.content, " ".join(keywords)),
                    relative_path=selected.relative_path,
                    navigation_target=_navigation_target(selected.object_type, selected.object_id),
                    project_ids=selected.project_ids,
                    source_id=selected.source_id,
                    document_id=selected.document_id,
                    chunk_id=selected.chunk_id,
                    start_char=selected.start_char,
                    end_char=selected.end_char,
                )
                cells[field] = LiteratureComparisonCell(
                    value=_strip_marks(hit.excerpt),
                    citations=[_citation(hit)],
                    insufficient_evidence=False,
                )
            matrix[document.id] = cells
        digest = hashlib.sha256(
            ("|".join(unique_ids) + "|" + (project_id or "")).encode("utf-8")
        ).hexdigest()[:12]
        return LiteratureComparison(
            id=f"comparison-{digest}",
            document_ids=unique_ids,
            project_id=project_id,
            fields=fields,
            matrix=matrix,
        )

    def save_comparison(self, comparison: LiteratureComparison) -> Path:
        path = self.workspace / "memory" / "comparisons" / f"{comparison.id}.yaml"
        write_yaml(path, comparison.model_dump(mode="json"))
        if comparison.project_id:
            project = self.projects.get(comparison.project_id)
            relative = self.paths.relative(path)
            if relative not in project.artifacts:
                self.projects.update(project.id, artifacts=[*project.artifacts, relative])
        return path


def check_numeric_consistency(
    claim_text: str,
    structured_evidence: Sequence[dict[str, Any]],
) -> NumericConsistencyResult:
    """Compare one unambiguous numeric statement with one structured evidence value."""

    claim_numbers = _numbers(claim_text)
    evidence_rows = [
        row for row in structured_evidence if isinstance(row.get("value"), (int, float))
    ]
    if not claim_numbers:
        return NumericConsistencyResult(status="missing", message="No numeric statement was found.")
    if not evidence_rows:
        return NumericConsistencyResult(
            status="missing", message="No structured numeric evidence was linked."
        )
    if len(claim_numbers) != 1 or len(evidence_rows) != 1:
        return NumericConsistencyResult(
            status="ambiguous",
            message="Multiple numeric values require human verification.",
        )
    claim_value, claim_unit = claim_numbers[0]
    evidence = evidence_rows[0]
    evidence_value = float(evidence["value"])
    evidence_unit = str(evidence.get("unit") or "") or None
    normalized_claim = claim_value
    normalized_evidence = evidence_value
    units_compatible = claim_unit == evidence_unit
    if claim_unit == "%" and evidence_unit == "fraction" and 0 <= evidence_value <= 1:
        normalized_evidence *= 100
        units_compatible = True
    elif evidence_unit == "%" and claim_unit == "fraction" and 0 <= claim_value <= 1:
        normalized_claim *= 100
        units_compatible = True
    if not units_compatible and (claim_unit is None or evidence_unit is None):
        return NumericConsistencyResult(
            status="ambiguous",
            message="A numeric unit is missing; human verification is required.",
            claim_value=claim_value,
            evidence_value=evidence_value,
            claim_unit=claim_unit,
            evidence_unit=evidence_unit,
            evidence_id=str(evidence.get("id") or "") or None,
        )
    if not units_compatible:
        return NumericConsistencyResult(
            status="mismatch",
            message="Numeric units do not match the structured evidence.",
            claim_value=claim_value,
            evidence_value=evidence_value,
            claim_unit=claim_unit,
            evidence_unit=evidence_unit,
            evidence_id=str(evidence.get("id") or "") or None,
        )
    tolerance = max(1e-9, abs(normalized_evidence) * 1e-6)
    matches = abs(normalized_claim - normalized_evidence) <= tolerance
    return NumericConsistencyResult(
        status="match" if matches else "mismatch",
        message="Numeric value matches structured evidence."
        if matches
        else "Numeric value does not match structured evidence.",
        claim_value=claim_value,
        evidence_value=evidence_value,
        claim_unit=claim_unit,
        evidence_unit=evidence_unit,
        evidence_id=str(evidence.get("id") or "") or None,
    )


def _unit(
    *,
    unit_id: str,
    object_id: str,
    object_type: str,
    title: str,
    content: str,
    relative_path: str,
    project_ids: list[str] | None = None,
    source_id: str | None = None,
    document_id: str | None = None,
    chunk_id: str | None = None,
    start_char: int | None = None,
    end_char: int | None = None,
    authors: list[str] | None = None,
    year: int | None = None,
    tags: list[str] | None = None,
) -> RetrievalUnit:
    clean_content = content.strip()
    return RetrievalUnit(
        id=unit_id,
        object_id=object_id,
        object_type=object_type,
        title=title.strip() or object_id,
        content=clean_content,
        relative_path=relative_path,
        project_ids=project_ids or [],
        source_id=source_id,
        document_id=document_id,
        chunk_id=chunk_id,
        start_char=start_char,
        end_char=end_char,
        authors=authors or [],
        year=year,
        tags=tags or [],
        content_hash=content_hash(clean_content.encode("utf-8")),
    )


def _metadata(connection: sqlite3.Connection) -> dict[str, str]:
    return {key: value for key, value in connection.execute("SELECT key, value FROM metadata")}


def _filter_sql(filters: dict[str, Any], *, prefix: str = "u") -> tuple[str, list[Any]]:
    clauses: list[str] = []
    parameters: list[Any] = []
    exact_filters = (
        ("source_id", "source_id"),
        ("object_type", "object_type"),
        ("year", "year"),
    )
    for key, column in exact_filters:
        if filters.get(key) is not None:
            clauses.append(f"{prefix}.{column} = ?")
            parameters.append(filters[key])
    for key, column in (("project_id", "project_ids"), ("author", "authors"), ("tag", "tags")):
        if filters.get(key):
            clauses.append(f"{prefix}.{column} LIKE ?")
            parameters.append(f'%"{filters[key]}"%')
    return (" AND " + " AND ".join(clauses) if clauses else ""), parameters


def _like_search(
    connection: sqlite3.Connection,
    query: str,
    where: str,
    parameters: list[Any],
    limit: int,
) -> list[sqlite3.Row]:
    pattern = f"%{query}%"
    return connection.execute(
        f"""
        SELECT u.*, substr(u.content, 1, 360) excerpt, 0.0 lexical_score
        FROM units u
        WHERE (u.title LIKE ? OR u.content LIKE ? OR u.object_id LIKE ?){where}
        ORDER BY u.unit_id
        LIMIT ?
        """,
        [pattern, pattern, pattern, *parameters, limit],
    ).fetchall()


def _row_unit(row: sqlite3.Row) -> RetrievalUnit:
    return RetrievalUnit(
        id=row["unit_id"],
        object_id=row["object_id"],
        object_type=row["object_type"],
        title=row["title"],
        content=row["content"],
        relative_path=row["relative_path"],
        project_ids=json.loads(row["project_ids"]),
        source_id=row["source_id"],
        document_id=row["document_id"],
        chunk_id=row["chunk_id"],
        start_char=row["start_char"],
        end_char=row["end_char"],
        authors=json.loads(row["authors"]),
        year=row["year"],
        tags=json.loads(row["tags"]),
        content_hash=row["content_hash"],
    )


def _row_hit(
    row: sqlite3.Row,
    *,
    excerpt: str,
    lexical_rank: int | None = None,
    semantic_rank: int | None = None,
    score: float = 0.0,
) -> RetrievalHit:
    project_ids = json.loads(row["project_ids"])
    return RetrievalHit(
        unit_id=row["unit_id"],
        object_id=row["object_id"],
        object_type=row["object_type"],
        title=row["title"],
        excerpt=excerpt,
        relative_path=row["relative_path"],
        navigation_target=_navigation_target(row["object_type"], row["object_id"], project_ids),
        project_ids=project_ids,
        source_id=row["source_id"],
        document_id=row["document_id"],
        chunk_id=row["chunk_id"],
        start_char=row["start_char"],
        end_char=row["end_char"],
        tags=json.loads(row["tags"]),
        lexical_rank=lexical_rank,
        semantic_rank=semantic_rank,
        score=score,
    )


def _combined_ranks(hits: Sequence[RetrievalHit]) -> list[RetrievalHit]:
    return [hit.model_copy(update={"combined_rank": index}) for index, hit in enumerate(hits, 1)]


def _reciprocal_rank_fusion(
    lexical: Sequence[RetrievalHit],
    semantic: Sequence[RetrievalHit],
    *,
    limit: int,
    constant: int = 60,
) -> list[RetrievalHit]:
    scores: dict[str, float] = {}
    hits: dict[str, RetrievalHit] = {}
    lexical_ranks = {hit.unit_id: index for index, hit in enumerate(lexical, 1)}
    semantic_ranks = {hit.unit_id: index for index, hit in enumerate(semantic, 1)}
    for result_set in (lexical, semantic):
        for index, hit in enumerate(result_set, 1):
            hits.setdefault(hit.unit_id, hit)
            scores[hit.unit_id] = scores.get(hit.unit_id, 0.0) + 1.0 / (constant + index)
    ordered = sorted(scores, key=lambda identifier: (-scores[identifier], identifier))[:limit]
    return [
        hits[identifier].model_copy(
            update={
                "lexical_rank": lexical_ranks.get(identifier),
                "semantic_rank": semantic_ranks.get(identifier),
                "combined_rank": index,
                "score": scores[identifier],
            }
        )
        for index, identifier in enumerate(ordered, 1)
    ]


def _citation(hit: RetrievalHit) -> AssistantCitation:
    return AssistantCitation(
        unit_id=hit.unit_id,
        object_id=hit.object_id,
        object_type=hit.object_type,
        excerpt=_strip_marks(hit.excerpt),
        navigation_target=hit.navigation_target,
        source_id=hit.source_id,
        document_id=hit.document_id,
    )


def _validated_hit(item: dict[str, Any]) -> RetrievalHit:
    return RetrievalHit.model_validate(
        {key: value for key, value in item.items() if key in RetrievalHit.model_fields}
    )


def _navigation_target(
    object_type: str,
    object_id: str,
    project_ids: Sequence[str] | None = None,
) -> str:
    if object_type == "source":
        return f"/library?type=sources&id={object_id}"
    if object_type == "document_chunk":
        return f"/library?type=documents&id={object_id}"
    if object_type == "evidence_span":
        return f"/library?type=evidence&id={object_id}"
    if object_type in {"paper", "reading", "idea"}:
        return f"/library?type={object_type}s&id={object_id}"
    if project_ids:
        if object_type == "claim":
            tab = "claims"
        elif object_type == "draft":
            tab = "draft"
        elif object_type in {"paper_section", "citation_context"}:
            tab = "paper"
        elif object_type in {"review", "review_concern"}:
            tab = "reviews"
        elif object_type == "submission_snapshot":
            tab = "submission"
        else:
            tab = "overview"
        return f"/projects/{project_ids[0]}?tab={tab}"
    if object_type == "project":
        return f"/projects/{object_id}"
    return f"/search?q={object_id}"


def _excerpt(content: str, query: str, *, width: int = 360) -> str:
    clean = " ".join(content.split())
    if len(clean) <= width:
        return clean
    positions = [clean.casefold().find(term) for term in _terms(query)]
    positions = [position for position in positions if position >= 0]
    center = min(positions) if positions else 0
    start = max(0, center - width // 3)
    end = min(len(clean), start + width)
    prefix = "… " if start else ""
    suffix = " …" if end < len(clean) else ""
    return prefix + clean[start:end] + suffix


def _strip_marks(value: str) -> str:
    return re.sub(r"</?mark>", "", value)


def _terms(value: str) -> list[str]:
    stop = {
        "a",
        "an",
        "and",
        "are",
        "do",
        "does",
        "for",
        "have",
        "in",
        "is",
        "of",
        "that",
        "the",
        "to",
        "what",
        "with",
    }
    return [
        term
        for term in re.findall(r"[\w-]+", value.casefold())
        if len(term) > 1 and term not in stop
    ]


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if not left_norm or not right_norm:
        return 0.0
    return sum(a * b for a, b in zip(left, right, strict=True)) / (left_norm * right_norm)


def _validate_vectors(value: Any, *, expected: int) -> list[list[float]]:
    if not isinstance(value, list) or len(value) != expected:
        raise RetrievalError("Embedding provider returned the wrong number of vectors.")
    vectors: list[list[float]] = []
    dimension: int | None = None
    for vector in value:
        if not isinstance(vector, list) or not vector:
            raise RetrievalError("Embedding provider returned an empty or malformed vector.")
        converted = [float(item) for item in vector]
        if not all(math.isfinite(item) for item in converted):
            raise RetrievalError("Embedding provider returned a non-finite vector value.")
        dimension = dimension or len(converted)
        if len(converted) != dimension:
            raise RetrievalError("Embedding provider returned inconsistent dimensions.")
        vectors.append(converted)
    return vectors


def _validate_configured_dimension(
    vectors: Sequence[Sequence[float]], expected_dimension: int | None
) -> None:
    if expected_dimension is not None and vectors and len(vectors[0]) != expected_dimension:
        raise RetrievalError(
            "Embedding provider returned vectors that do not match the configured dimension."
        )


def _request_json(request: Request, *, timeout: float, attempts: int = 3) -> dict[str, Any]:
    data: Any = None
    for attempt in range(attempts):
        try:
            with urlopen(request, timeout=timeout) as response:  # noqa: S310
                data = json.loads(response.read().decode("utf-8"))
            break
        except HTTPError as exc:
            if exc.code not in {429, 500, 502, 503, 504} or attempt + 1 == attempts:
                raise RetrievalError(f"Embedding request failed with HTTP {exc.code}.") from exc
        except URLError as exc:
            if attempt + 1 == attempts:
                message = redact_sensitive_text(str(exc.reason))
                raise RetrievalError(f"Embedding request failed: {message}") from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise RetrievalError("Embedding endpoint returned invalid JSON.") from exc
        time.sleep(0.2 * (attempt + 1))
    if not isinstance(data, dict):
        raise RetrievalError("Embedding endpoint returned an invalid response object.")
    return data


def _structured_payload(text: str | None) -> dict[str, Any]:
    if not text:
        raise GroundingError("Model returned an empty structured response.")
    clean = text.strip()
    if clean.startswith("```"):
        clean = re.sub(r"^```(?:json)?\s*|\s*```$", "", clean, flags=re.I)
    try:
        payload = json.loads(clean)
    except json.JSONDecodeError as exc:
        raise GroundingError("Model returned malformed structured JSON.") from exc
    if not isinstance(payload, dict):
        raise GroundingError("Model structured output must be a JSON object.")
    return payload


def _path_object_type(path: Path) -> str:
    if "draft" in path.parts or path.suffix.lower() == ".tex":
        return "draft"
    if "experiments" in path.parts:
        if "analyses" in path.parts:
            return "analysis"
        if "groups" in path.parts:
            return "run_group"
        if "runs" in path.parts or path.name == "run_registry.yaml":
            return "run"
        if path.name in {"experiment.yaml", "experiments.yaml"}:
            return "experiment"
        return "run"
    if "tables" in path.parts:
        return "table"
    if "figures" in path.parts:
        return "figure"
    return "file"


def _paper_sections(content: str, path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() in {".md", ".markdown"}:
        matches = list(re.finditer(r"(?m)^#{1,6}\s+(.+?)\s*$", content))
    else:
        matches = list(
            re.finditer(
                r"\\(?:section|subsection|subsubsection|paragraph)\*?\{([^{}]+)\}",
                content,
            )
        )
    return [
        {
            "title": match.group(1).strip(),
            "content": content[match.start() : matches[index + 1].start()]
            if index + 1 < len(matches)
            else content[match.start() :],
            "start_char": match.start(),
            "end_char": matches[index + 1].start() if index + 1 < len(matches) else len(content),
        }
        for index, match in enumerate(matches)
    ]


def _text_title(text: str, path: Path) -> str:
    for line in text.splitlines():
        clean = line.strip()
        if clean.startswith("#"):
            return clean.lstrip("#").strip()[:300] or path.stem
        if clean.startswith("\\title{") and clean.endswith("}"):
            return clean[7:-1][:300]
    return path.stem.replace("-", " ").replace("_", " ").title()


_CLAIM_TYPES = {
    "qualitative",
    "quantitative",
    "comparative",
    "causal",
    "novelty",
    "robustness",
    "ood",
    "ablation",
    "limitation",
}


def _claim_type(text: str) -> str:
    lowered = text.casefold()
    if re.search(r"\d", text):
        return "quantitative"
    if any(token in lowered for token in ("outperform", "better than", "worse than", "compared")):
        return "comparative"
    if any(token in lowered for token in ("cause", "leads to", "results in")):
        return "causal"
    if "robust" in lowered:
        return "robustness"
    if any(token in lowered for token in ("out-of-distribution", "ood")):
        return "ood"
    if "ablation" in lowered:
        return "ablation"
    if any(token in lowered for token in ("limitation", "fails", "cannot")):
        return "limitation"
    if any(token in lowered for token in ("novel", "first", "new")):
        return "novelty"
    return "qualitative"


_COMPARISON_KEYWORDS: dict[str, tuple[str, ...]] = {
    "problem": ("problem", "challenge", "task"),
    "main_idea": ("main idea", "we propose", "approach"),
    "method": ("method", "architecture", "algorithm"),
    "datasets": ("dataset", "benchmark", "data"),
    "metrics": ("metric", "accuracy", "f1", "score"),
    "key_findings": ("result", "finding", "improve", "outperform"),
    "limitations": ("limitation", "future work", "fails"),
    "relationship_to_project": ("relationship", "project", "research question"),
}


def _numbers(text: str) -> list[tuple[float, str | None]]:
    matches: list[tuple[float, str | None]] = []
    pattern = re.compile(r"(?<![\w.])(-?\d+(?:\.\d+)?)\s*(%|percent|[A-Za-z]+)?")
    for match in pattern.finditer(text):
        unit = match.group(2)
        if unit and unit.casefold() == "percent":
            unit = "%"
        matches.append((float(match.group(1)), unit))
    return matches


__all__ = [
    "DeterministicChatProvider",
    "DeterministicEmbeddingProvider",
    "EmbeddingProvider",
    "GroundingError",
    "RetrievalError",
    "RetrievalIndex",
    "SemanticEvidenceEngine",
    "SemanticUnavailableError",
    "check_numeric_consistency",
]
