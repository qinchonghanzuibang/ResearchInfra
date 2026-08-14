from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from researchinfra.application.services import ResearchWorkbench
from researchinfra.models.base import ModelProviderResult
from researchinfra.retrieval import (
    DeterministicEmbeddingProvider,
    GroundingError,
    RetrievalIndex,
    SemanticEvidenceEngine,
    check_numeric_consistency,
)
from researchinfra.web.app import create_app

EXAMPLE_WORKSPACE = Path(__file__).parents[1] / "examples" / "v1-loop"
PROJECT_ID = "project-evidence-loop"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    target = tmp_path / "workspace"
    shutil.copytree(EXAMPLE_WORKSPACE, target)
    return target


def test_disposable_index_hybrid_ranks_filters_and_invalidation(workspace: Path) -> None:
    provider = DeterministicEmbeddingProvider()
    index = RetrievalIndex(workspace)

    lexical = index.rebuild_lexical()
    assert lexical["unit_count"] > 5
    assert lexical["lexical_state"] == "ready"
    semantic = index.rebuild_semantic(provider, batch_size=2)
    assert semantic["semantic_state"] == "ready"
    assert semantic["embedded_units"] == semantic["unit_count"]

    hits, mode, warnings = index.search(
        "preserve evidence links",
        mode="hybrid",
        provider=provider,
        filters={"project_id": PROJECT_ID},
    )
    assert mode == "hybrid"
    assert not warnings
    assert hits
    assert [hit.combined_rank for hit in hits] == list(range(1, len(hits) + 1))
    assert all(PROJECT_ID in hit.project_ids for hit in hits)
    assert any(hit.lexical_rank is not None for hit in hits)
    assert any(hit.semantic_rank is not None for hit in hits)
    assert not any(unit.id.startswith("memory:memory/documents/") for unit in index.corpus.units())

    outline = workspace / "projects" / "evidence-loop" / "draft" / "outline.md"
    outline.write_text(outline.read_text() + "\nA newly changed semantic marker.\n")
    index.ensure_fresh()
    status = index.status(provider)
    assert status["semantic_state"] == "stale"
    assert status["stale_units"] > 0

    tagged = index.keyword_search("demo", filters={"tag": "demo"})
    assert tagged
    assert all("demo" in item.tags for item in tagged)


def test_model_and_dimension_fingerprints_recompute_embeddings(workspace: Path) -> None:
    index = RetrievalIndex(workspace)
    original = DeterministicEmbeddingProvider(dimensions=96)
    index.rebuild_semantic(original)

    resized = DeterministicEmbeddingProvider(dimensions=48)
    stale = index.status(resized)
    assert stale["embedded_units"] == 0
    assert stale["stale_units"] == stale["unit_count"]
    rebuilt = index.rebuild_semantic(resized)
    assert rebuilt["semantic_state"] == "ready"
    with sqlite3.connect(index.path) as connection:
        dimensions = {
            row[0]
            for row in connection.execute(
                "SELECT DISTINCT dimension FROM embeddings WHERE provider_id = ? AND model = ?",
                (resized.provider_id, resized.model),
            )
        }
    assert dimensions == {48}

    changed_model = DeterministicEmbeddingProvider()
    changed_model.model = "hashing-v2"
    assert index.status(changed_model)["semantic_state"] == "missing"


def test_semantic_fallback_is_explicit_and_keyword_search_remains_available(
    workspace: Path,
) -> None:
    engine = SemanticEvidenceEngine(workspace)
    result = engine.search("evidence", mode="hybrid")

    assert result["effective_mode"] == "keyword"
    assert result["items"]
    assert result["semantic_available"] is False
    assert "unavailable" in result["warnings"][0]


