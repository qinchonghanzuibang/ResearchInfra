from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from researchinfra.imports import (
    DuplicateDetector,
    ImportLimitError,
    ImportLimits,
    ImportParseError,
    ImportService,
    ImportServiceError,
    normalize_arxiv_id,
    normalize_doi,
    normalize_title,
    parse_bibliography,
    redact_external_paths,
    sanitize_upload_name,
    validate_remote_url,
)
from researchinfra.schemas import ImportCandidate
from researchinfra.sources import SourceRegistry
from researchinfra.workspace import init_workspace
from researchinfra.workspace_files import read_yaml_mapping, write_yaml


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    return init_workspace(tmp_path / "workspace", name="Import Test").path


def test_identifier_and_title_normalization() -> None:
    assert normalize_doi("https://doi.org/10.1000/ABC.42") == "10.1000/abc.42"
    assert normalize_doi("doi: 10.1000/ABC.42.") == "10.1000/abc.42"
    assert normalize_arxiv_id("https://arxiv.org/pdf/2401.01234v2.pdf") == "2401.01234v2"
    assert normalize_arxiv_id("arXiv:hep-th/9901001") == "hep-th/9901001"
    assert normalize_title("Caf\u00e9—Based: Methods") == normalize_title(
        "CAF\u00c9 based methods!"
    )


def test_safe_filename_and_url_validation() -> None:
    assert sanitize_upload_name("../../\u8bba\u6587.pdf") == "\u8bba\u6587.pdf"
    assert sanitize_upload_name(r"..\..\evil.html") == "evil.html"
    assert validate_remote_url("https://example.test/paper") == "https://example.test/paper"
    for value in ("file:///etc/passwd", "ftp://example.test/a", "https://u:p@example.test"):
        with pytest.raises(ImportServiceError):
            validate_remote_url(value)
    assert redact_external_paths(
        {
            "attachment": "/Users/researcher/private/paper.pdf",
            "windows": r"C:\Users\researcher\notes.txt",
            "nested": ["file:///private/archive/data.csv", "https://example.test/a"],
        }
    ) == {
        "attachment": "paper.pdf",
        "windows": "notes.txt",
        "nested": ["data.csv", "https://example.test/a"],
    }


def test_bibtex_ris_and_csl_zotero_parsing() -> None:
    bib = parse_bibliography(
        """@article{ada2024,
          title={A {Nested} Research Title}, author={Ada Lovelace and Grace Hopper},
          year={2024}, journal={Systems}, doi={10.1000/ABC}, keywords={infra; local}
        }""",
        filename="papers.bib",
    )
    assert bib[0]["citation_key"] == "ada2024"
    assert bib[0]["authors"] == ["Ada Lovelace", "Grace Hopper"]
    assert bib[0]["title"] == "A Nested Research Title"

    ris = parse_bibliography(
        "TY  - JOUR\nTI  - Durable imports\nAU  - Ada Lovelace\nPY  - 2025\n"
        "DO  - 10.1000/RIS\nKW  - local\nER  -\n",
        filename="papers.ris",
    )
    assert ris[0]["title"] == "Durable imports"
    assert ris[0]["year"] == 2025

    csl = parse_bibliography(
        json.dumps(
            [
                {
                    "id": "csl-1",
                    "title": "CSL paper",
                    "author": [{"given": "Ada", "family": "Lovelace"}],
                    "issued": {"date-parts": [[2023, 2, 1]]},
                    "container-title": "Journal",
                    "DOI": "10.1000/CSL",
                    "unknown-field": {"preserved": True},
                },
                {
                    "key": "zotero-1",
                    "title": "Zotero paper",
                    "creators": [{"firstName": "Grace", "lastName": "Hopper"}],
                    "date": "2022-01-01",
                    "publicationTitle": "Proceedings",
                    "tags": [{"tag": "compiler"}],
                    "attachments": [{"path": "/private/path/paper.pdf"}],
                },
            ]
        ),
        filename="export.json",
    )
    assert csl[0]["raw"]["unknown-field"] == {"preserved": True}
    assert csl[1]["attachment"] == "paper.pdf"
    assert csl[1]["tags"] == ["compiler"]


@pytest.mark.parametrize(
    ("content", "filename"),
    [
        ("@article{broken, title={No close}", "bad.bib"),
        ("TY  - JOUR\nTI  - Missing end", "bad.ris"),
        ("{ definitely not json", "bad.json"),
    ],
)
def test_malformed_bibliography_is_rejected(content: str, filename: str) -> None:
    with pytest.raises(ImportParseError):
        parse_bibliography(content, filename=filename)


