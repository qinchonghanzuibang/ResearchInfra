"""Concrete, capability-reporting research agent adapters."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from researchinfra.agents.base import AgentBackend, AgentBackendResult, AgentExecutionRequest
from researchinfra.schemas import AgentBackendReadiness, AgentCapability


class ManualAgentBackend(AgentBackend):
    """Always-available handoff to a researcher or separately managed agent."""

    capabilities: list[AgentCapability] = ["read_files"]

    def readiness(self) -> AgentBackendReadiness:
        return AgentBackendReadiness(
            backend=self.backend_id,
            available=True,
            configured=True,
            capabilities=self.capabilities,
            message="Manual task rendering is ready; ResearchInfra does not claim execution.",
        )

    def run(self, request: AgentExecutionRequest) -> AgentBackendResult:
        return AgentBackendResult(
            task_id=request.task.id,
            status="completed",
            outputs={
                "instructions": request.prompt,
                "context_bundle_id": request.context_bundle.id,
            },
            message="Manual instructions rendered; no external agent was invoked.",
        )


class ShellAgentBackend(AgentBackend):
    """Run only explicitly reviewed task argv commands without a shell."""

    capabilities: list[AgentCapability] = ["read_files", "edit_files", "execute_commands"]

    def readiness(self) -> AgentBackendReadiness:
        return AgentBackendReadiness(
            backend=self.backend_id,
            available=True,
            configured=bool(self.config.enabled),
            capabilities=self.capabilities,
            message="Shell execution uses only task-declared argv after an approval gate.",
        )

    def run(self, request: AgentExecutionRequest) -> AgentBackendResult:
        if not request.task.safe_commands:
            return AgentBackendResult(
                task_id=request.task.id,
                status="failed",
                message="No task-declared commands are available.",
            )
        combined_stdout: list[str] = []
        combined_stderr: list[str] = []
        invocations: list[list[str]] = []
        for command in request.task.safe_commands:
            argv = _split_legacy_command(command)
            invocations.append(argv)
            result = _run_process(argv, request)
            combined_stdout.append(result[1])
            combined_stderr.append(result[2])
            if result[0] != 0:
                return AgentBackendResult(
                    task_id=request.task.id,
                    status="cancelled" if request.cancel_event.is_set() else "failed",
                    invocation=argv,
                    stdout="\n".join(combined_stdout),
                    stderr="\n".join(combined_stderr),
                    exit_code=result[0],
                    message="A declared command did not complete successfully.",
                )
        return AgentBackendResult(
            task_id=request.task.id,
            status="completed",
            outputs={"commands": invocations},
            invocation=invocations[-1],
            stdout="\n".join(combined_stdout),
            stderr="\n".join(combined_stderr),
            exit_code=0,
        )


class CodexAgentBackend(AgentBackend):
    """Real Codex CLI adapter using explicit argv in the isolated task directory."""

    executable = "codex"
    capabilities: list[AgentCapability] = [
        "read_files",
        "edit_files",
        "execute_commands",
        "git",
        "model_calls",
        "long_running",
        "streaming",
    ]

    def readiness(self) -> AgentBackendReadiness:
        path = shutil.which(self.executable)
        version = _version([path, "--version"]) if path else None
        return AgentBackendReadiness(
            backend=self.backend_id,
            available=path is not None,
            configured=path is not None and self.config.enabled,
            executable=path,
            version=version,
            capabilities=self.capabilities,
            message=(
                "Codex CLI is ready for isolated, reviewed execution."
                if path and self.config.enabled
                else "Codex CLI is unavailable or the backend is not enabled."
            ),
        )

    def run(self, request: AgentExecutionRequest) -> AgentBackendResult:
        readiness = self.readiness()
        if not readiness.available or not readiness.configured or not readiness.executable:
            return _unavailable(request, readiness)
        argv = [
            readiness.executable,
            "exec",
            "--ephemeral",
            "--sandbox",
            "workspace-write",
            "--json",
            "--color",
            "never",
            "-C",
            str(request.working_directory),
        ]
        if request.task.model:
            argv.extend(["--model", request.task.model])
        argv.extend(["--", request.prompt])
        code, stdout, stderr = _run_process(argv, request)
        usage = _codex_usage(stdout)
        return AgentBackendResult(
            task_id=request.task.id,
            status="cancelled"
            if request.cancel_event.is_set()
            else "completed"
            if code == 0
            else "failed",
            outputs={"last_events": stdout.splitlines()[-20:]},
            invocation=argv,
            backend_version=readiness.version,
            model=request.task.model,
            token_usage=usage,
            usage_available=usage is not None,
            stdout=stdout,
            stderr=stderr,
            exit_code=code,
        )


class ClaudeCodeAgentBackend(AgentBackend):
    """Claude Code CLI adapter; CI uses an injected deterministic backend."""

    executable = "claude"
    capabilities: list[AgentCapability] = [
        "read_files",
        "edit_files",
        "execute_commands",
        "git",
        "model_calls",
        "long_running",
        "streaming",
    ]

    def readiness(self) -> AgentBackendReadiness:
        path = shutil.which(self.executable)
        version = _version([path, "--version"]) if path else None
        return AgentBackendReadiness(
            backend=self.backend_id,
            available=path is not None,
            configured=path is not None and self.config.enabled,
            executable=path,
            version=version,
            capabilities=self.capabilities,
            message=(
                "Claude Code CLI is ready for isolated, reviewed execution."
                if path and self.config.enabled
                else "Claude Code CLI is unavailable or the backend is not enabled."
            ),
        )

    def run(self, request: AgentExecutionRequest) -> AgentBackendResult:
        readiness = self.readiness()
        if not readiness.available or not readiness.configured or not readiness.executable:
            return _unavailable(request, readiness)
        argv = [readiness.executable, "--print", "--output-format", "stream-json"]
        if request.task.model:
            argv.extend(["--model", request.task.model])
        argv.extend(["--", request.prompt])
        code, stdout, stderr = _run_process(argv, request)
        return AgentBackendResult(
            task_id=request.task.id,
            status="cancelled"
            if request.cancel_event.is_set()
            else "completed"
            if code == 0
            else "failed",
            invocation=argv,
            backend_version=readiness.version,
            model=request.task.model,
            stdout=stdout,
            stderr=stderr,
            exit_code=code,
        )


class ApiAgentBackend(AgentBackend):
    """Structured API boundary; the configured endpoint defines the contract."""

    capabilities: list[AgentCapability] = ["model_calls", "long_running", "remote"]

    def readiness(self) -> AgentBackendReadiness:
        configured = bool(self.config.enabled and self.config.endpoint)
        return AgentBackendReadiness(
            backend=self.backend_id,
            available=configured,
            configured=configured,
            executable=str(self.config.endpoint) if self.config.endpoint else None,
            capabilities=self.config.capabilities or self.capabilities,
            message=(
                "A structured agent endpoint is configured; compatibility is endpoint-owned."
                if configured
                else "No supported API agent endpoint is configured."
            ),
        )

    def run(self, request: AgentExecutionRequest) -> AgentBackendResult:
        readiness = self.readiness()
        if not readiness.configured or not self.config.endpoint:
            return _unavailable(request, readiness)
        payload = json.dumps(
            {
                "task_id": request.task.id,
                "prompt": request.prompt,
                "context": request.context_bundle.model_dump(mode="json"),
                "model": request.task.model,
            }
        ).encode()
        headers = {"Content-Type": "application/json", "User-Agent": "ResearchInfra/0.1"}
        token_name = self.config.token_environment_variable
        if token_name and os.environ.get(token_name):
            headers["Authorization"] = f"Bearer {os.environ[token_name]}"
        call = urllib.request.Request(str(self.config.endpoint), data=payload, headers=headers)
        started = time.monotonic()
        try:
            with urllib.request.urlopen(call, timeout=request.timeout_seconds) as response:
                raw = response.read(2_000_000).decode("utf-8", errors="replace")
        except (OSError, urllib.error.URLError) as exc:
            return AgentBackendResult(
                task_id=request.task.id,
                status="failed",
                message=f"Configured API execution failed: {type(exc).__name__}.",
            )
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            value = {"text": raw}
        request.emit(
            "status", "Structured API response received.", {"duration": time.monotonic() - started}
        )
        return AgentBackendResult(
            task_id=request.task.id,
            status="completed",
            outputs=value if isinstance(value, dict) else {"result": value},
            invocation=["POST", str(self.config.endpoint)],
        )


class OpenHandsAgentBackend(ApiAgentBackend):
    """OpenHands uses only an explicitly configured supported endpoint."""

    def readiness(self) -> AgentBackendReadiness:
        readiness = super().readiness()
        return readiness.model_copy(
            update={
                "message": (
                    "Configured OpenHands endpoint is ready for its declared API contract."
                    if readiness.configured
                    else "OpenHands is unavailable until a supported endpoint is configured."
                )
            }
        )


class OpenClawAgentBackend(ApiAgentBackend):
    """OpenClaw remains unavailable unless an explicit endpoint is configured."""


class DeterministicFakeAgentBackend(AgentBackend):
    """Injected test/dogfood adapter; never enabled from workspace configuration."""

    capabilities: list[AgentCapability] = [
        "read_files",
        "edit_files",
        "execute_commands",
        "git",
        "long_running",
        "streaming",
    ]

    def readiness(self) -> AgentBackendReadiness:
        return AgentBackendReadiness(
            backend=self.backend_id,
            available=True,
            configured=True,
            version="deterministic-v1",
            capabilities=self.capabilities,
            message="Deterministic fixture backend is enabled for tests only.",
        )

    def run(self, request: AgentExecutionRequest) -> AgentBackendResult:
        mode = str(request.task.inputs.get("fake_mode", "success"))
        request.emit("tool_action", f"Fake backend mode: {mode}", None)
        if mode == "long_running":
            started = time.monotonic()
            requested_deadline = started + float(request.task.inputs.get("fake_seconds", 2))
            budget_deadline = started + request.timeout_seconds
            deadline = min(requested_deadline, budget_deadline)
            while time.monotonic() < deadline:
                if request.cancel_event.wait(0.05):
                    return AgentBackendResult(task_id=request.task.id, status="cancelled")
            if budget_deadline <= requested_deadline:
                return AgentBackendResult(
                    task_id=request.task.id,
                    status="failed",
                    message="Deterministic execution timed out.",
                    exit_code=124,
                )
        if mode == "fail":
            return AgentBackendResult(
                task_id=request.task.id,
                status="failed",
                message=str(request.task.inputs.get("fake_error", "Deterministic failure.")),
                exit_code=1,
            )
        for relative, content in dict(request.task.inputs.get("fake_changes", {})).items():
            path = _safe_child(request.working_directory, str(relative))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(str(content), encoding="utf-8")
            request.emit("file_changed", f"Changed {relative}", {"path": str(relative)})
        outputs = dict(request.task.inputs.get("fake_outputs", {}))
        return AgentBackendResult(
            task_id=request.task.id,
            status="completed",
            outputs=outputs,
            backend_version="deterministic-v1",
            token_usage=request.task.inputs.get("fake_token_usage"),
            cost_usd=request.task.inputs.get("fake_cost_usd"),
            usage_available=bool(request.task.inputs.get("fake_usage_available", False)),
            stdout="deterministic backend completed\n",
            exit_code=0,
        )


def _safe_child(root: Path, relative: str) -> Path:
    candidate = Path(relative)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError("Fake change path must remain inside the isolated working directory.")
    path = (root / candidate).resolve()
    path.relative_to(root.resolve())
    return path


def _split_legacy_command(command: str) -> list[str]:
    import shlex

    argv = shlex.split(command)
    if not argv:
        raise ValueError("Declared command must not be empty.")
    return argv


def _run_process(argv: list[str], request: AgentExecutionRequest) -> tuple[int, str, str]:
    request.emit("tool_action", f"Starting {Path(argv[0]).name}", {"argv": argv})
    process = subprocess.Popen(
        argv,
        cwd=request.working_directory,
        text=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_bounded_environment(),
    )
    deadline = time.monotonic() + request.timeout_seconds
    while True:
        if request.cancel_event.is_set():
            process.terminate()
            try:
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate()
            return 130, stdout, stderr
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            process.terminate()
            try:
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate()
            return 124, stdout, stderr + "\nExecution timed out."
        try:
            stdout, stderr = process.communicate(timeout=min(0.25, remaining))
            return int(process.returncode or 0), stdout, stderr
        except subprocess.TimeoutExpired:
            continue


def _bounded_environment() -> dict[str, str]:
    allowed = {
        "PATH",
        "LANG",
        "LC_ALL",
        "TERM",
        "TMPDIR",
        "CONDA_PREFIX",
        "CONDA_DEFAULT_ENV",
        "CODEX_HOME",
        "HOME",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
    }
    return {key: value for key, value in os.environ.items() if key in allowed}


def _version(argv: list[str]) -> str | None:
    try:
        result = subprocess.run(argv, text=True, capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    value = (result.stdout or result.stderr).strip().splitlines()
    return value[0][:200] if value else None


def _unavailable(
    request: AgentExecutionRequest, readiness: AgentBackendReadiness
) -> AgentBackendResult:
    return AgentBackendResult(
        task_id=request.task.id,
        status="failed",
        message=readiness.message,
        backend_version=readiness.version,
    )


def _codex_usage(output: str) -> int | None:
    total = 0
    found = False
    for line in output.splitlines():
        try:
            value: Any = json.loads(line)
        except json.JSONDecodeError:
            continue
        usage = value.get("usage") if isinstance(value, dict) else None
        if isinstance(usage, dict):
            for key in ("input_tokens", "output_tokens", "cached_input_tokens"):
                if isinstance(usage.get(key), int):
                    total += int(usage[key])
                    found = True
    return total if found else None
