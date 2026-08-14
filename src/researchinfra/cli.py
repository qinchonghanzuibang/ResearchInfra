"""Command-line interface for ResearchInfra."""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import shlex
import sys
import threading
import webbrowser
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from researchinfra import __version__
from researchinfra.agent_runtime import AgentRuntimeError, AgentRuntimeService
from researchinfra.cards import CardError, IdeaCardService, PaperCardService
from researchinfra.claims import ClaimService
from researchinfra.discovery import (
    DiscoveryError,
    FeedNotFoundError,
    FeedRegistry,
    FeedSyncer,
    Inbox,
    InboxItemNotFoundError,
    SourceEnricher,
)
from researchinfra.documents import (
    DocumentError,
    DocumentExtractor,
    DocumentNotFoundError,
    DocumentStore,
)
from researchinfra.experiment_tracking import ExperimentTracker, ExperimentTrackingError
from researchinfra.extensions import ExtensionManager, ExtensionManagerError
from researchinfra.imports import (
    ImportBatchNotFoundError,
    ImportLimitError,
    ImportParseError,
    ImportRemoteError,
    ImportService,
    ImportServiceError,
)
from researchinfra.lifecycle import (
    LifecycleError,
    MigrationService,
    SyntheticWorkspaceBenchmark,
    WorkspaceBackup,
    WorkspaceDoctor,
)
from researchinfra.mcp_server import run_mcp_server
from researchinfra.model_registry import MODEL_TASKS, ModelRegistry, ModelRegistryError
from researchinfra.models.base import ModelProviderConfigurationError, ModelProviderRequestError
from researchinfra.models.dispatcher import ModelDispatcher, task_for_skill_category
from researchinfra.paper_workspace import PaperWorkspaceError, PaperWorkspaceService
from researchinfra.readings import ReadingError, ReadingService
from researchinfra.remote_execution import (
    RemoteExecutionError,
    RemoteExecutionService,
    RemoteProfileStore,
)
from researchinfra.results import ResultRegistry
from researchinfra.retrieval import RetrievalError, SemanticEvidenceEngine
from researchinfra.schemas import RemoteExecutionProfile
from researchinfra.skills import READING_MODES, SkillError, SkillNotFoundError, SkillRunner
from researchinfra.sources import SourceNotFoundError, SourceRegistry, SourceRegistryError
from researchinfra.submission import SubmissionService
from researchinfra.workflows import (
    DRAFT_SECTIONS,
    TASK_TYPES,
    VENUES,
    AgentTaskService,
    DraftService,
    ExperimentService,
    ProjectNotFoundError,
    ProjectService,
    WorkflowError,
)
from researchinfra.workspace import (
    WorkspaceError,
    WorkspaceExistsError,
    init_workspace,
    require_workspace,
)
from researchinfra.workspace_files import WorkspaceDataError


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI parser."""

    parser = argparse.ArgumentParser(
        prog="researchinfra",
        description="File-first research workspace tooling for humans and AI agents.",
    )
    parser.add_argument("--version", action="version", version=f"researchinfra {__version__}")

    subparsers = parser.add_subparsers(dest="command")
    init_parser = subparsers.add_parser(
        "init",
        help="Create a local ResearchInfra workspace.",
        description="Create a file-first ResearchInfra workspace.",
    )
    init_parser.add_argument("workspace", type=_nonempty, help="Directory to initialize.")
    init_parser.add_argument("--name", type=_nonempty, help="Workspace display name.")
    init_mode = init_parser.add_mutually_exclusive_group()
    init_mode.add_argument(
        "--force",
        action="store_true",
        help="Add only missing workspace files and directories; never overwrite existing files.",
    )
    init_mode.add_argument(
        "--reinitialize",
        action="store_true",
        help="Replace generated configuration and starter files; requires --yes.",
    )
    init_parser.add_argument(
        "--yes",
        action="store_true",
        help="Confirm --reinitialize after reviewing files that will be replaced.",
    )

    ui_parser = subparsers.add_parser(
        "ui",
        help="Launch the local ResearchInfra Workbench.",
        description="Serve the workspace-bound API and bundled Workbench frontend.",
    )
    ui_parser.add_argument(
        "--workspace",
        help="ResearchInfra workspace path. Omit it to open the local launcher.",
    )
    ui_parser.add_argument("--host", default="127.0.0.1", help="Bind host (localhost by default).")
    ui_parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765).")
    ui_parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not open the Workbench in the default browser.",
    )
    ui_parser.add_argument(
        "--reload",
        action="store_true",
        help="Reload the Python server when backend files change.",
    )
    ui_parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Explicitly allow binding to a non-loopback interface.",
    )

    mcp_parser = subparsers.add_parser(
        "mcp", help="Run the local proposal-safe MCP server over stdio."
    )
    mcp_parser.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    plugin_parser = subparsers.add_parser("plugin", help="Manage installed extension plugins.")
    plugin_subparsers = plugin_parser.add_subparsers(dest="plugin_command", required=True)
    for action in ("list", "doctor"):
        child = plugin_subparsers.add_parser(action)
        child.add_argument("--workspace", required=True)
        child.add_argument("--json", action="store_true")
    for action in ("show", "enable", "disable", "test"):
        child = plugin_subparsers.add_parser(action)
        child.add_argument("plugin_id")
        child.add_argument("--workspace", required=True)
        child.add_argument("--json", action="store_true")
    plugin_configure = plugin_subparsers.add_parser(
        "configure", help="Store typed non-secret settings and secret environment references."
    )
    plugin_configure.add_argument("plugin_id")
    plugin_configure.add_argument("--workspace", required=True)
    plugin_configure.add_argument("--workspace-json", default="{}")
    plugin_configure.add_argument("--user-json", default="{}")
    plugin_configure.add_argument(
        "--secret-environment",
        action="append",
        default=[],
        metavar="FIELD=ENV_VAR",
    )
    plugin_configure.add_argument("--json", action="store_true")

    doctor_parser = subparsers.add_parser("doctor", help="Diagnose workspace health read-only.")
    doctor_parser.add_argument("--workspace", required=True)
    doctor_parser.add_argument("--json", action="store_true")

    migrate_parser = subparsers.add_parser("migrate", help="Preview or apply schema migrations.")
    migrate_parser.add_argument("--workspace", required=True)
    migrate_mode = migrate_parser.add_mutually_exclusive_group(required=True)
    migrate_mode.add_argument("--preview", action="store_true")
    migrate_mode.add_argument("--yes", action="store_true", help="Apply after reviewing preview.")
    migrate_mode.add_argument("--recover", action="store_true")
    migrate_parser.add_argument("--json", action="store_true")

    backup_parser = subparsers.add_parser("backup", help="Create a verified portable backup.")
    backup_parser.add_argument("--workspace", required=True)
    backup_parser.add_argument("--output", required=True)
    backup_parser.add_argument("--include-pdfs", action="store_true")
    backup_parser.add_argument("--include-artifacts", action="store_true")
    backup_parser.add_argument("--json", action="store_true")

    restore_parser = subparsers.add_parser("restore", help="Preview or restore a workspace backup.")
    restore_parser.add_argument("archive")
    restore_parser.add_argument("--destination", required=True)
    restore_parser.add_argument("--preview", action="store_true")
    restore_parser.add_argument("--yes", action="store_true", help="Confirm restore.")
    restore_parser.add_argument("--overwrite", action="store_true")
    restore_parser.add_argument("--migrate", action="store_true")
    restore_parser.add_argument("--json", action="store_true")

    benchmark_parser = subparsers.add_parser(
        "benchmark", help="Generate or measure synthetic large-workspace fixtures."
    )
    benchmark_subparsers = benchmark_parser.add_subparsers(dest="benchmark_command", required=True)
    benchmark_generate = benchmark_subparsers.add_parser("generate")
    benchmark_generate.add_argument("--destination", required=True)
    benchmark_generate.add_argument("--scale", type=float, default=1.0)
    benchmark_run = benchmark_subparsers.add_parser("run")
    benchmark_run.add_argument("--workspace", required=True)

    source_parser = subparsers.add_parser("source", help="Manage workspace research sources.")
    source_subparsers = source_parser.add_subparsers(dest="source_command", required=True)
    source_add = source_subparsers.add_parser("add", help="Add a local file or URL source.")
    source_add.add_argument("target", type=_nonempty, help="Local path or URL to register.")
    source_add.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    source_add.add_argument(
        "--type",
        choices=["paper", "blog", "repo", "note", "web", "unknown"],
        default="unknown",
        help="Source type.",
    )
    source_add.add_argument("--title", help="Optional source title.")
    source_add.add_argument(
        "--tags",
        default="",
        help="Comma-separated tags, for example `mllm,data,baseline`.",
    )

    source_list = source_subparsers.add_parser("list", help="List registered sources.")
    source_list.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    source_show = source_subparsers.add_parser("show", help="Show one registered source.")
    source_show.add_argument("source_id", help="Source id to inspect.")
    source_show.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    source_enrich = source_subparsers.add_parser("enrich", help="Enrich source metadata.")
    source_enrich.add_argument("source_id", help="Source id to enrich.")
    source_enrich.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    source_extract = source_subparsers.add_parser("extract", help="Extract source content.")
    source_extract.add_argument("source_id", help="Source id to extract.")
    source_extract.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    source_extract.add_argument(
        "--force",
        action="store_true",
        help="Re-extract even when a document already exists.",
    )

    import_parser = subparsers.add_parser(
        "import", help="Preview and commit research material imports."
    )
    import_subparsers = import_parser.add_subparsers(dest="import_command", required=True)
    import_files = import_subparsers.add_parser("files", help="Import local research files.")
    import_files.add_argument("paths", nargs="+", help="PDF, text, HTML, or bibliography files.")
    import_files.add_argument("--workspace", required=True)
    import_files.add_argument("--yes", action="store_true", help="Commit after preview.")
    import_files.add_argument("--dry-run", action="store_true", help="Preview only.")
    import_files.add_argument("--json", action="store_true", help="Print JSON output.")

    import_bibliography = import_subparsers.add_parser(
        "bibliography", help="Import BibTeX, RIS, CSL JSON, or Zotero JSON."
    )
    import_bibliography.add_argument("path", help="Bibliography export file.")
    import_bibliography.add_argument("--workspace", required=True)
    import_bibliography.add_argument("--yes", action="store_true")
    import_bibliography.add_argument("--dry-run", action="store_true")
    import_bibliography.add_argument("--json", action="store_true")

    import_arxiv = import_subparsers.add_parser("arxiv", help="Import official arXiv metadata.")
    import_arxiv.add_argument("values", nargs="+", help="arXiv identifiers or URLs.")
    import_arxiv.add_argument("--workspace", required=True)
    import_arxiv.add_argument("--metadata-only", action="store_true")
    import_arxiv.add_argument("--yes", action="store_true")
    import_arxiv.add_argument("--dry-run", action="store_true")
    import_arxiv.add_argument("--json", action="store_true")

    import_doi = import_subparsers.add_parser("doi", help="Import Crossref DOI metadata.")
    import_doi.add_argument("values", nargs="+", help="DOIs or DOI URLs.")
    import_doi.add_argument("--workspace", required=True)
    import_doi.add_argument("--download-pdf", action="store_true")
    import_doi.add_argument("--yes", action="store_true")
    import_doi.add_argument("--dry-run", action="store_true")
    import_doi.add_argument("--json", action="store_true")

    import_url = import_subparsers.add_parser("url", help="Import one safe HTTP(S) URL.")
    import_url.add_argument("url")
    import_url.add_argument("--workspace", required=True)
    import_url.add_argument("--download", action="store_true")
    import_url.add_argument("--yes", action="store_true")
    import_url.add_argument("--dry-run", action="store_true")
    import_url.add_argument("--json", action="store_true")

    import_status = import_subparsers.add_parser("status", help="Inspect durable import batches.")
    import_status.add_argument("batch_id", nargs="?")
    import_status.add_argument("--workspace", required=True)
    import_status.add_argument("--json", action="store_true")

    import_retry = import_subparsers.add_parser("retry", help="Retry failed import work.")
    import_retry.add_argument("batch_id")
    import_retry.add_argument("--candidate")
    import_retry.add_argument("--workspace", required=True)
    import_retry.add_argument("--yes", action="store_true", required=True)
    import_retry.add_argument("--json", action="store_true")

    document_parser = subparsers.add_parser("document", help="Inspect extracted documents.")
    document_subparsers = document_parser.add_subparsers(dest="document_command", required=True)
    document_list = document_subparsers.add_parser("list", help="List extracted documents.")
    document_list.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    document_show = document_subparsers.add_parser("show", help="Show extracted document text.")
    document_show.add_argument("document_id", help="Document id.")
    document_show.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    document_show.add_argument("--section", help="Optional section name, such as body or page-1.")

    document_chunks = document_subparsers.add_parser("chunks", help="Show document chunks.")
    document_chunks.add_argument("document_id", help="Document id.")
    document_chunks.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    document_chunks.add_argument("--limit", type=int, default=10, help="Maximum chunks to print.")

    search_parser = subparsers.add_parser(
        "search", help="Search canonical workspace evidence with ranked retrieval."
    )
    search_parser.add_argument("query", type=_nonempty)
    search_parser.add_argument("--workspace", required=True)
    search_parser.add_argument(
        "--mode", choices=("keyword", "semantic", "hybrid"), default="hybrid"
    )
    search_parser.add_argument("--project")
    search_parser.add_argument("--type", dest="object_type")
    search_parser.add_argument("--source")
    search_parser.add_argument("--author")
    search_parser.add_argument("--year", type=int)
    search_parser.add_argument("--tag")
    search_parser.add_argument("--limit", type=int, default=20)
    search_parser.add_argument("--json", action="store_true")

    semantic_parser = subparsers.add_parser(
        "semantic-index", help="Inspect or rebuild the disposable semantic evidence index."
    )
    semantic_subparsers = semantic_parser.add_subparsers(dest="semantic_command", required=True)
    semantic_status = semantic_subparsers.add_parser("status")
    semantic_status.add_argument("--workspace", required=True)
    semantic_rebuild = semantic_subparsers.add_parser("rebuild")
    semantic_rebuild.add_argument("--workspace", required=True)
    semantic_rebuild.add_argument(
        "--lexical-only",
        action="store_true",
        help="Rebuild retrieval units without calling an embedding provider.",
    )

    assistant_parser = subparsers.add_parser(
        "ask", help="Ask a grounded question over workspace evidence."
    )
    assistant_parser.add_argument("question", type=_nonempty)
    assistant_parser.add_argument("--workspace", required=True)
    assistant_parser.add_argument("--project")
    assistant_parser.add_argument(
        "--mode", choices=("keyword", "semantic", "hybrid"), default="hybrid"
    )

    feed_parser = subparsers.add_parser("feed", help="Manage discovery feeds.")
    feed_subparsers = feed_parser.add_subparsers(dest="feed_command", required=True)
    feed_add = feed_subparsers.add_parser("add", help="Add a discovery feed.")
    feed_add.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    feed_add.add_argument("--type", required=True, choices=["arxiv", "rss", "atom", "web"])
    feed_add.add_argument("--name", required=True, type=_nonempty, help="Feed name.")
    feed_add.add_argument("--query", type=_nonempty, help="arXiv query.")
    feed_add.add_argument("--url", type=_nonempty, help="RSS, Atom, or web URL.")
    feed_add.add_argument("--tags", default="", help="Comma-separated tags.")

    feed_list = feed_subparsers.add_parser("list", help="List discovery feeds.")
    feed_list.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    feed_sync = feed_subparsers.add_parser("sync", help="Sync feeds into the inbox.")
    feed_sync.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    feed_sync.add_argument("--feed", help="Optional feed id to sync.")
    feed_sync.add_argument("--limit", type=int, default=20, help="Maximum items per feed.")

    inbox_parser = subparsers.add_parser("inbox", help="Review discovered source candidates.")
    inbox_subparsers = inbox_parser.add_subparsers(dest="inbox_command", required=True)
    inbox_list = inbox_subparsers.add_parser("list", help="List inbox items.")
    inbox_list.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    inbox_list.add_argument("--status", choices=["new", "saved", "skipped"], help="Filter status.")

    inbox_show = inbox_subparsers.add_parser("show", help="Show one inbox item.")
    inbox_show.add_argument("item_id", help="Inbox item id.")
    inbox_show.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    inbox_promote = inbox_subparsers.add_parser("promote", help="Promote inbox item to source.")
    inbox_promote.add_argument("item_id", help="Inbox item id.")
    inbox_promote.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    inbox_skip = inbox_subparsers.add_parser("skip", help="Skip inbox item.")
    inbox_skip.add_argument("item_id", help="Inbox item id.")
    inbox_skip.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    skill_parser = subparsers.add_parser("skill", help="List and run reusable skills.")
    skill_subparsers = skill_parser.add_subparsers(dest="skill_command", required=True)
    skill_list = skill_subparsers.add_parser("list", help="List available skills.")
    skill_list.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    skill_list.add_argument("--category", help="Optional category filter, such as reading.")

    skill_show = skill_subparsers.add_parser("show", help="Show skill metadata and prompt.")
    skill_show.add_argument("skill_name", help="Skill name.")
    skill_show.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    skill_create = skill_subparsers.add_parser("create", help="Create a workspace skill.")
    skill_create.add_argument("skill_name", type=_skill_component, help="Skill name.")
    skill_create.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    skill_create.add_argument(
        "--category",
        default="general",
        type=_skill_component,
        help="Skill category directory, such as reading, writing, or reviewing.",
    )

    skill_run = skill_subparsers.add_parser("run", help="Run a skill against a file or source.")
    skill_run.add_argument("skill_name", help="Skill name.")
    skill_run.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    skill_run.add_argument("--input", required=True, help="Input file path or source id.")
    skill_run.add_argument("--output", help="Optional output file for model response.")
    skill_run.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the rendered prompt instead of calling a model provider.",
    )

    model_parser = subparsers.add_parser("model", help="Inspect model provider configuration.")
    model_subparsers = model_parser.add_subparsers(dest="model_command", required=True)
    model_check = model_subparsers.add_parser("check", help="Check the default model provider.")
    model_check.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    model_list = model_subparsers.add_parser("list", help="List workspace model providers.")
    model_list.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    model_default = model_subparsers.add_parser(
        "set-default", help="Set the default provider/model for a task."
    )
    model_default.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    model_default.add_argument("--task", required=True, choices=MODEL_TASKS)
    model_default.add_argument(
        "--provider", required=True, type=_nonempty, help="Provider id or kind."
    )
    model_default.add_argument("--model", required=True, type=_nonempty, help="Model name.")
    model_test = model_subparsers.add_parser("test", help="Check provider readiness.")
    model_test.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    model_test.add_argument("--task", choices=MODEL_TASKS)

    paper_parser = subparsers.add_parser("paper", help="Create and inspect paper artifacts.")
    paper_subparsers = paper_parser.add_subparsers(dest="paper_command", required=True)
    paper_card = paper_subparsers.add_parser("create-card", help="Create a Paper Card.")
    paper_card.add_argument("source_id", help="Source id to use.")
    paper_card.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    paper_card.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the rendered paper-card prompt instead of writing a card.",
    )
    paper_card.add_argument(
        "--use-content",
        action="store_true",
        help="Include extracted document chunks and evidence instructions.",
    )
    paper_read = paper_subparsers.add_parser("read", help="Read a paper with a built-in mode.")
    paper_read.add_argument("source_id", help="Source id to read.")
    paper_read.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    paper_read.add_argument(
        "--mode",
        choices=READING_MODES,
        default="skim",
        help="Reading mode.",
    )
    paper_read.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the rendered reading prompt instead of writing reading notes.",
    )
    paper_init = paper_subparsers.add_parser("init", help="Initialize a project paper template.")
    paper_init.add_argument("--project", required=True, help="Project id or slug.")
    paper_init.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    paper_init.add_argument("--venue", required=True, choices=VENUES)

    paper_build = paper_subparsers.add_parser("build", help="Build a project paper if TeX exists.")
    paper_build.add_argument("--project", required=True, help="Project id or slug.")
    paper_build.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    paper_build.add_argument("--venue", choices=VENUES)

    paper_check = paper_subparsers.add_parser("check", help="Check paper readiness.")
    paper_check.add_argument("--project", required=True, help="Project id or slug.")
    paper_check.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    paper_check.add_argument("--venue", choices=VENUES)

    paper_package = paper_subparsers.add_parser("package", help="Package local submission files.")
    paper_package.add_argument("--project", required=True, help="Project id or slug.")
    paper_package.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    paper_package.add_argument("--venue", choices=VENUES)
    paper_phase = paper_package.add_mutually_exclusive_group()
    paper_phase.add_argument("--anonymous", action="store_true", help="Package anonymous draft.")
    paper_phase.add_argument("--rebuttal", action="store_true", help="Package rebuttal revision.")
    paper_phase.add_argument(
        "--camera-ready",
        action="store_true",
        help="Package camera-ready files.",
    )
    paper_phase.add_argument("--arxiv", action="store_true", help="Package arXiv files.")
    paper_package.add_argument(
        "--yes", action="store_true", help="Explicitly confirm package creation."
    )

    paper_snapshot = paper_subparsers.add_parser(
        "snapshot", help="Create a fingerprinted submission snapshot."
    )
    paper_snapshot.add_argument("--project", required=True, help="Project id or slug.")
    paper_snapshot.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    paper_snapshot.add_argument(
        "--phase",
        required=True,
        choices=("anonymous_submission", "rebuttal", "camera_ready", "arxiv"),
    )
    paper_snapshot.add_argument("--yes", action="store_true", help="Confirm snapshot creation.")

    review_parser = subparsers.add_parser("review", help="Import and inspect paper reviews.")
    review_subparsers = review_parser.add_subparsers(dest="review_command", required=True)
    review_import = review_subparsers.add_parser("import", help="Preview/import reviewer text.")
    review_import.add_argument("--project", required=True, help="Project id or slug.")
    review_import.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    review_import.add_argument("--reviewer", required=True, help="Non-identifying reviewer label.")
    review_import.add_argument(
        "--file", required=True, help="Safe workspace text/Markdown/JSON path."
    )
    review_import.add_argument("--format", choices=("text", "markdown", "json"), default="text")
    review_import.add_argument(
        "--accept-all",
        action="store_true",
        help="Explicitly accept every previewed concern after inspection.",
    )
    review_status = review_subparsers.add_parser("status", help="List review concerns.")
    review_status.add_argument("--project", required=True, help="Project id or slug.")
    review_status.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    submission_parser = subparsers.add_parser(
        "submission", help="Check or package the evidence-constrained paper."
    )
    submission_subparsers = submission_parser.add_subparsers(
        dest="submission_command", required=True
    )
    submission_check = submission_subparsers.add_parser("check", help="Run consolidated checks.")
    submission_check.add_argument("--project", required=True)
    submission_check.add_argument("--workspace", required=True)
    submission_package = submission_subparsers.add_parser(
        "package", help="Create a confirmed submission package."
    )
    submission_package.add_argument("--project", required=True)
    submission_package.add_argument("--workspace", required=True)
    submission_package.add_argument(
        "--phase",
        required=True,
        choices=("anonymous_submission", "rebuttal", "camera_ready", "arxiv"),
    )
    submission_package.add_argument("--yes", action="store_true")

    idea_parser = subparsers.add_parser("idea", help="Generate research idea artifacts.")
    idea_subparsers = idea_parser.add_subparsers(dest="idea_command", required=True)
    idea_generate = idea_subparsers.add_parser("generate", help="Generate an Idea Card.")
    idea_generate.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    idea_generate.add_argument("--from-paper", required=True, help="Paper Card id.")
    idea_generate.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the rendered idea-card prompt instead of writing a card.",
    )

    project_parser = subparsers.add_parser("project", help="Manage research projects.")
    project_subparsers = project_parser.add_subparsers(dest="project_command", required=True)
    project_create = project_subparsers.add_parser("create", help="Create a project.")
    project_create.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    project_create.add_argument("--name", required=True, type=_nonempty, help="Project name.")
    project_create.add_argument("--from-idea", help="Idea Card id.")
    project_create.add_argument("--from-paper", help="Paper Card id.")
    project_create.add_argument("--from-reading", help="Reading artifact id.")

    project_list = project_subparsers.add_parser("list", help="List projects.")
    project_list.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    project_show = project_subparsers.add_parser("show", help="Show project YAML.")
    project_show.add_argument("project_id", help="Project id or slug.")
    project_show.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    project_status = project_subparsers.add_parser("status", help="Show project status.")
    project_status.add_argument("project_id", help="Project id or slug.")
    project_status.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    project_add_paper = project_subparsers.add_parser("add-paper", help="Link a Paper Card.")
    project_add_paper.add_argument("project_id", help="Project id or slug.")
    project_add_paper.add_argument("paper_id", help="Paper Card id.")
    project_add_paper.add_argument(
        "--workspace", required=True, help="ResearchInfra workspace path."
    )

    project_add_reading = project_subparsers.add_parser(
        "add-reading", help="Link a reading artifact."
    )
    project_add_reading.add_argument("project_id", help="Project id or slug.")
    project_add_reading.add_argument("reading_id", help="Reading artifact id.")
    project_add_reading.add_argument(
        "--workspace", required=True, help="ResearchInfra workspace path."
    )

    experiment_parser = subparsers.add_parser(
        "experiment", help="Plan experiments and record runs."
    )
    experiment_subparsers = experiment_parser.add_subparsers(
        dest="experiment_command", required=True
    )
    experiment_plan = experiment_subparsers.add_parser("plan", help="Create experiment plan.")
    experiment_plan.add_argument("--project", required=True, help="Project id or slug.")
    experiment_plan.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    experiment_plan.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the rendered experiment-plan prompt instead of writing files.",
    )

    experiment_list = experiment_subparsers.add_parser("list", help="List project experiments.")
    experiment_list.add_argument("--project", required=True, help="Project id or slug.")
    experiment_list.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    experiment_run = experiment_subparsers.add_parser("add-run", help="Add a run record.")
    experiment_run.add_argument("--project", required=True, help="Project id or slug.")
    experiment_run.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    experiment_run.add_argument("--experiment", required=True, help="Experiment id.")
    experiment_run.add_argument(
        "--metric",
        action="append",
        default=[],
        help="Metric as name=value. Repeat for multiple metrics.",
    )

    run_parser = subparsers.add_parser("run", help="Execute and inspect reproducible runs.")
    run_subparsers = run_parser.add_subparsers(dest="run_command", required=True)
    run_start = run_subparsers.add_parser("start", help="Launch a confirmed local argv command.")
    run_start.add_argument("--project", required=True)
    run_start.add_argument("--experiment", required=True)
    run_start.add_argument("--workspace", required=True)
    run_start.add_argument("--cwd", required=True, help="Project-relative working directory.")
    run_start.add_argument("--run-id")
    run_start.add_argument("--name")
    run_start.add_argument("--seed", type=int)
    run_start.add_argument("--config", action="append", default=[])
    run_start.add_argument("--metrics", action="append", default=[])
    run_start.add_argument("--artifact", action="append", default=[])
    run_start.add_argument("--wait", action="store_true")
    run_start.add_argument("--capture-patch", action="store_true")
    run_start.add_argument("--yes", action="store_true")
    run_start.add_argument("argv", nargs=argparse.REMAINDER, help="Command argv after `--`.")

    run_status = run_subparsers.add_parser("status", help="Show one canonical run.")
    run_status.add_argument("run_id")
    run_status.add_argument("--project", required=True)
    run_status.add_argument("--workspace", required=True)

    run_logs = run_subparsers.add_parser("logs", help="Tail or search bounded run logs.")
    run_logs.add_argument("run_id")
    run_logs.add_argument("--project", required=True)
    run_logs.add_argument("--workspace", required=True)
    run_logs.add_argument("--stream", choices=("stdout", "stderr"), default="stdout")
    run_logs.add_argument("--limit", type=int, default=200)
    run_logs.add_argument("--search")

    run_cancel = run_subparsers.add_parser("cancel", help="Cancel a running local process group.")
    run_cancel.add_argument("run_id")
    run_cancel.add_argument("--project", required=True)
    run_cancel.add_argument("--workspace", required=True)
    run_cancel.add_argument("--yes", action="store_true")

    run_import = run_subparsers.add_parser("import", help="Preview or import a metric file.")
    run_import.add_argument("path")
    run_import.add_argument("--run-id", required=True)
    run_import.add_argument("--project", required=True)
    run_import.add_argument("--experiment", required=True)
    run_import.add_argument("--workspace", required=True)
    run_import.add_argument("--map", action="append", default=[], metavar="FIELD=COLUMN")
    run_import.add_argument("--artifact", action="append", default=[])
    run_import.add_argument("--yes", action="store_true")

    run_compare = run_subparsers.add_parser("compare", help="Compare run provenance and values.")
    run_compare.add_argument("run_ids", nargs="+")
    run_compare.add_argument("--project", required=True)
    run_compare.add_argument("--workspace", required=True)

    remote_parser = subparsers.add_parser(
        "remote", help="Manage secret-free remote profiles and server-first runs."
    )
    remote_subparsers = remote_parser.add_subparsers(dest="remote_command", required=True)
    remote_profiles = remote_subparsers.add_parser("profiles", help="List remote profiles.")
    remote_profiles.add_argument("--config-dir")
    remote_add = remote_subparsers.add_parser("profile-add", help="Add or update a profile.")
    remote_add.add_argument("--id", required=True)
    remote_add.add_argument("--name", required=True)
    remote_add.add_argument("--host", required=True)
    remote_add.add_argument("--username")
    remote_add.add_argument("--port", type=int)
    remote_add.add_argument("--scheduler", choices=("ssh", "slurm"), default="ssh")
    remote_add.add_argument("--repository-root", required=True)
    remote_add.add_argument("--working-directory")
    remote_add.add_argument("--conda-environment")
    remote_add.add_argument("--partition")
    remote_add.add_argument("--account")
    remote_add.add_argument("--qos")
    remote_add.add_argument("--gres")
    remote_add.add_argument("--config-dir")
    remote_delete = remote_subparsers.add_parser("profile-delete", help="Delete a profile.")
    remote_delete.add_argument("profile_id")
    remote_delete.add_argument("--config-dir")
    remote_test = remote_subparsers.add_parser("test", help="Test a profile connection.")
    remote_test.add_argument("profile_id")
    remote_test.add_argument("--workspace", required=True)
    remote_test.add_argument("--config-dir")
    remote_inspect = remote_subparsers.add_parser(
        "inspect", help="Compare local and remote Git/environment state."
    )
    remote_inspect.add_argument("profile_id")
    remote_inspect.add_argument("--project", required=True)
    remote_inspect.add_argument("--workspace", required=True)
    remote_inspect.add_argument("--config-dir")
    remote_submit = remote_subparsers.add_parser(
        "submit", help="Submit a reviewed direct SSH or remote Slurm run."
    )
    remote_submit.add_argument("--profile", required=True)
    remote_submit.add_argument("--project", required=True)
    remote_submit.add_argument("--experiment", required=True)
    remote_submit.add_argument("--workspace", required=True)
    remote_submit.add_argument("--run-id")
    remote_submit.add_argument("--name")
    remote_submit.add_argument("--seed", type=int)
    remote_submit.add_argument("--metrics", action="append", default=[])
    remote_submit.add_argument("--artifact", action="append", default=[])
    remote_submit.add_argument("--slurm", action="append", default=[], metavar="KEY=VALUE")
    remote_submit.add_argument("--config-dir")
    remote_submit.add_argument("--yes", action="store_true")
    remote_submit.add_argument("argv", nargs=argparse.REMAINDER, help="Command argv after `--`.")
    remote_status = remote_subparsers.add_parser("status", help="Reconcile one remote run.")
    remote_status.add_argument("run_id")
    remote_status.add_argument("--project", required=True)
    remote_status.add_argument("--workspace", required=True)
    remote_status.add_argument("--config-dir")
    remote_logs = remote_subparsers.add_parser("logs", help="Read a bounded remote log tail.")
    remote_logs.add_argument("run_id")
    remote_logs.add_argument("--project", required=True)
    remote_logs.add_argument("--workspace", required=True)
    remote_logs.add_argument("--stream", choices=("stdout", "stderr"), default="stdout")
    remote_logs.add_argument("--limit", type=int, default=200)
    remote_logs.add_argument("--search")
    remote_logs.add_argument("--config-dir")
    remote_cancel = remote_subparsers.add_parser("cancel", help="Cancel a remote run.")
    remote_cancel.add_argument("run_id")
    remote_cancel.add_argument("--project", required=True)
    remote_cancel.add_argument("--workspace", required=True)
    remote_cancel.add_argument("--config-dir")
    remote_cancel.add_argument("--yes", action="store_true")
    remote_artifacts = remote_subparsers.add_parser(
        "artifacts", help="Refresh the remote artifact manifest."
    )
    remote_artifacts.add_argument("run_id")
    remote_artifacts.add_argument("--project", required=True)
    remote_artifacts.add_argument("--workspace", required=True)
    remote_artifacts.add_argument("--config-dir")
    remote_fetch = remote_subparsers.add_parser("fetch", help="Fetch one selected artifact.")
    remote_fetch.add_argument("run_id")
    remote_fetch.add_argument("artifact_id")
    remote_fetch.add_argument("--project", required=True)
    remote_fetch.add_argument("--workspace", required=True)
    remote_fetch.add_argument("--max-bytes", type=int, default=100 * 1024 * 1024)
    remote_fetch.add_argument("--config-dir")
    remote_fetch.add_argument("--yes", action="store_true")
    remote_metrics = remote_subparsers.add_parser(
        "refresh-metrics", help="Refresh explicitly selected remote metric data."
    )
    remote_metrics.add_argument("run_id")
    remote_metrics.add_argument("remote_path")
    remote_metrics.add_argument("--project", required=True)
    remote_metrics.add_argument("--workspace", required=True)
    remote_metrics.add_argument("--config-dir")

    result_parser = subparsers.add_parser("result", help="Inspect project results.")
    result_subparsers = result_parser.add_subparsers(dest="result_command", required=True)
    result_list = result_subparsers.add_parser("list", help="List run-grounded results.")
    result_list.add_argument("--project", required=True, help="Project id or slug.")
    result_list.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    result_summary = result_subparsers.add_parser("summarize", help="Write result summary.")
    result_summary.add_argument("--project", required=True, help="Project id or slug.")
    result_summary.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    result_analyze = result_subparsers.add_parser(
        "analyze", help="Create a durable selected-run analysis."
    )
    result_analyze.add_argument("--project", required=True)
    result_analyze.add_argument("--workspace", required=True)
    result_analyze.add_argument("--id", required=True)
    result_analyze.add_argument("--title", required=True)
    result_analyze.add_argument("--metric", required=True)
    result_analyze.add_argument("--run", action="append", required=True)
    result_analyze.add_argument("--group-by", action="append", default=[])

    result_table = result_subparsers.add_parser(
        "table", help="Generate Markdown, CSV, and LaTeX from an analysis."
    )
    result_table.add_argument("--project", required=True)
    result_table.add_argument("--workspace", required=True)
    result_table.add_argument("--analysis", required=True)
    result_table.add_argument("--id", required=True)
    result_table.add_argument("--title", required=True)

    result_figure = result_subparsers.add_parser(
        "figure", help="Generate a provenance-bearing matplotlib figure."
    )
    result_figure.add_argument("--project", required=True)
    result_figure.add_argument("--workspace", required=True)
    result_figure.add_argument("--analysis", required=True)
    result_figure.add_argument("--id", required=True)
    result_figure.add_argument("--title", required=True)
    result_figure.add_argument(
        "--type", choices=("line", "bar", "scatter", "errorbar"), default="errorbar"
    )

    table_parser = subparsers.add_parser("table", help="Create project tables.")
    table_subparsers = table_parser.add_subparsers(dest="table_command", required=True)
    table_create = table_subparsers.add_parser("create", help="Create a table.")
    table_create.add_argument("--project", required=True, help="Project id or slug.")
    table_create.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    table_create.add_argument(
        "--from-runs",
        action="store_true",
        help="Create the table from explicit run records.",
    )

    figure_parser = subparsers.add_parser("figure", help="Create project figure records.")
    figure_subparsers = figure_parser.add_subparsers(dest="figure_command", required=True)
    figure_create = figure_subparsers.add_parser("create", help="Create a figure record.")
    figure_create.add_argument("--project", required=True, help="Project id or slug.")
    figure_create.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    figure_create.add_argument("--title", required=True, type=_nonempty, help="Figure title.")

    claim_parser = subparsers.add_parser("claim", help="Check claim evidence.")
    claim_subparsers = claim_parser.add_subparsers(dest="claim_command", required=True)
    claim_list = claim_subparsers.add_parser("list", help="List project claims.")
    claim_list.add_argument("--project", required=True, help="Project id or slug.")
    claim_list.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    claim_check = claim_subparsers.add_parser("check", help="Check project or draft claims.")
    claim_check.add_argument("--project", required=True, help="Project id or slug.")
    claim_check.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    claim_check.add_argument("--draft", help="Optional Markdown or LaTeX draft path.")
    claim_check.add_argument("--dry-run", action="store_true", help="Print report without writing.")

    draft_parser = subparsers.add_parser("draft", help="Plan evidence-gated drafts.")
    draft_subparsers = draft_parser.add_subparsers(dest="draft_command", required=True)
    draft_outline = draft_subparsers.add_parser("outline", help="Create a draft outline.")
    draft_outline.add_argument("--project", required=True, help="Project id or slug.")
    draft_outline.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    draft_outline.add_argument("--venue", choices=VENUES, help="Target venue.")
    draft_outline.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the rendered outline prompt instead of writing files.",
    )

    draft_section = draft_subparsers.add_parser("section", help="Create a section scaffold.")
    draft_section.add_argument("--project", required=True, help="Project id or slug.")
    draft_section.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    draft_section.add_argument("--section", required=True, choices=DRAFT_SECTIONS)
    draft_section.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the rendered section prompt instead of writing files.",
    )

    agent_parser = subparsers.add_parser("agent", help="Manage agent task specs.")
    agent_subparsers = agent_parser.add_subparsers(dest="agent_command", required=True)
    agent_task = agent_subparsers.add_parser("task", help="Manage project agent tasks.")
    agent_task_subparsers = agent_task.add_subparsers(dest="agent_task_command", required=True)
    agent_task_create = agent_task_subparsers.add_parser("create", help="Create an agent task.")
    agent_task_create.add_argument("--project", required=True, help="Project id or slug.")
    agent_task_create.add_argument(
        "--workspace", required=True, help="ResearchInfra workspace path."
    )
    agent_task_create.add_argument("--type", required=True, choices=TASK_TYPES)
    agent_task_create.add_argument("--title", required=True, type=_nonempty, help="Task title.")

    agent_task_list = agent_task_subparsers.add_parser("list", help="List agent tasks.")
    agent_task_list.add_argument("--project", required=True, help="Project id or slug.")
    agent_task_list.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    agent_task_show = agent_task_subparsers.add_parser("show", help="Show agent task YAML.")
    agent_task_show.add_argument("task_id", help="Agent task id.")
    agent_task_show.add_argument("--project", required=True, help="Project id or slug.")
    agent_task_show.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")

    agent_run = agent_subparsers.add_parser("run", help="Run an agent task through a safe backend.")
    agent_run.add_argument("task_id", help="Agent task id.")
    agent_run.add_argument("--project", required=True, help="Project id or slug.")
    agent_run.add_argument("--workspace", required=True, help="ResearchInfra workspace path.")
    agent_run.add_argument(
        "--backend",
        required=True,
        help="Configured backend id (manual, shell, codex, claude-code, api, or openhands).",
    )
    agent_run.add_argument("--dry-run", action="store_true", help="Print actions without writing.")
    agent_run.add_argument(
        "--format",
        choices=("markdown", "yaml"),
        default="markdown",
        help="Output format for manual task instructions.",
    )
    agent_run.add_argument(
        "--yes",
        action="store_true",
        help="Approve task-declared shell commands.",
    )

    agent_create = agent_subparsers.add_parser(
        "create", help="Create a durable task in the research-agent DAG."
    )
    agent_create.add_argument("--project", required=True)
    agent_create.add_argument("--workspace", required=True)
    agent_create.add_argument("--type", required=True)
    agent_create.add_argument("--title", required=True, type=_nonempty)
    agent_create.add_argument("--backend", default="manual")
    agent_create.add_argument("--prompt")
    agent_create.add_argument("--depends-on", action="append", default=[])
    agent_create.add_argument("--priority", type=int, default=50)
    agent_create.add_argument("--repository")
    agent_create.add_argument("--base-branch")
    agent_create.add_argument("--verify", action="append", default=[])
    agent_create.add_argument("--expected-output", action="append", default=[])
    agent_create.add_argument("--context-file", action="append", default=[])

    agent_plan = agent_subparsers.add_parser(
        "plan", help="Validate and print a proposed task DAG without executing it."
    )
    agent_plan.add_argument("--project", required=True)
    agent_plan.add_argument("--workspace", required=True)
    agent_plan.add_argument("--goal", required=True, type=_nonempty)
    agent_plan.add_argument("--file", required=True, help="YAML or JSON list of proposed tasks.")

    agent_list = agent_subparsers.add_parser("list", help="List durable agent tasks.")
    agent_list.add_argument("--project", required=True)
    agent_list.add_argument("--workspace", required=True)

    agent_show = agent_subparsers.add_parser("show", help="Show a durable agent task.")
    agent_show.add_argument("task_id")
    agent_show.add_argument("--project", required=True)
    agent_show.add_argument("--workspace", required=True)

    agent_cancel = agent_subparsers.add_parser("cancel", help="Cancel an active task.")
    agent_cancel.add_argument("task_id")
    agent_cancel.add_argument("--project", required=True)
    agent_cancel.add_argument("--workspace", required=True)
    agent_cancel.add_argument("--propagate", action="store_true", default=None)

    agent_retry = agent_subparsers.add_parser("retry", help="Retry a failed task.")
    agent_retry.add_argument("task_id")
    agent_retry.add_argument("--project", required=True)
    agent_retry.add_argument("--workspace", required=True)
    agent_retry.add_argument("--instruction")
    agent_retry.add_argument("--refresh-context", action="store_true")
    agent_retry.add_argument("--wait", action="store_true")
    agent_retry.add_argument("--yes", action="store_true")

    for decision in ("approve", "reject"):
        approval = agent_subparsers.add_parser(
            decision, help=f"{decision.title()} a hash-bound gate."
        )
        approval.add_argument("approval_id")
        approval.add_argument("--project", required=True)
        approval.add_argument("--workspace", required=True)
        approval.add_argument("--hash", required=True, dest="expected_hash")
        approval.add_argument("--note")
        approval.add_argument("--yes", action="store_true")

    agent_logs = agent_subparsers.add_parser("logs", help="Read a redacted bounded attempt log.")
    agent_logs.add_argument("attempt_id")
    agent_logs.add_argument("--project", required=True)
    agent_logs.add_argument("--workspace", required=True)
    agent_logs.add_argument("--tail-bytes", type=int, default=100_000)

    agent_diff = agent_subparsers.add_parser("diff", help="Show a proposed coding patch.")
    agent_diff.add_argument("patch_id")
    agent_diff.add_argument("--project", required=True)
    agent_diff.add_argument("--workspace", required=True)

    agent_verify = agent_subparsers.add_parser("verify", help="Run declared task verification.")
    agent_verify.add_argument("task_id")
    agent_verify.add_argument("--attempt")
    agent_verify.add_argument("--project", required=True)
    agent_verify.add_argument("--workspace", required=True)

    agent_backend = agent_subparsers.add_parser("backend", help="Inspect agent backends.")
    agent_backend_subparsers = agent_backend.add_subparsers(
        dest="agent_backend_command", required=True
    )
    for action in ("list", "test"):
        backend_action = agent_backend_subparsers.add_parser(action)
        backend_action.add_argument("--workspace", required=True)
        if action == "test":
            backend_action.add_argument("backend_id")

    return parser


def run(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return a process exit code."""

    try:
        return _run(argv)
    except WorkspaceDataError as exc:
        return _error(str(exc), code=2)
    except ValidationError as exc:
        return _error(_validation_error(exc), code=2)