def test_preview_is_non_mutating_and_commit_promotes_extracts_and_indexes(
    workspace: Path,
) -> None:
    service = ImportService(workspace)
    batch = service.analyze_uploads(
        [("../notes.md", "folder/../notes.md", io.BytesIO(b"# Imported\n\nexact evidence text"))]
    )
    assert batch.status == "preview"
    assert SourceRegistry(workspace).list() == []
    staged = workspace / batch.items[0].candidate.staged_path
    assert staged.is_file()

    committed = service.commit(batch.id, background=False)
    assert committed.status == "completed"
    item = committed.items[0]
    assert item.source_id and item.document_id
    source = SourceRegistry(workspace).get(item.source_id)
    assert source.local is not None
    assert source.local.path.startswith("sources/files/")
    assert str(workspace) not in json.dumps(source.model_dump(mode="json"))
    assert not (workspace / ".researchinfra" / "import-staging" / batch.id).exists()
    assert any(
        result["relative_path"].endswith("text.md")
        for result in service.index.search("exact evidence text")
    )
    audit = (workspace / ".researchinfra" / "audit.jsonl").read_text(encoding="utf-8")
    assert str(workspace) not in audit
    assert "exact evidence text" not in audit
    assert "sources/files/" in audit


def test_imported_source_metadata_is_searchable_and_external_paths_are_redacted(
    workspace: Path,
) -> None:
    service = ImportService(workspace)
    batch = service.analyze_bibliography(
        json.dumps(
            [
                {
                    "id": "searchable",
                    "title": "Indexable discovery",
                    "author": [{"given": "Katherine", "family": "Johnson"}],
                    "issued": {"date-parts": [[2026]]},
                    "container-title": "Research Systems",
                    "DOI": "10.1000/indexable",
                    "abstract": "A uniquely searchable provenance abstract.",
                    "attachments": [{"path": "/Users/researcher/private/paper.pdf"}],
                    "unknown-field": {"kept": True},
                }
            ]
        ),
        filename="library.json",
    )
    assert "/Users/researcher" not in json.dumps(batch.model_dump(mode="json"))
    completed = service.commit(batch.id, background=False)
    source = SourceRegistry(workspace).get(completed.items[0].source_id or "")
    serialized = json.dumps(source.model_dump(mode="json"))
    assert "/Users/researcher" not in serialized
    assert source.raw_metadata["original"]["original"]["unknown-field"] == {"kept": True}
    assert service.index.search("Katherine Johnson", object_type="source")
    assert service.index.search("uniquely searchable provenance", object_type="source")
    assert service.index.search("10.1000/indexable", object_type="source")


def test_upload_limits_cleanup_partial_staging(workspace: Path) -> None:
    service = ImportService(
        workspace,
        limits=ImportLimits(max_file_bytes=4, max_batch_bytes=6, max_items=2),
    )
    with pytest.raises(ImportLimitError, match="file limit"):
        service.analyze_uploads([("large.txt", "large.txt", io.BytesIO(b"12345"))])
    assert not list((workspace / ".researchinfra" / "import-staging").rglob("*.part"))

    with pytest.raises(ImportLimitError, match="batch exceeds"):
        service.analyze_uploads(
            [
                ("one.txt", "one.txt", io.BytesIO(b"1234")),
                ("two.txt", "two.txt", io.BytesIO(b"5678")),
            ]
        )
    with pytest.raises(ImportLimitError, match="at most 2"):
        service.analyze_uploads(
            [(f"{index}.txt", f"{index}.txt", io.BytesIO(b"x")) for index in range(3)]
        )


def test_hash_identifier_and_title_duplicate_signals(workspace: Path) -> None:
    registry = SourceRegistry(workspace)
    first = workspace / "sources" / "first.txt"
    first.write_text("same bytes", encoding="utf-8")
    registry.add(
        str(first),
        title="A Research—Title",
        authors=["Ada Lovelace"],
        year=2024,
        doi="10.1000/example",
        arxiv_id="2401.01234",
        file_sha256="abc",
    )
    detector = DuplicateDetector(registry)
    assert detector.match(ImportCandidate(id="a", file_sha256="abc")).confidence == "high"
    assert detector.match(ImportCandidate(id="b", doi="https://doi.org/10.1000/EXAMPLE"))
    assert detector.match(ImportCandidate(id="c", arxiv_id="https://arxiv.org/pdf/2401.01234.pdf"))
    possible = detector.match(
        ImportCandidate(id="d", title="A Research Title!", authors=["Ada Lovelace"], year=2024)
    )
    assert possible and possible.confidence == "possible"
    assert (
        detector.match(
            ImportCandidate(id="e", title="A Research Title", authors=["Ada Lovelace"], year=2020)
        )
        is None
    )
    assert (
        detector.match(
            ImportCandidate(id="f", title="A Research Title", authors=["Alan Turing"], year=2024)
        )
        is None
    )