def test_grounded_answer_validates_citations_and_reports_provenance(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RESEARCHINFRA_TEST_EMBEDDINGS", "deterministic")
    monkeypatch.setenv("RESEARCHINFRA_TEST_CHAT", "deterministic")
    engine = SemanticEvidenceEngine(workspace)
    engine.rebuild_lexical()
    engine.rebuild_semantic()

    answer = engine.ask("Why preserve evidence links?")
    assert answer.citations
    assert answer.insufficient_evidence is False
    assert all(item.navigation_target.startswith("/") for item in answer.citations)
    assert all(item.unit_id for item in answer.citations)

    class UnknownCitationProvider:
        provider_id = "unsafe-test"

        def complete(self, prompt: str, **kwargs: object) -> ModelProviderResult:
            return ModelProviderResult(
                text=json.dumps(
                    {
                        "answer": "Invented",
                        "cited_evidence_ids": ["outside:context"],
                        "insufficient_evidence": False,
                    }
                )
            )

    unsafe = SemanticEvidenceEngine(
        workspace,
        embedding_provider=engine.embedding_provider,
        chat_provider=UnknownCitationProvider(),
    )
    with pytest.raises(GroundingError, match="outside the retrieval context"):
        unsafe.ask("Why preserve evidence links?")

    insufficient = engine.ask(
        "zebraquasar termthatdoesnotexist",
        mode="keyword",
    )
    assert insufficient.insufficient_evidence is True
    assert insufficient.citations == []


def test_suggestions_candidate_acceptance_and_numeric_checks(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RESEARCHINFRA_TEST_EMBEDDINGS", "deterministic")
    monkeypatch.setenv("RESEARCHINFRA_TEST_CHAT", "deterministic")
    draft = workspace / "projects" / "evidence-loop" / "draft" / "outline.md"
    draft.write_text(
        "Evidence links improve auditability by 12%. "
        "No benchmark result is reported. A human must review this claim."
    )
    engine = SemanticEvidenceEngine(workspace)
    engine.rebuild_lexical()
    engine.rebuild_semantic()

    suggestions = engine.suggest_evidence(
        "Evidence links improve auditability.", project_id=PROJECT_ID
    )
    assert suggestions
    assert all(
        item.suggestion
        in {
            "potentially_supporting",
            "potentially_contradictory",
            "related_unclear",
        }
        for item in suggestions
    )
    contradictory = engine.suggest_evidence(
        "benchmark result is reported",
        project_id=PROJECT_ID,
    )
    assert any(item.suggestion == "potentially_contradictory" for item in contradictory)

    candidates = engine.extract_candidate_claims(
        project_id=PROJECT_ID,
        relative_path="projects/evidence-loop/draft/outline.md",
    )
    assert len(candidates) == 1
    assert candidates[0].original_text == "Evidence links improve auditability by 12%."
    engine.validate_candidate(candidates[0])
    accepted = ResearchWorkbench(workspace).accept_candidate_claim(candidates[0])
    assert accepted.text == candidates[0].candidate_text
    assert (workspace / "memory" / "claims" / f"{accepted.id}.yaml").exists()

    matching = check_numeric_consistency(
        candidates[0].candidate_text,
        [{"id": "metric-1", "value": 0.12, "unit": "fraction"}],
    )
    assert matching.status == "match"
    mismatch = check_numeric_consistency(
        "Evidence links improve auditability by 13%.",
        [{"id": "metric-1", "value": 0.12, "unit": "fraction"}],
    )
    assert mismatch.status == "mismatch"
    unit_mismatch = check_numeric_consistency(
        "Latency is 12 ms.",
        [{"id": "metric-1", "value": 12, "unit": "seconds"}],
    )
    assert unit_mismatch.status == "mismatch"
    missing_unit = check_numeric_consistency(
        "Latency is 12.",
        [{"id": "metric-1", "value": 12, "unit": "ms"}],
    )
    assert missing_unit.status == "ambiguous"
    missing_metric = check_numeric_consistency("Latency is 12 ms.", [])
    assert missing_metric.status == "missing"
    ambiguous = check_numeric_consistency(
        "Accuracy rose from 10% to 12%.",
        [{"id": "metric-1", "value": 12, "unit": "%"}],
    )
    assert ambiguous.status == "ambiguous"


def test_literature_comparison_cites_cells_and_saves_derived_artifact(
    workspace: Path,
) -> None:
    original = workspace / "memory" / "documents" / "doc-demo-source"
    duplicate = workspace / "memory" / "documents" / "doc-comparison-source"
    shutil.copytree(original, duplicate)
    metadata_path = duplicate / "metadata.yaml"
    metadata = yaml.safe_load(metadata_path.read_text())
    metadata.update(
        {
            "id": "doc-comparison-source",
            "source_id": "src-demo-source",
            "title": "Comparison Source Note",
            "text_path": "memory/documents/doc-comparison-source/text.md",
            "metadata_path": "memory/documents/doc-comparison-source/metadata.yaml",
        }
    )
    metadata_path.write_text(yaml.safe_dump(metadata, sort_keys=False))
    (duplicate / "text.md").write_text(
        "The method uses an evidence graph. Its limitation is a small local dataset."
    )
    metadata["chunks"][0].update(
        {
            "text": "The method uses an evidence graph with a small local dataset.",
            "start_char": 0,
            "end_char": 65,
        }
    )
    metadata_path.write_text(yaml.safe_dump(metadata, sort_keys=False))

    engine = SemanticEvidenceEngine(workspace)
    comparison = engine.compare_literature(
        ["doc-demo-source", "doc-comparison-source"], project_id=PROJECT_ID
    )
    assert comparison.document_ids == ["doc-demo-source", "doc-comparison-source"]
    assert comparison.matrix["doc-comparison-source"]["method"].citations
    path = engine.save_comparison(comparison)
    assert path.exists()
    assert yaml.safe_load(path.read_text())["id"] == comparison.id


def test_semantic_http_contracts_and_cli_safe_status(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RESEARCHINFRA_TEST_EMBEDDINGS", "deterministic")
    monkeypatch.setenv("RESEARCHINFRA_TEST_CHAT", "deterministic")
    with TestClient(
        create_app(workspace, preferences_dir=workspace.parent / "preferences")
    ) as client:
        rebuilt = client.post("/api/v1/semantic/rebuild")
        assert rebuilt.status_code == 200
        search = client.get(
            "/api/v1/search",
            params={"q": "evidence links", "mode": "hybrid", "project_id": PROJECT_ID},
        )
        assert search.status_code == 200
        assert search.json()["effective_mode"] == "hybrid"
        answer = client.post(
            "/api/v1/assistant/ask",
            json={"question": "Why preserve evidence links?", "project_id": PROJECT_ID},
        )
        assert answer.status_code == 200
        assert answer.json()["item"]["citations"]
        settings = client.get("/api/v1/settings").json()["item"]
        assert settings["diagnostics"]["semantic_index"]["semantic_state"] == "ready"


def test_provider_status_never_exposes_secret_values(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-sensitive-test-value"
    monkeypatch.setenv("OPENAI_API_KEY", secret)
    config_path = workspace / ".researchinfra" / "workspace.yaml"
    config = yaml.safe_load(config_path.read_text())
    config["model_providers"][0]["enabled"] = True
    config["model_defaults"]["embedding"] = "openai-compatible"
    config_path.write_text(yaml.safe_dump(config, sort_keys=False))

    status = SemanticEvidenceEngine(workspace).status()
    assert status["provider"] == "openai-compatible"
    assert secret not in json.dumps(status)