def _run(argv: Sequence[str] | None = None) -> int:
    """Dispatch parsed CLI arguments while keeping validation failures user-facing."""

    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)

    workspace_free_command = args.command == "remote" and args.remote_command in {
        "profiles",
        "profile-add",
        "profile-delete",
    }
    workspace_free_command = (
        workspace_free_command
        or args.command == "restore"
        or (args.command == "benchmark" and args.benchmark_command == "generate")
    )
    if args.command and args.command not in {"init", "ui"} and not workspace_free_command:
        workspace = getattr(args, "workspace", None)
        if not isinstance(workspace, str) or not workspace.strip():
            return _error("`--workspace` must not be empty.", code=2)
        try:
            require_workspace(workspace)
        except WorkspaceError as exc:
            return _error(str(exc), code=2)

    if args.command == "init":
        try:
            result = init_workspace(
                args.workspace,
                name=args.name,
                force=args.force,
                reinitialize=args.reinitialize,
                yes=args.yes,
            )
        except (WorkspaceExistsError, WorkspaceError) as exc:
            return _error(str(exc), code=2)

        print(f"Initialized ResearchInfra workspace at {result.path}")
        if result.config_written:
            print(f"Wrote config: {result.config_path}")
        else:
            print(f"Preserved config: {result.config_path}")
        return 0

    if args.command == "source":
        return _run_source(args)

    if args.command == "import":
        return _run_import(args)

    if args.command == "ui":
        return _run_ui(args)

    if args.command == "mcp":
        run_mcp_server(args.workspace)
        return 0

    if args.command == "plugin":
        return _run_plugin(args)

    if args.command == "doctor":
        return _run_doctor(args)

    if args.command == "migrate":
        return _run_migrate(args)

    if args.command == "backup":
        return _run_backup(args)

    if args.command == "restore":
        return _run_restore(args)

    if args.command == "benchmark":
        return _run_benchmark(args)

    if args.command == "feed":
        return _run_feed(args)

    if args.command == "inbox":
        return _run_inbox(args)

    if args.command == "document":
        return _run_document(args)

    if args.command in {"search", "semantic-index", "ask"}:
        return _run_retrieval(args)

    if args.command == "skill":
        return _run_skill(args)

    if args.command == "model":
        return _run_model(args)

    if args.command == "paper":
        return _run_paper(args)

    if args.command == "review":
        return _run_review(args)

    if args.command == "submission":
        return _run_submission(args)

    if args.command == "idea":
        return _run_idea(args)

    if args.command == "project":
        return _run_project(args)

    if args.command == "experiment":
        return _run_experiment(args)

    if args.command == "run":
        return _run_run(args)

    if args.command == "remote":
        return _run_remote(args)

    if args.command == "result":
        return _run_result(args)

    if args.command == "table":
        return _run_table(args)

    if args.command == "figure":
        return _run_figure(args)

    if args.command == "claim":
        return _run_claim(args)

    if args.command == "draft":
        return _run_draft(args)

    if args.command == "agent":
        return _run_agent(args)

    parser.print_help()
    return 0