def test_conservative_merge_and_distinct_import(workspace: Path) -> None:
    registry = SourceRegistry(workspace)
    existing = registry.add(
        "https://doi.org/10.1000/merge",
        title="Existing title",
        doi="10.1000/merge",
        authors=[],
        tags=["existing"],
    )
    service = ImportService(workspace)
    batch = service.analyze_bibliography(
        "@article{m, title={Replacement title}, author={Ada Lovelace}, "
        "doi={10.1000/MERGE}, year={2024}, keywords={new}}",
        filename="merge.bib",
    )
    candidate = batch.items[0].candidate
    batch = service.update_candidate(
        batch.id,
        candidate.id,
        {"duplicate_action": "merge", "tags": ["new"]},
    )
    merged_batch = service.commit(batch.id, background=False)
    assert merged_batch.items[0].source_id == existing.id
    merged = registry.get(existing.id)
    assert merged.title == "Existing title"
    assert merged.authors == ["Ada Lovelace"]
    assert merged.tags == ["existing", "new"]
    assert merged.raw_metadata["import_provenance"]

    distinct = service.analyze_bibliography(
        "@article{m2, title={Another copy}, doi={10.1000/MERGE}}",
        filename="distinct.bib",
    )
    distinct = service.update_candidate(
        distinct.id,
        distinct.items[0].candidate.id,
        {"duplicate_action": "distinct"},
    )
    service.commit(distinct.id, background=False)
    assert len(registry.list()) == 2


def test_batch_persistence_interruption_and_idempotent_retry(workspace: Path) -> None:
    service = ImportService(workspace)
    batch = service.analyze_uploads([("note.txt", "note.txt", io.BytesIO(b"restart safe text"))])
    data = read_yaml_mapping(workspace / "imports" / "batches" / f"{batch.id}.yaml")
    data["status"] = "processing"
    data["items"][0]["status"] = "registered"
    write_yaml(workspace / "imports" / "batches" / f"{batch.id}.yaml", data)

    restarted = ImportService(workspace)
    recovered = restarted.batches.get(batch.id)
    assert recovered.status == "interrupted"
    assert recovered.items[0].retryable
    finished = restarted.retry(batch.id, background=False)
    assert finished.status == "completed"
    source_id = finished.items[0].source_id
    again = restarted.retry(batch.id, background=False)
    assert again.items[0].source_id == source_id
    assert len(SourceRegistry(workspace).list()) == 1


def test_remote_metadata_only_url_and_bounds(workspace: Path) -> None:
    def fetcher(url: str, max_bytes: int) -> tuple[bytes, str]:
        assert url == "https://example.test/paper"
        assert max_bytes == 32
        return b"<html><title>Safe paper page</title></html>", "text/html"

    service = ImportService(
        workspace,
        limits=ImportLimits(max_remote_bytes=32),
        remote_fetcher=fetcher,
    )
    batch = service.analyze_url("https://example.test/paper")
    assert batch.items[0].candidate.title == "Safe paper page"
    completed = service.commit(batch.id, background=False)
    source = SourceRegistry(workspace).get(completed.items[0].source_id or "")
    assert source.local is None
    assert source.url and source.url.url == "https://example.test/paper"


def test_legacy_source_records_remain_compatible_with_lazy_import_state(
    workspace: Path,
) -> None:
    write_yaml(
        workspace / ".researchinfra" / "sources.yaml",
        {"sources": [{"id": "src-legacy", "target": "https://example.test/legacy"}]},
    )
    legacy = SourceRegistry(workspace).get("src-legacy")
    assert legacy.doi is None
    assert legacy.import_batch_id is None
    service = ImportService(workspace)
    batch = service.analyze_bibliography(
        "@article{new, title={Additive schema import}, year={2026}}",
        filename="new.bib",
    )
    assert batch.status == "preview"
    assert (workspace / "imports" / "batches" / f"{batch.id}.yaml").is_file()
