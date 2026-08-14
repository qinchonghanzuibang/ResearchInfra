"""Rebuildable SQLite/FTS index over a ResearchInfra workspace."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

INDEXED_SUFFIXES = {".yaml", ".yml", ".json", ".md", ".markdown", ".tex", ".bib"}


class WorkspaceIndex:
    """Maintain a derived search index that can always be rebuilt from files."""

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.cache_dir = self.workspace / ".researchinfra" / "cache"
        self.path = self.cache_dir / "index.sqlite3"

    def ensure_fresh(self) -> None:
        current = self.workspace_fingerprint()
        if not self.path.exists() or self._stored_fingerprint() != current:
            self.rebuild()

    def rebuild(self) -> dict[str, Any]:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            dir=self.cache_dir,
            prefix=".index.",
            suffix=".sqlite3",
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        fts_enabled = False
        try:
            with sqlite3.connect(temporary) as connection:
                connection.executescript(
                    """
                    CREATE TABLE documents (
                        row_id INTEGER PRIMARY KEY,
                        object_key TEXT NOT NULL UNIQUE,
                        object_type TEXT NOT NULL,
                        object_id TEXT NOT NULL,
                        title TEXT NOT NULL,
                        content TEXT NOT NULL,
                        relative_path TEXT NOT NULL,
                        project_id TEXT,
                        modified_at REAL NOT NULL
                    );
                    CREATE INDEX idx_documents_object_type ON documents(object_type);
                    CREATE INDEX idx_documents_project_id ON documents(project_id);
                    CREATE INDEX idx_documents_relative_path ON documents(relative_path);
                    CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    """
                )
                try:
                    connection.execute(
                        """
                        CREATE VIRTUAL TABLE documents_fts USING fts5(
                            title, content, object_id, content='documents', content_rowid='row_id'
                        )
                        """
                    )
                except sqlite3.OperationalError:
                    fts_enabled = False
                else:
                    fts_enabled = True

                for entry in self._entries():
                    cursor = connection.execute(
                        """
                        INSERT OR REPLACE INTO documents(
                            object_key, object_type, object_id, title, content,
                            relative_path, project_id, modified_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            entry["object_key"],
                            entry["object_type"],
                            entry["object_id"],
                            entry["title"],
                            entry["content"],
                            entry["relative_path"],
                            entry["project_id"],
                            entry["modified_at"],
                        ),
                    )
                    if fts_enabled:
                        connection.execute(
                            """
                            INSERT INTO documents_fts(rowid, title, content, object_id)
                            VALUES (?, ?, ?, ?)
                            """,
                            (
                                cursor.lastrowid,
                                entry["title"],
                                entry["content"],
                                entry["object_id"],
                            ),
                        )
                metadata = {
                    "fingerprint": self.workspace_fingerprint(),
                    "built_at": datetime.now(timezone.utc).isoformat(),
                    "fts_enabled": "1" if fts_enabled else "0",
                }
                connection.executemany(
                    "INSERT INTO metadata(key, value) VALUES (?, ?)", metadata.items()
                )
                connection.execute("PRAGMA optimize")
                connection.commit()
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)
        return self.status()

    def search(
        self,
        query: str,
        *,
        object_type: str | None = None,
        project_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        self.ensure_fresh()
        clean_query = query.strip()
        if not clean_query:
            return []
        with sqlite3.connect(self.path) as connection:
            connection.row_factory = sqlite3.Row
            fts_enabled = self._metadata(connection).get("fts_enabled") == "1"
            filters: list[str] = []
            parameters: list[Any] = []
            if object_type:
                filters.append("d.object_type = ?")
                parameters.append(object_type)
            if project_id:
                filters.append("d.project_id = ?")
                parameters.append(project_id)
            where = " AND " + " AND ".join(filters) if filters else ""
            if fts_enabled:
                tokens = [token.replace('"', "") for token in clean_query.split() if token]
                match_query = " AND ".join(f'"{token}"*' for token in tokens)
                try:
                    rows = connection.execute(
                        f"""
                        SELECT d.object_type, d.object_id, d.title, d.relative_path,
                               d.project_id,
                               snippet(documents_fts, 1, '<mark>', '</mark>', ' … ', 20) snippet
                        FROM documents_fts
                        JOIN documents d ON d.row_id = documents_fts.rowid
                        WHERE documents_fts MATCH ?{where}
                        ORDER BY bm25(documents_fts)
                        LIMIT ?
                        """,
                        [match_query, *parameters, limit],
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = self._like_search(
                        connection,
                        clean_query,
                        filters=filters,
                        parameters=parameters,
                        limit=limit,
                    )
            else:
                rows = self._like_search(
                    connection,
                    clean_query,
                    filters=filters,
                    parameters=parameters,
                    limit=limit,
                )
        return [
            {
                **dict(row),
                "navigation_target": _navigation_target(row["object_type"], row["object_id"]),
            }
            for row in rows
        ]

    def status(self) -> dict[str, Any]:
        if not self.path.exists():
            return {
                "state": "missing",
                "fts_enabled": False,
                "document_count": 0,
                "built_at": None,
                "fresh": False,
            }
        try:
            with sqlite3.connect(self.path) as connection:
                metadata = self._metadata(connection)
                count = connection.execute("SELECT count(*) FROM documents").fetchone()[0]
        except sqlite3.DatabaseError:
            return {
                "state": "invalid",
                "fts_enabled": False,
                "document_count": 0,
                "built_at": None,
                "fresh": False,
            }
        return {
            "state": "ready",
            "fts_enabled": metadata.get("fts_enabled") == "1",
            "document_count": count,
            "built_at": metadata.get("built_at"),
            "fresh": metadata.get("fingerprint") == self.workspace_fingerprint(),
        }

    def workspace_fingerprint(self) -> str:
        digest = hashlib.sha256()
        for path in self._canonical_files():
            relative = str(path.relative_to(self.workspace))
            try:
                stat = path.stat()
            except OSError:
                # Workspace edits and migration cleanup can remove a file after
                # enumeration. Keep a sentinel so this scan cannot look fresh
                # against the stable post-removal workspace state.
                digest.update(relative.encode("utf-8"))
                digest.update(b"<missing>")
                continue
            digest.update(relative.encode("utf-8"))
            digest.update(str(stat.st_mtime_ns).encode("ascii"))
            digest.update(str(stat.st_size).encode("ascii"))
        return digest.hexdigest()

    def _stored_fingerprint(self) -> str | None:
        if not self.path.exists():
            return None
        try:
            with sqlite3.connect(self.path) as connection:
                return self._metadata(connection).get("fingerprint")
        except sqlite3.DatabaseError:
            return None

    def _metadata(self, connection: sqlite3.Connection) -> dict[str, str]:
        return {key: value for key, value in connection.execute("SELECT key, value FROM metadata")}

    def _canonical_files(self) -> list[Path]:
        files: list[Path] = []
        for path in self.workspace.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in INDEXED_SUFFIXES:
                continue
            relative = path.relative_to(self.workspace)
            if "cache" in relative.parts and ".researchinfra" in relative.parts:
                continue
            if "node_modules" in relative.parts or ".git" in relative.parts:
                continue
            if "paper" in relative.parts and set(relative.parts) & {"builds", "checks"}:
                continue
            if "snapshots" in relative.parts and "sources" in relative.parts:
                continue
            files.append(path)
        return sorted(files)

    def _entries(self) -> Iterator[dict[str, Any]]:
        for path in self._canonical_files():
            relative = str(path.relative_to(self.workspace))
            try:
                content = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            project_id = _project_id_from_path(path, self.workspace)
            modified_at = path.stat().st_mtime
            if "/paper/" in f"/{relative}" and path.suffix.lower() in {
                ".md",
                ".markdown",
                ".tex",
            }:
                for index, section in enumerate(_paper_sections(content, path), start=1):
                    object_id = (
                        "section-index-"
                        + hashlib.sha256(
                            f"{relative}:{section['title']}:{index}".encode()
                        ).hexdigest()[:12]
                    )
                    yield {
                        "object_key": f"paper_section:{object_id}:{relative}",
                        "object_type": "paper_section",
                        "object_id": object_id,
                        "title": section["title"][:300],
                        "content": section["content"],
                        "relative_path": relative,
                        "project_id": project_id,
                        "modified_at": modified_at,
                    }
                continue
            if path.suffix.lower() in {".yaml", ".yml", ".json"}:
                try:
                    data = (
                        json.loads(content)
                        if path.suffix.lower() == ".json"
                        else yaml.safe_load(content)
                    )
                except (json.JSONDecodeError, yaml.YAMLError):
                    data = None
                yielded = False
                for record in _record_mappings(data):
                    object_id = str(
                        record.get("id") or record.get("claim_id") or record.get("key") or path.stem
                    )
                    object_type = _object_type(object_id, relative)
                    title = str(
                        record.get("title") or record.get("name") or record.get("text") or object_id
                    )
                    record_project = record.get("project_id") or project_id
                    record_content = json.dumps(record, default=str, ensure_ascii=False)
                    yield {
                        "object_key": f"{object_type}:{object_id}:{relative}",
                        "object_type": object_type,
                        "object_id": object_id,
                        "title": title[:300],
                        "content": record_content,
                        "relative_path": relative,
                        "project_id": str(record_project) if record_project else None,
                        "modified_at": modified_at,
                    }
                    yielded = True
                if yielded:
                    continue
            object_id = path.stem
            object_type = _object_type(object_id, relative)
            title = _text_title(content, path)
            yield {
                "object_key": f"{object_type}:{object_id}:{relative}",
                "object_type": object_type,
                "object_id": object_id,
                "title": title,
                "content": content,
                "relative_path": relative,
                "project_id": project_id,
                "modified_at": modified_at,
            }

    def _like_search(
        self,
        connection: sqlite3.Connection,
        query: str,
        *,
        filters: list[str],
        parameters: list[Any],
        limit: int,
    ) -> list[sqlite3.Row]:
        where_filters = ["(d.title LIKE ? OR d.content LIKE ? OR d.object_id LIKE ?)", *filters]
        pattern = f"%{query}%"
        return connection.execute(
            f"""
            SELECT d.object_type, d.object_id, d.title, d.relative_path, d.project_id,
                   substr(d.content, 1, 240) snippet
            FROM documents d
            WHERE {" AND ".join(where_filters)}
            ORDER BY d.modified_at DESC
            LIMIT ?
            """,
            [pattern, pattern, pattern, *parameters, limit],
        ).fetchall()


def _record_mappings(data: Any) -> Iterator[dict[str, Any]]:
    if isinstance(data, dict):
        if "id" in data or "claim_id" in data or {"key", "source_id", "bibtex"} <= set(data):
            yield data
        for value in data.values():
            yield from _record_mappings(value)
    elif isinstance(data, list):
        for value in data:
            yield from _record_mappings(value)


def _project_id_from_path(path: Path, workspace: Path) -> str | None:
    parts = path.relative_to(workspace).parts
    if len(parts) >= 2 and parts[0] == "projects":
        return f"project-{parts[1]}"
    return None


def _object_type(object_id: str, relative_path: str) -> str:
    prefixes = {
        "src-": "source",
        "doc-": "document",
        "evidence-": "evidence_span",
        "reading-": "reading",
        "paper-": "paper",
        "idea-": "idea",
        "project-": "project",
        "experiment-": "experiment",
        "run-": "run",
        "metric-": "metric",
        "analysis-": "analysis",
        "table-": "table",
        "figure-": "figure",
        "claim-": "claim",
        "task-": "agent_task",
        "section-": "paper_section",
        "snapshot-": "submission_snapshot",
    }
    if "-concern-" in object_id:
        return "review_concern"
    if object_id.startswith("review-"):
        return "review"
    for prefix, object_type in prefixes.items():
        if object_id.startswith(prefix):
            return object_type
    if "/draft/" in f"/{relative_path}":
        return "draft"
    if relative_path.endswith("/paper/citations.yaml"):
        return "citation_context"
    if "/reviews/" in f"/{relative_path}":
        return "review"
    if "/submissions/snapshots/" in f"/{relative_path}":
        return "submission_snapshot"
    if "/paper/" in f"/{relative_path}":
        return "paper"
    if "/experiments/analyses/" in f"/{relative_path}":
        return "analysis"
    if "/experiments/groups/" in f"/{relative_path}":
        return "run_group"
    if "/experiments/runs/" in f"/{relative_path}" or relative_path.endswith(
        "/experiments/run_registry.yaml"
    ):
        return "run"
    if "/experiments/" in f"/{relative_path}":
        return "experiment"
    if "/tables/" in f"/{relative_path}":
        return "table"
    if "/figures/" in f"/{relative_path}":
        return "figure"
    return "file"


def _text_title(content: str, path: Path) -> str:
    for line in content.splitlines():
        if line.startswith("#"):
            title = line.lstrip("#").strip()
            if title:
                return title[:300]
    return path.stem.replace("-", " ").replace("_", " ").title()


def _paper_sections(content: str, path: Path) -> list[dict[str, str]]:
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
        }
        for index, match in enumerate(matches)
    ]


def _navigation_target(object_type: str, object_id: str) -> str:
    if object_type == "project":
        return f"/projects/{object_id}"
    if object_type in {"claim", "evidence_span"}:
        return f"/projects?focus={object_id}"
    if object_type in {"paper_section", "citation_context", "paper"}:
        return f"/projects?tab=paper&focus={object_id}"
    if object_type in {"review", "review_concern"}:
        return f"/projects?tab=reviews&focus={object_id}"
    if object_type == "submission_snapshot":
        return f"/projects?tab=submission&focus={object_id}"
    if object_type in {"source", "document", "reading", "paper", "idea"}:
        return f"/library?focus={object_id}"
    if object_type == "agent_task":
        return f"/agents?focus={object_id}"
    return f"/search?q={object_id}"