def _print_result(value: Any, *, as_json: bool = False) -> None:
    print(
        json.dumps(value, indent=2, sort_keys=True)
        if as_json
        else yaml.safe_dump(value, sort_keys=False).strip()
    )


def _run_plugin(args: argparse.Namespace) -> int:
    manager = ExtensionManager(
        args.workspace,
        preferences_dir=os.environ.get("RESEARCHINFRA_PREFERENCES_DIR") or None,
    )
    try:
        if args.plugin_command == "list":
            result: Any = manager.list()
        elif args.plugin_command == "show":
            result = manager.show(args.plugin_id)
        elif args.plugin_command == "enable":
            result = manager.enable(args.plugin_id)
        elif args.plugin_command == "disable":
            result = manager.disable(args.plugin_id)
        elif args.plugin_command == "test":
            result = manager.test(args.plugin_id)
        elif args.plugin_command == "configure":
            workspace_values = json.loads(args.workspace_json)
            user_values = json.loads(args.user_json)
            if not isinstance(workspace_values, dict) or not isinstance(user_values, dict):
                raise ExtensionManagerError("Plugin configuration JSON must contain objects.")
            environment = {}
            for item in args.secret_environment:
                if "=" not in item:
                    raise ExtensionManagerError(
                        "Secret environment references must use FIELD=ENV_VAR."
                    )
                key, value = item.split("=", 1)
                environment[key] = value
            result = manager.configure(
                args.plugin_id,
                workspace=workspace_values,
                user=user_values,
                secret_environment=environment,
            )
        elif args.plugin_command == "doctor":
            result = manager.doctor()
        else:  # pragma: no cover - argparse guards the command
            return _error("Unknown plugin command.", code=2)
    except (ExtensionManagerError, json.JSONDecodeError) as exc:
        return _error(str(exc), code=2)
    _print_result(result, as_json=args.json)
    if args.plugin_command == "test" and isinstance(result, dict):
        return 0 if result.get("state") == "ready" else 2
    return 0


