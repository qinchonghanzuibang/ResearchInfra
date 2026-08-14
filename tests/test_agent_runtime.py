from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from researchinfra.agent_runtime import AgentRuntimeError, AgentRuntimeService
from researchinfra.agents import adapters
from researchinfra.agents.adapters import (
    ClaudeCodeAgentBackend,
    CodexAgentBackend,
    OpenHandsAgentBackend,
    ShellAgentBackend,
)
from researchinfra.agents.base import AgentExecutionRequest
from researchinfra.application.services import ResearchWorkbench
from researchinfra.paper_workspace import PaperWorkspaceService
from researchinfra.schemas import (
    AgentAttempt,
    AgentAttemptSummary,
    AgentBackendConfig,
    AgentContextBundle,
    AgentTask,
)
from researchinfra.web.app import create_app
from researchinfra.workflows import ExperimentService, ProjectService
from researchinfra.workspace import init_workspace
from researchinfra.workspace_files import write_yaml


@pytest.fixture
def agent_workspace(tmp_path: Path) -> tuple[Path, str, Path, Path]:
    workspace = tmp_path / "workspace"
    init_workspace(workspace)
    project, project_path = ProjectService(workspace).create(name="Agent Dogfood")
    repository = workspace / "repositories" / "study"
    repository.mkdir(parents=True)
    _git(repository, "init", "-b", "main")
    _git(repository, "config", "user.email", "agent@example.test")
    _git(repository, "config", "user.name", "ResearchInfra Agent Test")
    (repository / "model.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repository, "add", "model.py")
    _git(repository, "commit", "-m", "fixture")
    return workspace, project.id, project_path, repository


def test_agent_task_backward_compatibility_and_dag_scheduler(
    agent_workspace: tuple[Path, str, Path, Path],
) -> None:
    workspace, project_id, _, _ = agent_workspace
    legacy = AgentTask(
        id="task-writing-legacy",
        title="Legacy writing task",
        task_type="writing",
        project_id=project_id,
        backend="manual",
        suggested_backend="manual",
        status="queued",
    )
    assert legacy.approval_policy.before_execution
    assert legacy.context_selection.include_project_summary
    assert legacy.attempt_history == []

    runtime = AgentRuntimeService(workspace, enable_test_backend=True)
    first = runtime.create_task(
        project_id=project_id,
        title="Collect bounded evidence",
        task_type="literature",
        backend="fake",
    )
    second = runtime.create_task(
        project_id=project_id,
        title="Analyze collected evidence",
        task_type="analysis",
        backend="fake",
        dependency_ids=[first.id],
    )
    third = runtime.create_task(
        project_id=project_id,
        title="Draft verified conclusion",
        task_type="writing",
        backend="fake",
        dependency_ids=[second.id],
    )
    assert first.status == "waiting_for_human"
    assert second.status == third.status == "blocked"
    assert runtime.dag(project_id)["edges"] == [
        {"source": first.id, "target": second.id, "type": "depends_on"},
        {"source": second.id, "target": third.id, "type": "depends_on"},
    ]
    with pytest.raises(AgentRuntimeError, match="cycle"):
        runtime.add_dependency(project_id, first.id, third.id)

    proposal = runtime.propose_plan(
        project_id,
        "Produce an evidence-constrained result",
        [
            {"id": "read", "title": "Read", "task_type": "literature"},
            {"id": "write", "title": "Write", "dependency_ids": ["read"]},
        ],
    )
    assert proposal["status"] == "proposal"
    assert "No task has been created" in proposal["notice"]

    completed = runtime.start(project_id, first.id, confirmed=True, asynchronous=False)
    assert completed.status == "needs_review"
    assert completed.context_bundle_id
    runtime.accept_output(project_id, first.id, confirmed=True)
    schedule = runtime.schedule(project_id)
    assert second.id in schedule["waiting_for_human"]
    assert third.id in schedule["blocked"]


def test_attempts_concurrency_retry_cancel_reconcile_and_events(
    agent_workspace: tuple[Path, str, Path, Path],
) -> None:
    workspace, project_id, _, _ = agent_workspace
    runtime = AgentRuntimeService(workspace, enable_test_backend=True)
    parallel = [
        runtime.create_task(
            project_id=project_id,
            title=f"Independent task {index}",
            task_type="analysis",
            backend="fake",
            inputs={"fake_mode": "long_running", "fake_seconds": 0.25},
        )
        for index in (1, 2)
    ]
    for task in parallel:
        runtime.start(project_id, task.id, confirmed=True, asynchronous=True)
    for task in parallel:
        runtime.wait(project_id, task.id, timeout=3)
    assert all(runtime.get_task(project_id, task.id).status == "needs_review" for task in parallel)
    assert all(runtime.list_attempts(project_id, task.id)[0].number == 1 for task in parallel)
    parallel_attempts = [runtime.list_attempts(project_id, task.id)[0] for task in parallel]
    assert all(item.started_at and item.finished_at for item in parallel_attempts)
    assert parallel_attempts[0].started_at < parallel_attempts[1].finished_at  # type: ignore[operator]
    assert parallel_attempts[1].started_at < parallel_attempts[0].finished_at  # type: ignore[operator]

    failed = runtime.create_task(
        project_id=project_id,
        title="Deterministic retry",
        task_type="analysis",
        backend="fake",
        budget={"max_attempts": 2, "timeout_seconds": 30},
        inputs={"fake_mode": "fail", "fake_error": "api_key=do-not-persist"},
    )
    assert (
        runtime.start(project_id, failed.id, confirmed=True, asynchronous=False).status == "failed"
    )
    first_attempt = runtime.list_attempts(project_id, failed.id)[0]
    assert "do-not-persist" not in (first_attempt.error or "")
    runtime.update_task(project_id, failed.id, {"inputs": {"fake_mode": "success"}})
    retried = runtime.retry(project_id, failed.id, confirmed=True, asynchronous=False)
    assert retried.status == "needs_review"
    assert [item.number for item in runtime.list_attempts(project_id, failed.id)] == [1, 2]
    with pytest.raises(AgentRuntimeError, match="budget"):
        runtime.retry(project_id, failed.id, confirmed=True, asynchronous=False)

    cancellable = runtime.create_task(
        project_id=project_id,
        title="Cancellable task",
        task_type="analysis",
        backend="fake",
        inputs={"fake_mode": "long_running", "fake_seconds": 2},
        approval_policy={"before_execution": True, "propagate_cancellation": True},
    )
    cancelled_child = runtime.create_task(
        project_id=project_id,
        title="Propagated cancellation child",
        task_type="review",
        backend="fake",
        dependency_ids=[cancellable.id],
    )
    runtime.start(project_id, cancellable.id, confirmed=True, asynchronous=True)
    _wait_for_status(runtime, project_id, cancellable.id, "waiting_for_agent")
    runtime.cancel(project_id, cancellable.id)
    assert runtime.wait(project_id, cancellable.id, timeout=3).status == "cancelled"
    assert runtime.get_task(project_id, cancelled_child.id).status == "cancelled"
    event_types = [item.type for item in runtime.events(project_id, cancellable.id)]
    assert {"queued", "approval_requested", "started", "cancelled"} <= set(event_types)
    first_stream_event = next(runtime.event_stream(project_id, cancellable.id, timeout=0.1))
    assert first_stream_event.startswith("id:") and "data:" in first_stream_event

    uncertain = runtime.create_task(
        project_id=project_id,
        title="Restart reconciliation",
        task_type="analysis",
        backend="fake",
        approval_policy={"before_execution": False},
    )
    attempt = AgentAttempt(
        id="attempt-restart-001",
        task_id=uncertain.id,
        project_id=project_id,
        number=1,
        backend="fake",
        status="running",
        context_bundle_id="context-restart",
        context_fingerprint="1" * 64,
        prompt_fingerprint="2" * 64,
    )
    project_dir = ProjectService(workspace).path_for(project_id)
    write_yaml(
        project_dir / "agents" / "attempts" / f"{attempt.id}.yaml", attempt.model_dump(mode="json")
    )
    interrupted_task = uncertain.model_copy(
        update={
            "status": "running",
            "current_attempt_id": attempt.id,
            "attempt_history": [
                AgentAttemptSummary(
                    attempt_id=attempt.id,
                    number=1,
                    status="running",
                    backend="fake",
                )
            ],
        }
    )
    write_yaml(
        project_dir / "agents" / "tasks" / f"{uncertain.id}.yaml",
        interrupted_task.model_dump(mode="json"),
    )
    restarted = AgentRuntimeService(workspace, enable_test_backend=True)
    assert restarted.get_task(project_id, uncertain.id).status == "blocked"
    assert restarted.get_attempt(project_id, attempt.id).status == "interrupted"


def test_context_security_redaction_and_capability_detection(
    agent_workspace: tuple[Path, str, Path, Path],
) -> None:
    workspace, project_id, _, _ = agent_workspace
    context_file = workspace / "context.txt"
    context_file.write_text("api_key=super-secret\nresult=verified\n", encoding="utf-8")
    runtime = AgentRuntimeService(workspace, enable_test_backend=True)
    task = runtime.create_task(
        project_id=project_id,
        title="Read explicit context",
        task_type="analysis",
        backend="fake",
        context_selection={"relative_paths": ["context.txt"]},
    )
    bundle = runtime.build_context(project_id, task.id)
    assert bundle.files[0].sha256
    assert "super-secret" not in (bundle.files[0].content or "")
    assert "<redacted>" in (bundle.files[0].content or "")
    assert bundle.provenance and bundle.redactions
    agent_files = ProjectService(workspace).path_for(project_id) / "agents"
    assert "super-secret" not in "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in agent_files.rglob("*")
        if path.is_file()
    )

    with pytest.raises(AgentRuntimeError, match="single line"):
        runtime.create_task(
            project_id=project_id,
            title="malicious\ntitle",
            task_type="analysis",
            backend="fake",
        )
    secret_file = workspace / "api-token.txt"
    secret_file.write_text("not-a-real-token", encoding="utf-8")
    secret_task = runtime.create_task(
        project_id=project_id,
        title="Reject secret filename",
        task_type="analysis",
        backend="fake",
        context_selection={"relative_paths": ["api-token.txt"]},
    )
    with pytest.raises(AgentRuntimeError, match="Secret-like"):
        runtime.build_context(project_id, secret_task.id)
    outside = workspace.parent / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    symlink = workspace / "escape.txt"
    os.symlink(outside, symlink)
    symlink_task = runtime.create_task(
        project_id=project_id,
        title="Reject symlink escape",
        task_type="analysis",
        backend="fake",
        context_selection={"relative_paths": ["escape.txt"]},
    )
    with pytest.raises(ValueError, match="outside|escape"):
        runtime.build_context(project_id, symlink_task.id)

    readiness = {item.backend: item for item in runtime.backend_readiness()}
    assert readiness["manual"].configured
    assert readiness["fake"].configured
    assert not readiness["openhands"].configured