def _run_doctor(args: argparse.Namespace) -> int:
    result = WorkspaceDoctor(
        args.workspace,
        preferences_dir=os.environ.get("RESEARCHINFRA_PREFERENCES_DIR") or None,
    ).run()
    _print_result(result, as_json=args.json)
    return 2 if result["status"] == "error" else 0


def _run_migrate(args: argparse.Namespace) -> int:
    service = MigrationService(args.workspace)
    try:
        result = (
            service.preview()
            if args.preview
            else service.recover()
            if args.recover
            else service.migrate()
        )
    except LifecycleError as exc:
        return _error(str(exc), code=2)
    _print_result(result, as_json=args.json)
    return 0


def _run_backup(args: argparse.Namespace) -> int:
    try:
        result = WorkspaceBackup(args.workspace).create(
            args.output,
            include_pdfs=args.include_pdfs,
            include_artifacts=args.include_artifacts,
        )
    except LifecycleError as exc:
        return _error(str(exc), code=2)
    _print_result(result, as_json=args.json)
    return 0


def _run_restore(args: argparse.Namespace) -> int:
    try:
        if args.preview or not args.yes:
            result = WorkspaceBackup.inspect(args.archive, args.destination)
        else:
            result = WorkspaceBackup.restore(
                args.archive,
                args.destination,
                overwrite=args.overwrite,
                migrate=args.migrate,
            )
    except LifecycleError as exc:
        return _error(str(exc), code=2)
    _print_result(result, as_json=args.json)
    if not args.preview and not args.yes:
        print("Preview only. Re-run with --yes after reviewing conflicts.")
    return 0


def _run_benchmark(args: argparse.Namespace) -> int:
    try:
        result = (
            SyntheticWorkspaceBenchmark.generate(args.destination, scale=args.scale)
            if args.benchmark_command == "generate"
            else SyntheticWorkspaceBenchmark.run(args.workspace)
        )
    except LifecycleError as exc:
        return _error(str(exc), code=2)
    _print_result(result, as_json=True)
    return 0


def _run_ui(args: argparse.Namespace) -> int:
    if not 1 <= args.port <= 65535:
        return _error("`--port` must be between 1 and 65535.", code=2)
    if not _is_loopback_host(args.host) and not args.allow_remote:
        return _error(
            "Refusing a non-loopback bind. Add --allow-remote only after reviewing "
            "the local-network security implications.",
            code=2,
        )
    if not _is_loopback_host(args.host) and not args.workspace:
        return _error(
            "Non-loopback binding requires an explicit --workspace; launcher mode is local-only.",
            code=2,
        )
    if args.workspace:
        try:
            require_workspace(args.workspace)
        except WorkspaceError as exc:
            return _error(str(exc), code=2)
    try:
        import uvicorn

        from researchinfra.web import create_app
    except ImportError:
        return _error(
            "Workbench dependencies are not installed. Install the UI extra with "
            '`uv pip install --python "$CONDA_PREFIX/bin/python" -e ".[ui]"`.',
            code=2,
        )

    url_host = "127.0.0.1" if args.host in {"0.0.0.0", "::"} else args.host
    url = f"http://{url_host}:{args.port}"
    if not args.no_open:
        threading.Timer(0.8, webbrowser.open, args=(url,)).start()
    if args.reload:
        os.environ["RESEARCHINFRA_WORKSPACE"] = str(args.workspace or "")
        os.environ["RESEARCHINFRA_LAUNCHER_ENABLED"] = "1" if _is_loopback_host(args.host) else "0"
        os.environ["RESEARCHINFRA_EXECUTION_ENABLED"] = "1" if _is_loopback_host(args.host) else "0"
        uvicorn.run(
            "researchinfra.web.dev:create_app_from_env",
            factory=True,
            host=args.host,
            port=args.port,
            reload=True,
        )
    else:
        uvicorn.run(
            create_app(
                args.workspace,
                launcher_enabled=_is_loopback_host(args.host),
                execution_enabled=_is_loopback_host(args.host),
                preferences_dir=os.environ.get("RESEARCHINFRA_PREFERENCES_DIR") or None,
            ),
            host=args.host,
            port=args.port,
        )
    return 0