def test_real_adapter_boundaries_are_explicit_and_mockable(
    agent_workspace: tuple[Path, str, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace, project_id, project_path, _ = agent_workspace
    runtime = AgentRuntimeService(workspace, enable_test_backend=True)
    task = runtime.create_task(
        project_id=project_id,
        title="Adapter contract",
        task_type="analysis",
        backend="fake",
        model="test-model",
    )
    bundle = AgentContextBundle(
        id="context-adapter",
        task_id=task.id,
        project_id=project_id,
        fingerprint="3" * 64,
    )
    emitted: list[tuple[str, str, dict[str, Any] | None]] = []
    request = AgentExecutionRequest(
        task=task,
        context_bundle=bundle,
        prompt="Return a bounded proposal.",
        working_directory=project_path,
        timeout_seconds=10,
        cancel_event=threading.Event(),
        emit=lambda kind, message, metadata: emitted.append((kind, message, metadata)),
    )
    monkeypatch.setattr(adapters.shutil, "which", lambda executable: f"/mock/{executable}")
    monkeypatch.setattr(adapters, "_version", lambda _argv: "mock-1.0")
    invocations: list[list[str]] = []

    def fake_process(argv: list[str], _request: AgentExecutionRequest) -> tuple[int, str, str]:
        invocations.append(argv)
        return 0, '{"type":"turn.completed","usage":{"input_tokens":2,"output_tokens":3}}', ""

    monkeypatch.setattr(adapters, "_run_process", fake_process)
    codex = CodexAgentBackend(AgentBackendConfig(id="codex", backend="codex", enabled=True))
    codex_result = codex.run(request)
    assert codex_result.status == "completed" and codex_result.token_usage == 5
    assert invocations[0][:7] == [
        "/mock/codex",
        "exec",
        "--ephemeral",
        "--sandbox",
        "workspace-write",
        "--json",
        "--color",
    ]
    assert "-C" in invocations[0] and str(project_path) in invocations[0]

    claude = ClaudeCodeAgentBackend(
        AgentBackendConfig(id="claude", backend="claude-code", enabled=True)
    )
    assert claude.run(request).status == "completed"
    assert invocations[1][:4] == ["/mock/claude", "--print", "--output-format", "stream-json"]

    class FakeResponse:
        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self, _limit: int) -> bytes:
            return b'{"summary":"bounded API result"}'

    captured_authorization: list[str | None] = []

    def fake_urlopen(call: Any, timeout: int) -> FakeResponse:
        assert timeout == 10
        captured_authorization.append(call.headers.get("Authorization"))
        return FakeResponse()

    monkeypatch.setenv("OPENHANDS_TEST_TOKEN", "never-persist-this")
    monkeypatch.setattr(adapters.urllib.request, "urlopen", fake_urlopen)
    openhands = OpenHandsAgentBackend(
        AgentBackendConfig(
            id="openhands",
            backend="openhands",
            enabled=True,
            endpoint="https://agents.example.test/v1/tasks",
            token_environment_variable="OPENHANDS_TEST_TOKEN",
        )
    )
    assert openhands.readiness().configured
    api_result = openhands.run(request)
    assert api_result.outputs == {"summary": "bounded API result"}
    assert captured_authorization == ["Bearer never-persist-this"]
    assert "never-persist-this" not in json.dumps(api_result.outputs)

    monkeypatch.setenv("UNRELATED_SECRET", "should-not-pass")
    assert "UNRELATED_SECRET" not in adapters._bounded_environment()

    shell_task = task.model_copy(update={"safe_commands": ["printf safe; touch should-not-run"]})
    shell_request = AgentExecutionRequest(
        task=shell_task,
        context_bundle=bundle,
        prompt=request.prompt,
        working_directory=project_path,
        timeout_seconds=10,
        cancel_event=threading.Event(),
        emit=request.emit,
    )
    shell = ShellAgentBackend(AgentBackendConfig(id="shell", backend="shell", enabled=True))
    assert shell.run(shell_request).status == "completed"
    assert invocations[-1] == ["printf", "safe;", "touch", "should-not-run"]


def test_security_budgets_remote_scope_and_safe_postprocessing_failure(
    agent_workspace: tuple[Path, str, Path, Path],
) -> None:
    workspace, project_id, project_path, _ = agent_workspace
    runtime = AgentRuntimeService(workspace, enable_test_backend=True)

    with pytest.raises(AgentRuntimeError, match="safe Git ref"):
        runtime.create_task(
            project_id=project_id,
            title="Reject dangerous Git argument",
            task_type="coding",
            backend="fake",
            repository_scope={
                "relative_path": "repositories/study",
                "source_branch": "--help",
            },
        )
    with pytest.raises(ValueError, match="workspace-relative"):
        runtime.create_task(
            project_id=project_id,
            title="Reject escaped scope",
            task_type="analysis",
            backend="fake",
            workspace_scope=["../outside"],
        )

    remote = runtime.create_task(
        project_id=project_id,
        title="Bound remote experiment",
        task_type="experiment",
        backend="fake",
        workspace_scope=[str(project_path.relative_to(workspace))],
        remote_experiment_scope={
            "experiment_id": "experiment-one",
            "remote_profile_id": "cluster-one",
        },
    )
    assert remote.remote_experiment_scope
    assert remote.remote_experiment_scope.remote_profile_id == "cluster-one"
    original_gate = next(
        item
        for item in runtime.list_approvals(project_id, status="pending")
        if item.task_id == remote.id and item.kind == "execution"
    )
    runtime.update_task(project_id, remote.id, {"prompt": "Revised reviewed instruction"})
    assert runtime._get_approval(project_id, original_gate.id).status == "stale"
    replacement_gate = next(
        item
        for item in runtime.list_approvals(project_id, status="pending")
        if item.task_id == remote.id and item.kind == "execution"
    )
    assert replacement_gate.payload_hash != original_gate.payload_hash

    command_task = runtime.create_task(
        project_id=project_id,
        title="Separate command gate",
        task_type="analysis",
        backend="fake",
        safe_commands=["python -m pytest tests/test_safe.py"],
    )
    execution_gate = next(
        item
        for item in runtime.list_approvals(project_id, status="pending")
        if item.task_id == command_task.id and item.kind == "execution"
    )
    runtime.decide_approval(
        project_id,
        execution_gate.id,
        approve=True,
        expected_hash=execution_gate.payload_hash,
    )
    command_gate = next(
        item
        for item in runtime.list_approvals(project_id, status="pending")
        if item.task_id == command_task.id and item.kind == "command"
    )
    assert runtime.get_task(project_id, command_task.id).status == "waiting_for_human"
    assert command_gate.payload_hash != execution_gate.payload_hash
    assert (
        runtime.start(project_id, command_task.id, confirmed=True, asynchronous=False).status
        == "needs_review"
    )

    over_budget = runtime.create_task(
        project_id=project_id,
        title="Enforce reported usage",
        task_type="analysis",
        backend="fake",
        approval_policy={"before_execution": False},
        budget={"token_budget": 5},
        inputs={
            "fake_token_usage": 6,
            "fake_cost_usd": 0.01,
            "fake_usage_available": True,
        },
    )
    assert runtime.start(project_id, over_budget.id, asynchronous=False).status == "failed"
    assert "token budget" in (runtime.list_attempts(project_id, over_budget.id)[0].error or "")

    timed_out = runtime.create_task(
        project_id=project_id,
        title="Enforce timeout",
        task_type="analysis",
        backend="fake",
        approval_policy={"before_execution": False},
        budget={"timeout_seconds": 1},
        inputs={"fake_mode": "long_running", "fake_seconds": 1.2},
    )
    assert runtime.start(project_id, timed_out.id, asynchronous=False).status == "failed"
    assert "timed out" in (runtime.list_attempts(project_id, timed_out.id)[0].error or "")

    malformed = runtime.create_task(
        project_id=project_id,
        title="Reject malformed proposal",
        task_type="writing",
        backend="fake",
        approval_policy={"before_execution": False},
        inputs={"fake_outputs": {"writing_patch": {"proposed_text": "unsafe"}}},
    )
    result = runtime.start(project_id, malformed.id, asynchronous=False)
    assert result.status == "failed"
    malformed_attempt = runtime.list_attempts(project_id, malformed.id)[0]
    assert "safely materialized" in (malformed_attempt.error or "")
    assert (workspace / ".researchinfra" / "audit.jsonl").is_file()


def test_coding_worktree_patch_verification_approval_and_stale_race(
    agent_workspace: tuple[Path, str, Path, Path],
) -> None:
    workspace, project_id, _, repository = agent_workspace
    runtime = AgentRuntimeService(workspace, enable_test_backend=True)
    task = runtime.create_task(
        project_id=project_id,
        title="Implement reviewed model change",
        task_type="coding",
        backend="fake",
        repository_scope={"relative_path": "repositories/study", "source_branch": "main"},
        inputs={"fake_changes": {"model.py": "VALUE = 2\n", "tests.txt": "verified\n"}},
        verification_policy={"required_files": ["model.py", "tests.txt"]},
        output_policy={"integration": "create_commit", "proposal_only": True},
    )
    completed = runtime.start(project_id, task.id, confirmed=True, asynchronous=False)
    assert completed.status == "needs_review"
    attempt = runtime.list_attempts(project_id, task.id)[0]
    patch = runtime.list_patches(project_id, task.id)[0]
    assert attempt.patch_id == patch.id
    assert patch.files and patch.diff_hash
    assert (repository / "model.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    report = runtime.get_verification(project_id, attempt.verification_report_id or "")
    assert report.passed and all(item.passed for item in report.results)
    assert runtime.get_patch(project_id, patch.id).verification_report_id == report.id
    accepted = runtime.decide_patch(
        project_id,
        patch.id,
        decision="accept",
        expected_hash=patch.diff_hash,
        confirmed=True,
    )
    assert accepted.status == "accepted"
    assert runtime.get_task(project_id, task.id).status == "completed"
    assert _git(repository, "show", f"{patch.task_branch}:model.py") == "VALUE = 2"
    assert _git(repository, "branch", "--show-current") == "main"
    assert (repository / "model.py").read_text(encoding="utf-8") == "VALUE = 1\n"

    stale_task = runtime.create_task(
        project_id=project_id,
        title="Detect modified patch",
        task_type="coding",
        backend="fake",
        repository_scope={"relative_path": "repositories/study", "source_branch": "main"},
        inputs={"fake_changes": {"model.py": "VALUE = 3\n"}},
    )
    runtime.start(project_id, stale_task.id, confirmed=True, asynchronous=False)
    stale_attempt = runtime.list_attempts(project_id, stale_task.id)[0]
    stale_patch = runtime.list_patches(project_id, stale_task.id)[0]
    worktree = runtime._worktree_path(stale_task, stale_attempt.id)
    (worktree / "model.py").write_text("VALUE = 4\n", encoding="utf-8")
    with pytest.raises(AgentRuntimeError, match="stale"):
        runtime.decide_patch(
            project_id,
            stale_patch.id,
            decision="accept",
            expected_hash=stale_patch.diff_hash,
            confirmed=True,
        )
    assert runtime.get_patch(project_id, stale_patch.id).status == "stale"
    assert (repository / "model.py").read_text(encoding="utf-8") == "VALUE = 1\n"


def test_research_output_gates_handoff_and_provenance_graph(
    agent_workspace: tuple[Path, str, Path, Path],
) -> None:
    workspace, project_id, project_path, _ = agent_workspace
    runtime = AgentRuntimeService(workspace, enable_test_backend=True)
    PaperWorkspaceService(workspace).initialize(project_id)
    writing = runtime.create_task(
        project_id=project_id,
        title="Propose evidence-constrained discussion",
        task_type="writing",
        backend="fake",
        inputs={
            "fake_outputs": {
                "writing_patch": {
                    "target_file": str(
                        project_path.relative_to(workspace) / "paper" / "arxiv" / "main.md"
                    ),
                    "action": "manual",
                    "proposed_text": (
                        "# Agent Dogfood\n\nVerified proposal; human review required.\n"
                    ),
                }
            }
        },
    )
    assert (
        runtime.start(project_id, writing.id, confirmed=True, asynchronous=False).status
        == "needs_review"
    )
    writing_task = runtime.get_task(project_id, writing.id)
    with pytest.raises(AgentRuntimeError, match="specialized pending approval"):
        runtime.accept_output(project_id, writing.id, confirmed=True)
    writing_result = runtime.accept_writing_patch(
        project_id,
        writing.id,
        str(writing_task.outputs["draft_patch_id"]),
        expected_hash=str(writing_task.outputs["draft_patch_hash"]),
        confirmed=True,
    )
    assert writing_result["patch"]["status"] == "accepted"

    ExperimentService(workspace).plan(project_id)
    experiment_id = ProjectService(workspace).get(project_id).experiments[0]
    shutil.copy2(Path(__file__).parent / "fixtures" / "mini_experiment.py", project_path)
    experiment = runtime.create_task(
        project_id=project_id,
        title="Launch reviewed experiment",
        task_type="experiment",
        backend="fake",
        inputs={
            "fake_outputs": {
                "experiment_proposal": {
                    "experiment_id": experiment_id,
                    "run_id": "run-agent-dogfood",
                    "argv": [
                        sys.executable,
                        "mini_experiment.py",
                        "--seed",
                        "7",
                        "--metrics",
                        "agent-metrics.jsonl",
                    ],
                    "working_directory": ".",
                    "wait": True,
                    "metrics_paths": ["agent-metrics.jsonl"],
                }
            }
        },
    )
    runtime.start(project_id, experiment.id, confirmed=True, asynchronous=False)
    experiment_gate = next(
        item
        for item in runtime.list_approvals(project_id, status="pending")
        if item.task_id == experiment.id and item.kind == "experiment"
    )
    run = runtime.launch_experiment(
        project_id,
        experiment.id,
        approval_id=experiment_gate.id,
        expected_hash=experiment_gate.payload_hash,
        confirmed=True,
    )
    assert run["status"] == "completed"
    runtime.accept_output(project_id, experiment.id, confirmed=True)

    analysis = runtime.create_task(
        project_id=project_id,
        title="Propose bounded claim",
        task_type="claim",
        backend="fake",
        inputs={
            "fake_outputs": {
                "claim_candidate": {
                    "text": "The reviewed dogfood run completed with canonical provenance."
                }
            }
        },
    )
    runtime.start(project_id, analysis.id, confirmed=True, asynchronous=False)
    claim_gate = next(
        item
        for item in runtime.list_approvals(project_id, status="pending")
        if item.task_id == analysis.id and item.kind == "claim"
    )
    claim = runtime.accept_claim_candidate(
        project_id,
        analysis.id,
        approval_id=claim_gate.id,
        expected_hash=claim_gate.payload_hash,
        confirmed=True,
    )
    assert claim.id in ProjectService(workspace).get(project_id).claims

    handoff = runtime.create_handoff(
        project_id,
        source_task_id=writing.id,
        target_task_id=analysis.id,
        summary="Writing patch was accepted; claim remains bounded to the reviewed run.",
        artifact_ids=[str(writing_task.outputs["draft_patch_id"])],
        verification_status="passed",
        recommended_next_action="Review the claim evidence relationship.",
    )
    assert runtime.list_handoffs(project_id, analysis.id)[0].id == handoff.id

    graph = ResearchWorkbench(workspace).evidence_graph(project_id=project_id)
    node_types = {item["type"] for item in graph["nodes"]}
    edge_labels = {item["label"] for item in graph["edges"]}
    assert {"agent_task", "agent_attempt", "agent_verification", "draft_patch"} <= node_types
    assert {"has attempt", "verified by", "proposes writing", "produced run"} <= edge_labels


def test_typed_agent_api_covers_dag_attempts_events_approvals_and_handoffs(
    agent_workspace: tuple[Path, str, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace, project_id, _, _ = agent_workspace
    monkeypatch.setenv("RESEARCHINFRA_ENABLE_FAKE_AGENT", "1")
    with TestClient(
        create_app(workspace, preferences_dir=workspace.parent / "preferences")
    ) as client:
        first_response = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={
                "title": "API analysis",
                "task_type": "analysis",
                "backend": "fake",
                "prompt": "Return a bounded API proposal.",
                "context_selection": {"include_project_summary": True},
                "budget": {"max_attempts": 2, "timeout_seconds": 30},
            },
        )
        assert first_response.status_code == 201
        first = first_response.json()["item"]
        second_response = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={
                "title": "API dependent review",
                "task_type": "review",
                "backend": "fake",
                "dependency_ids": [first["id"]],
            },
        )
        second = second_response.json()["item"]
        assert second["status"] == "blocked"
        dag = client.get(f"/api/v1/projects/{project_id}/agents/dag").json()["item"]
        assert {"source": first["id"], "target": second["id"], "type": "depends_on"} in dag["edges"]
        context = client.post(f"/api/v1/projects/{project_id}/agents/{first['id']}/context")
        assert context.status_code == 200 and len(context.json()["item"]["fingerprint"]) == 64

        started = client.post(
            f"/api/v1/projects/{project_id}/agents/{first['id']}/start",
            json={"confirmed": True, "asynchronous": False},
        )
        assert started.status_code == 200 and started.json()["item"]["status"] == "needs_review"
        attempts = client.get(f"/api/v1/projects/{project_id}/agents/{first['id']}/attempts").json()
        assert attempts["total"] == 1
        attempt_id = attempts["items"][0]["id"]
        assert (
            client.get(
                f"/api/v1/projects/{project_id}/agents/{first['id']}/attempts/{attempt_id}/log"
            ).status_code
            == 200
        )
        events = client.get(f"/api/v1/projects/{project_id}/agents/{first['id']}/events").json()
        assert events["total"] >= 5
        assert (
            client.post(
                f"/api/v1/projects/{project_id}/agents/{first['id']}/events",
                json={"type": "completed", "message": "forged"},
            ).status_code
            == 405
        )
        stream = client.get(f"/api/v1/projects/{project_id}/agents/{first['id']}/events/stream")
        assert stream.status_code == 200 and "event: verification" in stream.text
        verified = client.post(
            f"/api/v1/projects/{project_id}/agents/{first['id']}/verify",
            params={"attempt_id": attempt_id},
        )
        assert verified.status_code == 200 and verified.json()["item"]["passed"]
        workbench_task = next(
            item
            for item in client.get("/api/v1/agents").json()["items"]
            if item["id"] == first["id"]
        )
        assert workbench_task["attempts"][0]["verification_report"]["passed"]
        assert workbench_task["attempts"][0]["verification_report"]["results"]
        accepted = client.post(
            f"/api/v1/projects/{project_id}/agents/{first['id']}/accept",
            json={"confirmed": True},
        )
        assert accepted.status_code == 200 and accepted.json()["item"]["status"] == "completed"
        scheduled = client.post(
            f"/api/v1/projects/{project_id}/agents/schedule",
            json={"execute_ready": False},
        )
        assert second["id"] in scheduled.json()["item"]["waiting_for_human"]

        pending = client.get(
            "/api/v1/agent-approvals",
            params={"project_id": project_id, "status": "pending"},
        ).json()["items"]
        second_gate = next(item for item in pending if item["task_id"] == second["id"])
        forged = client.post(
            f"/api/v1/projects/{project_id}/agents/{first['id']}/approvals/"
            f"{second_gate['id']}/approve",
            json={"expected_hash": second_gate["payload_hash"]},
        )
        assert forged.status_code == 400
        still_pending = client.get(
            "/api/v1/agent-approvals",
            params={"project_id": project_id, "status": "pending"},
        ).json()["items"]
        assert second_gate["id"] in {item["id"] for item in still_pending}

        handoff = client.post(
            f"/api/v1/projects/{project_id}/agents/handoffs",
            json={
                "source_task_id": first["id"],
                "target_task_id": second["id"],
                "summary": "API handoff contains only bounded verified state.",
                "verification_status": "passed",
                "recommended_next_action": "Review the dependent task.",
            },
        )
        assert handoff.status_code == 201
        assert client.get(f"/api/v1/projects/{project_id}/agents/handoffs").json()["total"] == 1
        assert client.get("/api/v1/agent-backends").json()["total"] >= 2
        templates = client.get("/api/v1/agent-task-templates").json()
        assert templates["total"] == 7
        assert {item["id"] for item in templates["items"]} >= {
            "implement-feature",
            "fix-bug",
            "write-tests",
            "analyze-repository",
        }


def test_remote_bound_agent_execution_is_blocked(
    agent_workspace: tuple[Path, str, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace, project_id, _, _ = agent_workspace
    monkeypatch.setenv("RESEARCHINFRA_ENABLE_FAKE_AGENT", "1")
    task = AgentRuntimeService(workspace, enable_test_backend=True).create_task(
        project_id=project_id,
        title="Remote blocked task",
        task_type="analysis",
        backend="fake",
    )
    with TestClient(
        create_app(
            workspace,
            execution_enabled=False,
            preferences_dir=workspace.parent / "preferences",
        )
    ) as client:
        created = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={
                "title": "Remote blocked task",
                "task_type": "analysis",
                "backend": "fake",
            },
        )
        assert created.status_code == 403
        response = client.post(
            f"/api/v1/projects/{project_id}/agents/{task.id}/start",
            json={"confirmed": True, "asynchronous": False},
        )
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "local_execution_disabled"


def _git(path: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=path,
        text=True,
        capture_output=True,
        check=True,
    )
    return completed.stdout.strip()


def _wait_for_status(
    runtime: AgentRuntimeService,
    project_id: str,
    task_id: str,
    expected: str,
) -> None:
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if runtime.get_task(project_id, task_id).status == expected:
            return
        time.sleep(0.02)
    raise AssertionError(f"Task did not reach {expected}")