def _is_loopback_host(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _run_retrieval(args: argparse.Namespace) -> int:
    engine = SemanticEvidenceEngine(args.workspace)
    try:
        if args.command == "search":
            result = engine.search(
                args.query,
                mode=args.mode,
                project_id=args.project,
                source_id=args.source,
                object_type=args.object_type,
                author=args.author,
                year=args.year,
                tag=args.tag,
                limit=args.limit,
            )
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                for warning in result["warnings"]:
                    print(f"Warning: {warning}", file=sys.stderr)
                for item in result["items"]:
                    print(
                        f"{item['combined_rank']}\t{item['object_type']}\t"
                        f"{item['title']}\t{item['navigation_target']}"
                    )
            return 0
        if args.command == "semantic-index":
            result = (
                engine.status()
                if args.semantic_command == "status"
                else engine.rebuild_lexical()
                if args.lexical_only
                else engine.rebuild_semantic()
            )
            print(yaml.safe_dump(result, sort_keys=False).strip())
            return 0
        answer = engine.ask(
            args.question,
            project_id=args.project,
            mode=args.mode,
        )
        print(yaml.safe_dump(answer.model_dump(mode="json"), sort_keys=False).strip())
        return 0
    except RetrievalError as exc:
        return _error(str(exc), code=2)


def _run_source(args: argparse.Namespace) -> int:
    registry = SourceRegistry(args.workspace)
    if args.source_command == "add":
        try:
            source = registry.add(
                args.target,
                source_type=args.type,
                title=args.title,
                tags=_parse_tags(args.tags),
            )
        except SourceRegistryError as exc:
            return _error(str(exc), code=2)
        print(f"Added source: {source.id}")
        print(f"Title: {source.title or '(untitled)'}")
        print(f"Target: {source.target}")
        return 0

    if args.source_command == "list":
        sources = registry.list()
        if not sources:
            print("No sources registered.")
            return 0
        for source in sources:
            title = source.title or "(untitled)"
            print(f"{source.id}\t{source.source_type}\t{title}\t{source.target}")
        return 0

    if args.source_command == "show":
        try:
            source = registry.get(args.source_id)
        except SourceNotFoundError as exc:
            return _error(str(exc), code=2)
        print(yaml.safe_dump(source.model_dump(mode="json"), sort_keys=False).strip())
        return 0

    if args.source_command == "enrich":
        try:
            source = SourceEnricher(args.workspace).enrich(args.source_id)
        except (DiscoveryError, SourceNotFoundError) as exc:
            return _error(str(exc), code=2)
        print(f"Enriched source: {source.id}")
        print(yaml.safe_dump(source.model_dump(mode="json"), sort_keys=False).strip())
        return 0

    if args.source_command == "extract":
        try:
            document = DocumentExtractor(args.workspace).extract(args.source_id, force=args.force)
        except (DocumentError, SourceNotFoundError) as exc:
            return _error(str(exc), code=2)
        print(f"Extracted document: {document.id}")
        print(f"Status: {document.extraction_status}")
        print(f"Text: {document.text_path}")
        print(f"Metadata: {document.metadata_path}")
        if document.warnings:
            print("Warnings:")
            for warning in document.warnings:
                print(f"- {warning}")
        return 0

    return _error("source requires a subcommand: add, list, show, enrich, or extract", code=2)


def _run_import(args: argparse.Namespace) -> int:
    service = ImportService(args.workspace)
    try:
        if args.import_command == "status":
            if args.batch_id:
                batches = [service.batches.get(args.batch_id)]
            else:
                batches = service.batches.list()
            if args.json:
                print(
                    json.dumps(
                        [batch.model_dump(mode="json") for batch in batches],
                        indent=2,
                    )
                )
            elif not batches:
                print("No import batches recorded.")
            else:
                for batch in batches:
                    print(
                        f"{batch.id}\t{batch.status}\t{batch.imported_count} imported\t"
                        f"{batch.failed_count} failed\t{batch.source_descriptor}"
                    )
            return 0

        if args.import_command == "retry":
            batch = service.retry(
                args.batch_id,
                candidate_id=args.candidate,
                background=False,
            )
            return _print_import_batch(batch, as_json=args.json)

        if args.import_command == "files":
            batch = service.analyze_files(args.paths)
        elif args.import_command == "bibliography":
            batch = service.analyze_files([args.path])
        elif args.import_command == "arxiv":
            batch = service.analyze_arxiv(
                args.values,
                download_pdf=not args.metadata_only,
            )
        elif args.import_command == "doi":
            batch = service.analyze_dois(
                args.values,
                download_pdf=args.download_pdf,
            )
        elif args.import_command == "url":
            batch = service.analyze_url(args.url, download=args.download)
        else:
            return _error("Unknown import subcommand.", code=2)

        if args.yes and not args.dry_run:
            batch = service.commit(batch.id, background=False)
        result = _print_import_batch(batch, as_json=args.json)
        if not args.yes or args.dry_run:
            print("Preview only; rerun with --yes to commit selected candidates.")
        return result
    except (
        ImportBatchNotFoundError,
        ImportLimitError,
        ImportParseError,
        ImportRemoteError,
        ImportServiceError,
        OSError,
    ) as exc:
        return _error(str(exc), code=2)


def _print_import_batch(batch: object, *, as_json: bool) -> int:
    from researchinfra.schemas import ImportBatch

    item = ImportBatch.model_validate(batch)
    if as_json:
        print(json.dumps(item.model_dump(mode="json"), indent=2))
    else:
        print(f"Import batch: {item.id}")
        print(f"Status: {item.status}")
        print(
            f"Candidates: {item.candidate_count}; duplicates: {item.duplicate_count}; "
            f"imported: {item.imported_count}; skipped: {item.skipped_count}; "
            f"failed: {item.failed_count}"
        )
        for state in item.items:
            candidate = state.candidate
            duplicate = (
                f"; duplicate={candidate.duplicate.source_id} ({candidate.duplicate.confidence})"
                if candidate.duplicate
                else ""
            )
            print(
                f"- {candidate.id}: {candidate.title or '(untitled)'} [{state.status}]{duplicate}"
            )
    return 1 if item.status == "failed" else 0


def _run_document(args: argparse.Namespace) -> int:
    store = DocumentStore(args.workspace)
    if args.document_command == "list":
        documents = store.list()
        if not documents:
            print("No documents extracted.")
            return 0
        for document in documents:
            print(
                f"{document.id}\t{document.source_id}\t{document.content_type}\t"
                f"{document.extraction_status}\t{document.title or '(untitled)'}"
            )
        return 0

    if args.document_command == "show":
        try:
            document = store.get(args.document_id)
            text = store.read_text(document)
        except DocumentNotFoundError as exc:
            return _error(str(exc), code=2)
        if args.section:
            section = next((item for item in document.sections if item.name == args.section), None)
            if section is None:
                return _error(f"Section not found: {args.section}", code=2)
            start = section.start_char or 0
            end = section.end_char if section.end_char is not None else len(text)
            print(text[start:end].strip())
        else:
            print(text)
        return 0

    if args.document_command == "chunks":
        try:
            document = store.get(args.document_id)
        except DocumentNotFoundError as exc:
            return _error(str(exc), code=2)
        for chunk in document.chunks[: args.limit]:
            print(f"{chunk.id}\tsection={chunk.section or 'body'}")
            print(chunk.text)
            print("")
        return 0

    return _error("document requires a subcommand: list, show, or chunks", code=2)


def _run_feed(args: argparse.Namespace) -> int:
    registry = FeedRegistry(args.workspace)
    if args.feed_command == "add":
        try:
            feed = registry.add(
                name=args.name,
                feed_type=args.type,
                query=args.query,
                url=args.url,
                tags=_parse_tags(args.tags),
            )
        except DiscoveryError as exc:
            return _error(str(exc), code=2)
        print(f"Added feed: {feed.id}")
        print(f"Name: {feed.name}")
        print(f"Type: {feed.type}")
        return 0

    if args.feed_command == "list":
        feeds = registry.list()
        if not feeds:
            print("No feeds configured.")
            return 0
        for feed in feeds:
            target = feed.query or feed.url or ""
            synced = feed.last_synced_at.isoformat() if feed.last_synced_at else "never"
            print(f"{feed.id}\t{feed.type}\t{feed.name}\t{target}\tlast_synced={synced}")
        return 0

    if args.feed_command == "sync":
        try:
            added = FeedSyncer(args.workspace).sync(feed_id=args.feed, limit=args.limit)
        except (DiscoveryError, FeedNotFoundError) as exc:
            return _error(str(exc), code=2)
        print(f"Added inbox items: {len(added)}")
        for item in added:
            print(f"{item.id}\t{item.type}\t{item.title}\t{item.url}")
        return 0

    return _error("feed requires a subcommand: add, list, or sync", code=2)


def _run_inbox(args: argparse.Namespace) -> int:
    inbox = Inbox(args.workspace)
    if args.inbox_command == "list":
        items = inbox.list(status=args.status)
        if not items:
            print("No inbox items.")
            return 0
        for item in items:
            print(f"{item.id}\t{item.status}\t{item.type}\t{item.title}\t{item.url}")
        return 0

    if args.inbox_command == "show":
        try:
            item = inbox.get(args.item_id)
        except InboxItemNotFoundError as exc:
            return _error(str(exc), code=2)
        print(yaml.safe_dump(item.model_dump(mode="json"), sort_keys=False).strip())
        return 0

    if args.inbox_command == "promote":
        try:
            source = inbox.promote(args.item_id)
        except (InboxItemNotFoundError, SourceNotFoundError) as exc:
            return _error(str(exc), code=2)
        print(f"Promoted inbox item: {args.item_id}")
        print(f"Source: {source.id}")
        print(f"Target: {source.target}")
        return 0

    if args.inbox_command == "skip":
        try:
            item = inbox.skip(args.item_id)
        except InboxItemNotFoundError as exc:
            return _error(str(exc), code=2)
        print(f"Skipped inbox item: {item.id}")
        return 0

    return _error("inbox requires a subcommand: list, show, promote, or skip", code=2)


def _run_skill(args: argparse.Namespace) -> int:
    runner = SkillRunner(args.workspace)
    if args.skill_command == "list":
        for skill in runner.list(category=args.category):
            print(f"{skill.name}\t{skill.category}\t{skill.origin}\t{skill.description}")
        return 0

    if args.skill_command == "show":
        try:
            skill = runner.get(args.skill_name)
        except SkillNotFoundError as exc:
            return _error(str(exc), code=2)
        print(yaml.safe_dump(skill.model_dump(mode="json"), sort_keys=False).strip())
        return 0

    if args.skill_command == "create":
        try:
            yaml_path, prompt_path = runner.create(args.skill_name, category=args.category)
        except SkillError as exc:
            return _error(str(exc), code=2)
        print(f"Created skill: {args.skill_name}")
        print(f"Metadata: {yaml_path}")
        print(f"Prompt: {prompt_path}")
        return 0

    if args.skill_command == "run":
        try:
            skill = runner.get(args.skill_name)
            prompt = runner.render(args.skill_name, args.input)
        except (SkillNotFoundError, SourceNotFoundError) as exc:
            return _error(str(exc), code=2)
        if args.dry_run:
            print(prompt)
            return 0

        try:
            provider = ModelDispatcher(args.workspace).provider_for_task(
                task_for_skill_category(skill.category)
            )
            if provider is None:
                return _error(
                    "No enabled model default is configured for this skill. Use "
                    "`researchinfra model set-default` or rerun with --dry-run.",
                    code=2,
                )
            result = provider.complete(prompt)
        except (ModelProviderConfigurationError, ModelProviderRequestError) as exc:
            return _error(str(exc), code=2)
        output = result.text or ""
        if args.output:
            from pathlib import Path

            output_path = Path(args.output).expanduser()
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(output, encoding="utf-8")
            print(f"Wrote skill output: {output_path}")
        else:
            print(output)
        return 0

    return _error("skill requires a subcommand: list, show, create, or run", code=2)


def _run_model(args: argparse.Namespace) -> int:
    if args.model_command == "check":
        try:
            status = ModelRegistry(args.workspace).test()
        except ModelRegistryError as exc:
            return _error(str(exc), code=2)
        print(yaml.safe_dump(status, sort_keys=False).strip())
        return 0 if status.get("can_execute") else 2

    if args.model_command == "list":
        try:
            data = ModelRegistry(args.workspace).list()
        except ModelRegistryError as exc:
            return _error(str(exc), code=2)
        defaults = data["defaults"]
        print("Defaults:")
        if defaults:
            for task, provider in sorted(defaults.items()):
                print(f"- {task}: {provider}")
        else:
            print("- none")
        print("Providers:")
        for provider in data["providers"]:
            print(
                f"- {provider['id']}\t{provider['provider']}\t"
                f"enabled={provider['enabled']}\tmodel={provider['model'] or '(not set)'}"
            )
        return 0

    if args.model_command == "set-default":
        try:
            ModelRegistry(args.workspace).set_default(
                task=args.task,
                provider_id=args.provider,
                model=args.model,
            )
        except ModelRegistryError as exc:
            return _error(str(exc), code=2)
        print(f"Set {args.task} default: {args.provider} / {args.model}")
        return 0

    if args.model_command == "test":
        try:
            status = ModelRegistry(args.workspace).test(task=args.task)
        except ModelRegistryError as exc:
            return _error(str(exc), code=2)
        print(yaml.safe_dump(status, sort_keys=False).strip())
        return 0 if status.get("can_execute") else 2

    return _error("model requires a subcommand: check, list, set-default, or test", code=2)


def _run_paper(args: argparse.Namespace) -> int:
    if args.paper_command == "init":
        try:
            paper = PaperWorkspaceService(args.workspace).initialize(
                args.project, venue_profile_id=args.venue
            )
        except (PaperWorkspaceError, WorkflowError) as exc:
            return _error(str(exc), code=2)
        print(f"Initialized Paper: {paper.id}")
        print(f"Sources: {', '.join(paper.source_files)}")
        return 0

    if args.paper_command == "build":
        try:
            code, log_path = SubmissionService(args.workspace).build(args.project, venue=args.venue)
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        print(f"Build log: {log_path}")
        return code

    if args.paper_command == "check":
        try:
            warnings, report_path = SubmissionService(args.workspace).check(
                args.project, venue=args.venue
            )
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        print(f"Paper Check: {report_path}")
        if warnings:
            print("Warnings:")
            for warning in warnings:
                print(f"- {warning}")
        else:
            print("No blocking warnings detected.")
        return 0

    if args.paper_command == "package":
        confirmed = args.yes or any((args.anonymous, args.rebuttal, args.camera_ready, args.arxiv))
        if not confirmed:
            return _error("Submission packaging requires explicit confirmation.", code=2)
        try:
            if args.rebuttal:
                package_dir, zip_path, _manifest = PaperWorkspaceService(
                    args.workspace
                ).create_package(args.project, phase="rebuttal", confirmed=True)
            else:
                package_dir, zip_path = SubmissionService(args.workspace).package(
                    args.project,
                    venue=args.venue,
                    anonymous=args.anonymous,
                    camera_ready=args.camera_ready,
                    arxiv=args.arxiv,
                )
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        print(f"Package: {package_dir}")
        print(f"Archive: {zip_path}")
        return 0

    if args.paper_command == "snapshot":
        try:
            snapshot = PaperWorkspaceService(args.workspace).create_snapshot(
                args.project, phase=args.phase, confirmed=args.yes
            )
        except (PaperWorkspaceError, WorkflowError) as exc:
            return _error(str(exc), code=2)
        print(f"Submission Snapshot: {snapshot.id}")
        print(f"Files: {len(snapshot.source_files)}")
        return 0

    if args.paper_command == "read":
        service = ReadingService(args.workspace)
        if args.dry_run:
            try:
                print(service.render_prompt(args.source_id, mode=args.mode))
            except (ReadingError, SkillNotFoundError, SourceNotFoundError) as exc:
                return _error(str(exc), code=2)
            return 0
        try:
            reading_id, notes_path, metadata_path = service.read(args.source_id, mode=args.mode)
        except (ReadingError, SkillNotFoundError, SourceNotFoundError) as exc:
            return _error(str(exc), code=2)
        print(f"Created Reading Notes: {reading_id}")
        print(f"Notes: {notes_path}")
        print(f"Metadata: {metadata_path}")
        return 0

    if args.paper_command == "create-card":
        if args.dry_run:
            try:
                print(
                    PaperCardService(args.workspace).render_prompt(
                        args.source_id, use_content=args.use_content
                    )
                )
            except (CardError, SkillNotFoundError, SourceNotFoundError) as exc:
                return _error(str(exc), code=2)
            return 0

        try:
            paper_id, markdown_path, yaml_path = PaperCardService(args.workspace).create(
                args.source_id, use_content=args.use_content
            )
        except (CardError, SourceNotFoundError) as exc:
            return _error(str(exc), code=2)
        print(f"Created Paper Card: {paper_id}")
        print(f"Markdown: {markdown_path}")
        print(f"Metadata: {yaml_path}")
        return 0

    return _error(
        "paper requires a subcommand: create-card, read, init, build, check, snapshot, or package",
        code=2,
    )


def _run_review(args: argparse.Namespace) -> int:
    service = PaperWorkspaceService(args.workspace)
    if args.review_command == "status":
        try:
            reviews = service.list_reviews(args.project)
        except (PaperWorkspaceError, WorkflowError) as exc:
            return _error(str(exc), code=2)
        if not reviews:
            print("No paper reviews imported.")
            return 0
        for review in reviews:
            print(f"{review.id}\t{review.reviewer_label}")
            for concern in review.concerns:
                print(f"  {concern.id}\t{concern.status}\t{concern.text}")
        return 0

    if args.review_command == "import":
        try:
            path = service.paths.resolve(
                args.file,
                must_exist=True,
                allowed_suffixes={".txt", ".md", ".markdown", ".json"},
            )
            content = path.read_text(encoding="utf-8")
            preview = service.preview_review(
                reviewer_label=args.reviewer,
                content=content,
                source_format=args.format,
            )
            if not args.accept_all:
                print(yaml.safe_dump(preview, sort_keys=False).strip())
                print("Preview only. Re-run with --accept-all after reviewing candidates.")
                return 0
            review = service.import_review(
                args.project,
                reviewer_label=preview["reviewer_label"],
                overall_review=preview["overall_review"],
                source_format=preview["source_format"],
                accepted_concerns=preview["candidates"],
            )
        except (OSError, PaperWorkspaceError, WorkflowError) as exc:
            return _error(str(exc), code=2)
        print(f"Imported Review: {review.id}")
        print(f"Accepted concerns: {len(review.concerns)}")
        return 0
    return _error("review requires a subcommand: import or status", code=2)


def _run_submission(args: argparse.Namespace) -> int:
    service = PaperWorkspaceService(args.workspace)
    if args.submission_command == "check":
        try:
            report = service.run_checks(args.project)
        except (PaperWorkspaceError, WorkflowError) as exc:
            return _error(str(exc), code=2)
        print(f"Paper Check: {report.id}")
        for finding in report.findings:
            if finding.status != "pass":
                print(f"- [{finding.status}] {finding.category}: {finding.message}")
        return 0
    if args.submission_command == "package":
        try:
            package_dir, zip_path, manifest = service.create_package(
                args.project, phase=args.phase, confirmed=args.yes
            )
        except (PaperWorkspaceError, WorkflowError) as exc:
            return _error(str(exc), code=2)
        print(f"Package: {package_dir}")
        print(f"Archive: {zip_path}")
        print(f"Snapshot: {manifest['snapshot_id']}")
        return 0
    return _error("submission requires a subcommand: check or package", code=2)


def _run_idea(args: argparse.Namespace) -> int:
    if args.idea_command != "generate":
        return _error("idea requires a subcommand: generate", code=2)
    if args.dry_run:
        paper_path = f"{args.workspace}/memory/papers/{args.from_paper}.md"
        try:
            print(SkillRunner(args.workspace).render("idea_card", paper_path))
        except SkillNotFoundError as exc:
            return _error(str(exc), code=2)
        return 0

    try:
        idea_id, markdown_path, yaml_path = IdeaCardService(args.workspace).generate(
            args.from_paper
        )
    except CardError as exc:
        return _error(str(exc), code=2)
    print(f"Created Idea Card: {idea_id}")
    print(f"Markdown: {markdown_path}")
    print(f"Metadata: {yaml_path}")
    return 0


def _run_project(args: argparse.Namespace) -> int:
    service = ProjectService(args.workspace)
    if args.project_command == "create":
        try:
            project, path = service.create(
                name=args.name,
                from_idea=args.from_idea,
                from_paper=args.from_paper,
                from_reading=args.from_reading,
            )
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        print(f"Created Project: {project.id}")
        print(f"Path: {path}")
        print(f"Config: {path / 'project.yaml'}")
        return 0

    if args.project_command == "list":
        projects = service.list()
        if not projects:
            print("No projects.")
            return 0
        for project in projects:
            print(f"{project.id}\t{project.status}\t{project.title}")
        return 0

    if args.project_command == "show":
        try:
            project = service.get(args.project_id)
        except ProjectNotFoundError as exc:
            return _error(str(exc), code=2)
        print(yaml.safe_dump(project.model_dump(mode="json"), sort_keys=False).strip())
        return 0

    if args.project_command == "status":
        try:
            print(service.status(args.project_id))
        except ProjectNotFoundError as exc:
            return _error(str(exc), code=2)
        return 0

    if args.project_command == "add-paper":
        try:
            project = service.add_paper(args.project_id, args.paper_id)
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        print(f"Linked Paper Card: {args.paper_id}")
        print(f"Project: {project.id}")
        return 0

    if args.project_command == "add-reading":
        try:
            project = service.add_reading(args.project_id, args.reading_id)
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        print(f"Linked Reading: {args.reading_id}")
        print(f"Project: {project.id}")
        return 0

    return _error(
        "project requires a subcommand: create, list, show, status, add-paper, or add-reading",
        code=2,
    )


def _run_experiment(args: argparse.Namespace) -> int:
    service = ExperimentService(args.workspace)
    if args.experiment_command == "plan":
        try:
            if args.dry_run:
                print(service.render_plan_prompt(args.project))
                return 0
            paths = service.plan(args.project)
        except (WorkflowError, SkillNotFoundError) as exc:
            return _error(str(exc), code=2)
        print("Created Experiment Plan")
        for path in paths:
            print(f"Artifact: {path}")
        return 0

    if args.experiment_command == "list":
        try:
            experiments = service.list(args.project)
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        if not experiments:
            print("No experiments.")
            return 0
        for experiment_id in experiments:
            print(experiment_id)
        return 0

    if args.experiment_command == "add-run":
        try:
            run_record, path = service.add_run(
                project_id=args.project,
                experiment_id=args.experiment,
                metrics=_parse_metrics(args.metric),
            )
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        print(f"Added Run: {run_record.id}")
        print(f"Registry: {path}")
        return 0

    return _error("experiment requires a subcommand: plan, list, or add-run", code=2)


def _run_remote(args: argparse.Namespace) -> int:
    """Manage remote profiles and reconcile server-first experiment runs."""

    store = RemoteProfileStore(args.config_dir)
    try:
        if args.remote_command == "profiles":
            print(json.dumps([item.model_dump(mode="json") for item in store.list()], indent=2))
            return 0
        if args.remote_command == "profile-add":
            item = store.save(
                RemoteExecutionProfile(
                    id=args.id,
                    name=args.name,
                    host=args.host,
                    username=args.username,
                    port=args.port,
                    scheduler=args.scheduler,
                    remote_repository_root=args.repository_root,
                    remote_working_directory_template=args.working_directory,
                    conda_environment=args.conda_environment,
                    default_partition=args.partition,
                    default_account=args.account,
                    default_qos=args.qos,
                    default_resources={"gres": args.gres} if args.gres else {},
                )
            )
            print(json.dumps(item.model_dump(mode="json"), indent=2))
            return 0
        if args.remote_command == "profile-delete":
            store.delete(args.profile_id)
            print(f"Deleted remote profile: {args.profile_id}")
            return 0

        service = RemoteExecutionService(args.workspace, profile_store=store)
        if args.remote_command == "test":
            value = service.test_connection(args.profile_id)
        elif args.remote_command == "inspect":
            value = service.inspect(project_id=args.project, profile_id=args.profile_id)
        elif args.remote_command == "submit":
            argv = list(args.argv)
            if argv and argv[0] == "--":
                argv = argv[1:]
            value = service.submit(
                project_id=args.project,
                experiment_id=args.experiment,
                profile_id=args.profile,
                argv=argv,
                confirmed=args.yes,
                run_id=args.run_id,
                name=args.name,
                seed=args.seed,
                metrics_paths=args.metrics,
                artifact_paths=args.artifact,
                slurm_options=_parse_mapping(args.slurm),
            )
        elif args.remote_command == "status":
            value = service.reconcile(args.project, args.run_id)
        elif args.remote_command == "logs":
            value = service.logs(
                args.project,
                args.run_id,
                stream=args.stream,
                limit=args.limit,
                query=args.search,
            )
        elif args.remote_command == "cancel":
            value = service.cancel(args.project, args.run_id, confirmed=args.yes)
        elif args.remote_command == "artifacts":
            value = service.list_artifacts(args.project, args.run_id)
        elif args.remote_command == "fetch":
            value = service.fetch_artifact(
                args.project,
                args.run_id,
                args.artifact_id,
                confirmed=args.yes,
                max_bytes=args.max_bytes,
            )
        elif args.remote_command == "refresh-metrics":
            value = service.refresh_metrics(args.project, args.run_id, remote_path=args.remote_path)
        else:
            return _error("unknown remote command", code=2)
        if isinstance(value, list):
            payload = [
                item.model_dump(mode="json") if hasattr(item, "model_dump") else item
                for item in value
            ]
        else:
            payload = value.model_dump(mode="json") if hasattr(value, "model_dump") else value
        print(json.dumps(payload, indent=2))
        return 0
    except (RemoteExecutionError, ValidationError) as exc:
        return _error(str(exc), code=2)


def _run_result(args: argparse.Namespace) -> int:
    tracker = ExperimentTracker(args.workspace)
    if args.result_command == "analyze":
        try:
            analysis = tracker.create_analysis(
                project_id=args.project,
                analysis_id=args.id,
                title=args.title,
                run_ids=args.run,
                metric=args.metric,
                grouping=args.group_by,
            )
        except ExperimentTrackingError as exc:
            return _error(str(exc), code=2)
        print(json.dumps(analysis.model_dump(mode="json"), indent=2))
        return 0

    if args.result_command == "table":
        try:
            table = tracker.generate_table(
                project_id=args.project,
                analysis_id=args.analysis,
                table_id=args.id,
                title=args.title,
            )
        except ExperimentTrackingError as exc:
            return _error(str(exc), code=2)
        print(json.dumps(table.model_dump(mode="json"), indent=2))
        return 0

    if args.result_command == "figure":
        try:
            figure = tracker.generate_figure(
                project_id=args.project,
                analysis_id=args.analysis,
                figure_id=args.id,
                title=args.title,
                plot_type=args.type,
            )
        except ExperimentTrackingError as exc:
            return _error(str(exc), code=2)
        print(json.dumps(figure.model_dump(mode="json"), indent=2))
        return 0

    service = ResultRegistry(args.workspace)
    if args.result_command == "list":
        try:
            bundle = service.list(args.project)
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        if not bundle.metrics:
            print("No run-grounded metrics.")
        for metric in bundle.metrics:
            print(f"{metric.run_id}\t{metric.experiment_id}\t{metric.name}\t{metric.value}")
        return 0

    if args.result_command == "summarize":
        try:
            bundle, path = service.summarize(args.project)
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        print(f"Result Summary: {path}")
        print(f"Metrics: {len(bundle.metrics)}")
        if bundle.warnings:
            print("Warnings:")
            for warning in bundle.warnings:
                print(f"- {warning}")
        return 0

    return _error("result requires a subcommand: list or summarize", code=2)


def _run_run(args: argparse.Namespace) -> int:
    tracker = ExperimentTracker(args.workspace)
    try:
        if args.run_command == "start":
            argv = list(args.argv)
            if argv and argv[0] == "--":
                argv = argv[1:]
            item = tracker.launch(
                project_id=args.project,
                experiment_id=args.experiment,
                argv=argv,
                working_directory=args.cwd,
                confirmed=args.yes,
                run_id=args.run_id,
                name=args.name,
                seed=args.seed,
                config_files=args.config,
                metrics_paths=args.metrics,
                artifact_paths=args.artifact,
                capture_patch=args.capture_patch,
                wait=args.wait,
            )
            print(json.dumps(item.model_dump(mode="json"), indent=2))
            return 0
        if args.run_command == "status":
            item = tracker.get_run(args.project, args.run_id)
            print(json.dumps(item.model_dump(mode="json"), indent=2))
            return 0
        if args.run_command == "logs":
            item = tracker.log_lines(
                args.project,
                args.run_id,
                stream=args.stream,
                limit=args.limit,
                query=args.search,
            )
            print(json.dumps(item, indent=2))
            return 0
        if args.run_command == "cancel":
            item = tracker.cancel(args.project, args.run_id, confirmed=args.yes)
            print(json.dumps(item.model_dump(mode="json"), indent=2))
            return 0
        if args.run_command == "import":
            mapping = _parse_mapping(args.map)
            if args.yes:
                item = tracker.import_run_file(
                    project_id=args.project,
                    experiment_id=args.experiment,
                    path=args.path,
                    run_id=args.run_id,
                    confirmed=True,
                    mapping=mapping or None,
                    artifact_paths=args.artifact,
                )
                print(json.dumps(item.model_dump(mode="json"), indent=2))
            else:
                item = tracker.preview_run_file(
                    project_id=args.project,
                    experiment_id=args.experiment,
                    path=args.path,
                    mapping=mapping or None,
                )
                print(json.dumps(item, indent=2))
            return 0
        if args.run_command == "compare":
            item = tracker.compare_runs(args.project, args.run_ids)
            print(json.dumps(item, indent=2))
            return 0
    except ExperimentTrackingError as exc:
        return _error(str(exc), code=2)
    return _error("run requires start, status, logs, cancel, import, or compare", code=2)


def _run_table(args: argparse.Namespace) -> int:
    if args.table_command != "create":
        return _error("table requires a subcommand: create", code=2)
    if not args.from_runs:
        return _error("table create currently requires --from-runs", code=2)
    try:
        table, yaml_path, markdown_path = ResultRegistry(args.workspace).create_table_from_runs(
            args.project
        )
    except WorkflowError as exc:
        return _error(str(exc), code=2)
    print(f"Created Table: {table.id}")
    print(f"Registry: {yaml_path}")
    print(f"Markdown: {markdown_path}")
    if table.warnings:
        print("Warnings:")
        for warning in table.warnings:
            print(f"- {warning}")
    return 0


def _run_figure(args: argparse.Namespace) -> int:
    if args.figure_command != "create":
        return _error("figure requires a subcommand: create", code=2)
    try:
        figure, yaml_path, markdown_path = ResultRegistry(args.workspace).create_figure(
            args.project, title=args.title
        )
    except WorkflowError as exc:
        return _error(str(exc), code=2)
    print(f"Created Figure: {figure.id}")
    print(f"Registry: {yaml_path}")
    print(f"Markdown: {markdown_path}")
    if figure.warnings:
        print("Warnings:")
        for warning in figure.warnings:
            print(f"- {warning}")
    return 0


def _run_claim(args: argparse.Namespace) -> int:
    service = ClaimService(args.workspace)
    if args.claim_command == "list":
        try:
            claims = service.list(args.project)
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        if not claims:
            print("No claims.")
            return 0
        for claim in claims:
            print(claim)
        return 0

    if args.claim_command == "check":
        try:
            result = service.check(args.project, draft=args.draft, dry_run=args.dry_run)
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        print(result.report)
        if result.report_path:
            print(f"\nReport: {result.report_path}")
        if result.evidence_path:
            print(f"Evidence: {result.evidence_path}")
        return 0

    return _error("claim requires a subcommand: list or check", code=2)


def _run_draft(args: argparse.Namespace) -> int:
    service = DraftService(args.workspace)
    if args.draft_command == "outline":
        try:
            if args.dry_run:
                print(service.render_outline_prompt(args.project, venue=args.venue))
                return 0
            path = service.outline(args.project, venue=args.venue)
        except (WorkflowError, SkillNotFoundError) as exc:
            return _error(str(exc), code=2)
        print(f"Created Draft Outline: {path}")
        return 0

    if args.draft_command == "section":
        try:
            if args.dry_run:
                print(service.render_section_prompt(args.project, section=args.section))
                return 0
            path = service.section(args.project, section=args.section)
        except (WorkflowError, SkillNotFoundError) as exc:
            return _error(str(exc), code=2)
        print(f"Created Draft Section: {path}")
        return 0

    return _error("draft requires a subcommand: outline or section", code=2)


def _run_agent(args: argparse.Namespace) -> int:
    if args.agent_command in {
        "create",
        "plan",
        "list",
        "show",
        "cancel",
        "retry",
        "approve",
        "reject",
        "logs",
        "diff",
        "verify",
        "backend",
    }:
        try:
            runtime = AgentRuntimeService(args.workspace)
            if args.agent_command == "create":
                repository_scope = None
                if args.repository:
                    repository_scope = {
                        "relative_path": args.repository,
                        "base_branch": args.base_branch,
                    }
                task = runtime.create_task(
                    project_id=args.project,
                    task_type=args.type,
                    title=args.title,
                    backend=args.backend,
                    prompt=args.prompt,
                    dependency_ids=args.depends_on,
                    priority=args.priority,
                    repository_scope=repository_scope,
                    verification_policy={
                        "commands": [shlex.split(command) for command in args.verify]
                    },
                    expected_outputs=args.expected_output,
                    context_selection={"relative_paths": args.context_file},
                )
                print(f"Created Agent Task: {task.id}")
                print(yaml.safe_dump(task.model_dump(mode="json"), sort_keys=False).strip())
                return 0

            if args.agent_command == "plan":
                path = Path(args.file).expanduser()
                if not path.is_file() or path.stat().st_size > 1_000_000:
                    raise AgentRuntimeError("Agent plan file is missing or exceeds 1 MB.")
                payload = yaml.safe_load(path.read_text(encoding="utf-8"))
                tasks = payload.get("tasks") if isinstance(payload, dict) else payload
                if not isinstance(tasks, list):
                    raise AgentRuntimeError("Agent plan file must contain a task list.")
                proposal = runtime.propose_plan(args.project, args.goal, tasks)
                print(yaml.safe_dump(proposal, sort_keys=False).strip())
                return 0

            if args.agent_command == "list":
                tasks = runtime.list_tasks(args.project)
                if not tasks:
                    print("No agent tasks.")
                for task in tasks:
                    print(
                        f"{task.id}\t{task.task_type or 'unknown'}\t"
                        f"{task.status}\t{task.backend}\t{task.title}"
                    )
                return 0

            if args.agent_command == "show":
                task = runtime.get_task(args.project, args.task_id)
                print(yaml.safe_dump(task.model_dump(mode="json"), sort_keys=False).strip())
                return 0

            if args.agent_command == "cancel":
                task = runtime.cancel(args.project, args.task_id, propagate=args.propagate)
                print(yaml.safe_dump(task.model_dump(mode="json"), sort_keys=False).strip())
                return 0

            if args.agent_command == "retry":
                task = runtime.retry(
                    args.project,
                    args.task_id,
                    confirmed=args.yes,
                    refresh_context=args.refresh_context,
                    revised_instruction=args.instruction,
                    asynchronous=not args.wait,
                )
                print(yaml.safe_dump(task.model_dump(mode="json"), sort_keys=False).strip())
                return 0

            if args.agent_command in {"approve", "reject"}:
                if not args.yes:
                    raise AgentRuntimeError(
                        "Approval decisions require explicit confirmation with --yes."
                    )
                gate = runtime.decide_approval(
                    args.project,
                    args.approval_id,
                    approve=args.agent_command == "approve",
                    expected_hash=args.expected_hash,
                    note=args.note,
                )
                print(yaml.safe_dump(gate.model_dump(mode="json"), sort_keys=False).strip())
                return 0

            if args.agent_command == "logs":
                print(
                    runtime.read_log(
                        args.project,
                        args.attempt_id,
                        tail_bytes=args.tail_bytes,
                    )
                )
                return 0

            if args.agent_command == "diff":
                print(runtime.patch_diff(args.project, args.patch_id))
                return 0

            if args.agent_command == "verify":
                report = runtime.verify(args.project, args.task_id, args.attempt)
                print(yaml.safe_dump(report.model_dump(mode="json"), sort_keys=False).strip())
                return 0 if report.passed else 2

            reports = runtime.backend_readiness()
            if args.agent_backend_command == "test":
                reports = [item for item in reports if item.backend == args.backend_id]
                if not reports:
                    raise AgentRuntimeError(f"Agent backend not found: {args.backend_id}")
            for report in reports:
                print(
                    f"{report.backend}\tavailable={str(report.available).lower()}\t"
                    f"configured={str(report.configured).lower()}\t{report.message}"
                )
            if args.agent_backend_command == "list":
                return 0
            return 0 if all(item.available and item.configured for item in reports) else 2
        except (AgentRuntimeError, OSError, ValueError, yaml.YAMLError) as exc:
            return _error(str(exc), code=2)

    service = AgentTaskService(args.workspace)
    if args.agent_command == "run":
        if args.backend != "manual":
            try:
                runtime = AgentRuntimeService(args.workspace)
                task = runtime.get_task(args.project, args.task_id)
                if task.backend != args.backend:
                    task = runtime.update_task(
                        args.project,
                        args.task_id,
                        {"backend": args.backend},
                    )
                if args.dry_run:
                    bundle = runtime.build_context(args.project, args.task_id)
                    print(
                        yaml.safe_dump(
                            {
                                "status": "dry_run",
                                "task": task.model_dump(mode="json"),
                                "context": bundle.model_dump(mode="json"),
                                "notice": "No backend was invoked.",
                            },
                            sort_keys=False,
                        ).strip()
                    )
                    return 0
                task = runtime.start(
                    args.project,
                    args.task_id,
                    confirmed=args.yes,
                    asynchronous=False,
                )
                print(yaml.safe_dump(task.model_dump(mode="json"), sort_keys=False).strip())
                return 0 if task.status not in {"failed", "blocked", "cancelled"} else 2
            except AgentRuntimeError as exc:
                return _error(str(exc), code=2)
        try:
            result, path = service.run(
                project_id=args.project,
                task_id=args.task_id,
                backend=args.backend,
                dry_run=args.dry_run,
                yes=args.yes,
            )
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        if args.backend == "manual" and args.format == "markdown":
            print(result["instructions"])
        else:
            print(yaml.safe_dump(result, sort_keys=False).strip())
        if path:
            print(f"Result: {path}")
        return 0 if result.get("status") not in {"blocked", "missing_backend", "failed"} else 2

    if args.agent_command != "task":
        return _error("agent requires a subcommand: task or run", code=2)

    if args.agent_task_command == "create":
        try:
            task, path = service.create(
                project_id=args.project,
                task_type=args.type,
                title=args.title,
            )
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        print(f"Created Agent Task: {task.id}")
        print(f"Spec: {path}")
        return 0

    if args.agent_task_command == "list":
        try:
            tasks = service.list(args.project)
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        if not tasks:
            print("No agent tasks.")
            return 0
        for task in tasks:
            print(f"{task.id}\t{task.task_type or 'unknown'}\t{task.status}\t{task.title}")
        return 0

    if args.agent_task_command == "show":
        try:
            task = service.get(project_id=args.project, task_id=args.task_id)
        except WorkflowError as exc:
            return _error(str(exc), code=2)
        print(yaml.safe_dump(task.model_dump(mode="json"), sort_keys=False).strip())
        return 0

    return _error("agent task requires a subcommand: create, list, or show", code=2)


def _parse_tags(value: str) -> list[str]:
    return [tag.strip() for tag in value.split(",") if tag.strip()]


def _parse_metrics(values: list[str]) -> dict[str, object]:
    metrics: dict[str, object] = {}
    for value in values:
        if "=" not in value:
            raise WorkflowError(f"Metric must use name=value: {value}")
        name, raw = value.split("=", 1)
        name = name.strip()
        if not name:
            raise WorkflowError(f"Metric name is empty: {value}")
        metrics[name] = _parse_metric_value(raw.strip())
    return metrics


def _parse_mapping(values: list[str]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for value in values:
        if "=" not in value:
            raise ExperimentTrackingError(f"Mapping must use field=column: {value}")
        field, column = (part.strip() for part in value.split("=", 1))
        if not field or not column:
            raise ExperimentTrackingError(f"Mapping must use non-empty field=column: {value}")
        mapping[field] = column
    return mapping


def _parse_metric_value(value: str) -> object:
    if value.lower() == "true":
        return True
    if value.lower() == "false":
        return False
    try:
        if "." in value:
            return float(value)
        return int(value)
    except ValueError:
        return value


def _nonempty(value: str) -> str:
    """Parse a user-supplied text argument without accepting blank values."""

    normalized = value.strip()
    if not normalized:
        raise argparse.ArgumentTypeError("must not be empty")
    return normalized


def _skill_component(value: str) -> str:
    """Parse a safe filename-like skill component."""

    normalized = _nonempty(value)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", normalized):
        raise argparse.ArgumentTypeError(
            "must use letters, numbers, hyphens, or underscores and cannot contain paths"
        )
    return normalized


def _validation_error(exc: ValidationError) -> str:
    """Render the first Pydantic error without exposing an internal traceback."""

    errors = exc.errors()
    if not errors:
        return "Invalid input."
    error = errors[0]
    location = ".".join(str(item) for item in error.get("loc", ())) or "input"
    message = str(error.get("msg", "Invalid value."))
    return f"Invalid {location}: {message}"


def _error(message: str, *, code: int = 1) -> int:
    print(f"researchinfra: error: {message}", file=sys.stderr)
    return code


def main(argv: Sequence[str] | None = None) -> None:
    """Console script entry point."""

    raise SystemExit(run(argv))


if __name__ == "__main__":
    main(sys.argv[1:])
