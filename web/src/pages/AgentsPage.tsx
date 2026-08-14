import { useEffect, useMemo, useState, type ReactNode } from "react"
import { useMutation, useQuery, useQueryClient, type UseMutationResult } from "@tanstack/react-query"
import {
  Background,
  Controls,
  MarkerType,
  MiniMap,
  ReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react"
import {
  Activity,
  Bot,
  Boxes,
  Check,
  CircleStop,
  FileCheck2,
  GitBranch,
  History,
  Inbox,
  ListTodo,
  Play,
  Plus,
  RefreshCw,
  Search,
  Send,
  ShieldCheck,
  X,
} from "lucide-react"

import { api, apiText } from "../api"
import { EmptyState, ErrorState, LoadingState, PageHeader, StatusBadge } from "../components"
import type {
  AgentApproval,
  AgentBackendReadiness,
  AgentTask,
  AgentTaskTemplate,
  Collection,
  ObjectResponse,
  Project,
} from "../types"

type WorkbenchTab = "queue" | "dag" | "approvals" | "history"
type InspectorTab = "overview" | "context" | "execution" | "patch"

const activeStates = new Set(["ready", "blocked", "running", "waiting_for_agent", "waiting_for_human", "verifying", "needs_review", "failed", "completed", "queued"])
type AgentAction = UseMutationResult<ObjectResponse<unknown>, Error, { path: string; body?: unknown }>

export function AgentsPage() {
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<WorkbenchTab>("queue")
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("overview")
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [search, setSearch] = useState("")
  const [statusFilter, setStatusFilter] = useState("all")
  const [showCreate, setShowCreate] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [message, setMessage] = useState("")

  const tasks = useQuery({
    queryKey: ["agents"],
    queryFn: () => api<Collection<AgentTask>>("/agents"),
    refetchInterval: 10_000,
  })
  const approvals = useQuery({
    queryKey: ["agent-approvals"],
    queryFn: () => api<Collection<AgentApproval>>("/agent-approvals"),
  })
  const backends = useQuery({
    queryKey: ["agent-backends"],
    queryFn: () => api<Collection<AgentBackendReadiness>>("/agent-backends"),
  })
  const templates = useQuery({
    queryKey: ["agent-task-templates"],
    queryFn: () => api<Collection<AgentTaskTemplate>>("/agent-task-templates"),
  })
  const projects = useQuery({
    queryKey: ["projects"],
    queryFn: () => api<Collection<Project>>("/projects"),
  })
  const selected = tasks.data?.items.find((task) => task.id === selectedId) ?? tasks.data?.items[0]
  const streamTaskId = selected?.id
  const streamProjectId = selected?.project_id
  const streamSequence = selected?.events.at(-1)?.sequence ?? 0

  useEffect(() => {
    if (!streamTaskId || !streamProjectId || typeof EventSource === "undefined") return
    const stream = new EventSource(`/api/v1/projects/${streamProjectId}/agents/${streamTaskId}/events/stream?after=${streamSequence}`)
    const refresh = () => {
      void queryClient.invalidateQueries({ queryKey: ["agents"] })
      void queryClient.invalidateQueries({ queryKey: ["agent-approvals"] })
    }
    const eventTypes = ["status", "log", "verification", "approval_requested", "approval_granted", "approval_rejected", "completed", "failed", "cancelled", "file_changed"]
    eventTypes.forEach((name) => stream.addEventListener(name, refresh))
    stream.onerror = () => stream.close()
    return () => stream.close()
  }, [queryClient, streamProjectId, streamSequence, streamTaskId])

  const action = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) => api<ObjectResponse<unknown>>(path, { method: "POST", ...(body === undefined ? {} : { body: JSON.stringify(body) }) }),
    onMutate: () => {
      setConfirmed(false)
      setMessage("")
    },
    onSuccess: () => {
      setMessage("Action recorded. Canonical state changes remain behind their declared gate.")
      void queryClient.invalidateQueries({ queryKey: ["agents"] })
      void queryClient.invalidateQueries({ queryKey: ["agent-approvals"] })
    },
  })

  const selectTask = (task: AgentTask, nextTab: InspectorTab = "overview") => {
    setSelectedId(task.id)
    setInspectorTab(nextTab)
    setConfirmed(false)
  }

  const visibleTasks = useMemo(() => {
    const values = tasks.data?.items ?? []
    return values.filter((task) => {
      const haystack = `${task.title} ${task.id} ${task.project_id} ${task.backend} ${task.task_type}`.toLowerCase()
      return (!search || haystack.includes(search.toLowerCase())) && (statusFilter === "all" || task.status === statusFilter)
    })
  }, [search, statusFilter, tasks.data])

  return <div className="page agents-page">
    <PageHeader
      eyebrow="Durable human-agent orchestration"
      title="Agent Workspace"
      description="Plan bounded work, inspect exact context, verify outputs, and accept consequential changes explicitly."
      actions={<button className="button" onClick={() => setShowCreate(true)}><Plus size={15} />Create task</button>}
    />
    <nav className="agent-workbench-tabs" aria-label="Agent workspace views">
      <TabButton active={tab === "queue"} onClick={() => setTab("queue")} icon={<ListTodo size={15} />} label="Queue" />
      <TabButton active={tab === "dag"} onClick={() => setTab("dag")} icon={<Boxes size={15} />} label="DAG" />
      <TabButton active={tab === "approvals"} onClick={() => setTab("approvals")} icon={<Inbox size={15} />} label="Approval inbox" count={approvals.data?.items.filter((item) => item.status === "pending").length} />
      <TabButton active={tab === "history"} onClick={() => setTab("history")} icon={<History size={15} />} label="History" />
    </nav>

    {showCreate && <TaskComposer projects={projects.data?.items ?? []} tasks={tasks.data?.items ?? []} backends={backends.data?.items ?? []} templates={templates.data?.items ?? []} onClose={() => setShowCreate(false)} onCreated={async (task) => { setShowCreate(false); setSelectedId(task.id); await Promise.all([queryClient.invalidateQueries({ queryKey: ["agents"] }), queryClient.invalidateQueries({ queryKey: ["agent-approvals"] })]) }} />}

    {tasks.isLoading ? <LoadingState label="Loading durable agent state" /> : tasks.error ? <ErrorState error={tasks.error} retry={() => tasks.refetch()} /> : <>
      {tab === "queue" && <QueueView tasks={visibleTasks.filter((task) => activeStates.has(task.status))} allTasks={tasks.data?.items ?? []} selected={selected} search={search} statusFilter={statusFilter} onSearch={setSearch} onStatusFilter={setStatusFilter} onSelect={selectTask} inspector={<TaskInspector task={selected} tasks={tasks.data?.items ?? []} tab={inspectorTab} onTab={setInspectorTab} confirmed={confirmed} onConfirmed={setConfirmed} action={action} message={message} />} />}
      {tab === "dag" && <DagView tasks={tasks.data?.items ?? []} selected={selected} onSelect={selectTask} inspector={<TaskInspector task={selected} tasks={tasks.data?.items ?? []} tab={inspectorTab} onTab={setInspectorTab} confirmed={confirmed} onConfirmed={setConfirmed} action={action} message={message} />} />}
      {tab === "approvals" && <ApprovalInbox approvals={approvals.data?.items ?? []} tasks={tasks.data?.items ?? []} confirmed={confirmed} onConfirmed={setConfirmed} onSelect={(task, inspector) => { selectTask(task, inspector); setTab("queue") }} action={action} />}
      {tab === "history" && <HistoryView tasks={visibleTasks} search={search} statusFilter={statusFilter} onSearch={setSearch} onStatusFilter={setStatusFilter} onSelect={(task) => { selectTask(task, "execution"); setTab("queue") }} />}
    </>}
  </div>
}

function TabButton({ active, onClick, icon, label, count }: { active: boolean; onClick: () => void; icon: ReactNode; label: string; count?: number }) {
  return <button className={active ? "active" : ""} onClick={onClick} aria-current={active ? "page" : undefined}>{icon}<span>{label}</span>{count ? <b>{count}</b> : null}</button>
}

function QueueView({ tasks, allTasks, selected, search, statusFilter, onSearch, onStatusFilter, onSelect, inspector }: { tasks: AgentTask[]; allTasks: AgentTask[]; selected?: AgentTask; search: string; statusFilter: string; onSearch: (value: string) => void; onStatusFilter: (value: string) => void; onSelect: (task: AgentTask) => void; inspector: ReactNode }) {
  const [visibleCount, setVisibleCount] = useState(100)
  const counts = allTasks.reduce<Record<string, number>>((result, task) => ({ ...result, [task.status]: (result[task.status] ?? 0) + 1 }), {})
  return <div className="agents-layout">
    <section className="agent-queue" aria-label="Agent task queue">
      <div className="agent-queue-toolbar"><label><Search size={14} /><input aria-label="Search agent tasks" value={search} onChange={(event) => onSearch(event.target.value)} placeholder="Search tasks" /></label><select aria-label="Filter agent status" value={statusFilter} onChange={(event) => onStatusFilter(event.target.value)}><option value="all">All task states</option>{["ready", "blocked", "running", "waiting_for_human", "needs_review", "failed", "completed", "queued"].map((status) => <option value={status} key={status}>{status.replaceAll("_", " ")} ({counts[status] ?? 0})</option>)}</select></div>
      <div className="agent-queue-summary">{tasks.length} visible task{tasks.length === 1 ? "" : "s"}<span>priority ordered</span></div>
      {tasks.length ? <div data-testid="paginated-agent-queue">{tasks.slice(0, visibleCount).map((task) => <TaskRow key={`${task.project_id}-${task.id}`} task={task} selected={selected?.id === task.id} onClick={() => onSelect(task)} />)}{tasks.length > visibleCount && <button className="button secondary section-button" onClick={() => setVisibleCount((value) => value + 100)}>Load 100 more · {tasks.length - visibleCount} remaining</button>}</div> : <EmptyState title="Queue is clear" detail="No task matches this status and search filter." />}
    </section>
    {inspector}
  </div>
}

function TaskRow({ task, selected, onClick }: { task: AgentTask; selected: boolean; onClick: () => void }) {
  return <button className={`agent-queue-row ${selected ? "selected" : ""}`} onClick={onClick}><div className="object-icon"><Bot size={16} /></div><div><strong>{task.title}</strong><span>{task.project_id} · {task.task_type} · {task.backend}</span>{task.blocked_reason && <small>{task.blocked_reason}</small>}</div><div className="task-row-state"><StatusBadge value={task.status} /><em>P{task.priority}</em></div></button>
}

function TaskInspector({ task, tasks, tab, onTab, confirmed, onConfirmed, action, message }: { task?: AgentTask; tasks: AgentTask[]; tab: InspectorTab; onTab: (tab: InspectorTab) => void; confirmed: boolean; onConfirmed: (value: boolean) => void; action: AgentAction; message: string }) {
  const currentAttempt = task?.attempts.find((attempt) => attempt.id === task.current_attempt_id) ?? task?.attempts.at(-1)
  const currentPatch = task?.patches.at(-1)
  const log = useQuery({ queryKey: ["agent-log", task?.project_id, currentAttempt?.id], enabled: Boolean(task && currentAttempt?.log_path), queryFn: () => api<{ content: string }>(`/projects/${task!.project_id}/agents/${task!.id}/attempts/${currentAttempt!.id}/log`) })
  const diff = useQuery({ queryKey: ["agent-diff", task?.project_id, currentPatch?.id], enabled: Boolean(task && currentPatch), queryFn: () => apiText(`/projects/${task!.project_id}/agents/${task!.id}/patches/${currentPatch!.id}/diff`) })
  const [handoffTarget, setHandoffTarget] = useState("")
  const [handoffSummary, setHandoffSummary] = useState("")

  if (!task) return <section className="agent-inspector"><EmptyState title="Select a task" detail="Inspect context, execution provenance, verification, and approvals here." /></section>
  const taskPath = `/projects/${task.project_id}/agents/${task.id}`
  const running = ["running", "waiting_for_agent", "verifying"].includes(task.status)
  const canRun = ["ready", "waiting_for_human"].includes(task.status)
  const canRetry = ["failed", "cancelled", "blocked", "needs_review"].includes(task.status) && task.attempts.length < task.budget.max_attempts
  const hasSpecializedApproval = task.approvals.some((item) => item.status === "pending" && ["patch", "writing_patch", "experiment", "claim"].includes(item.kind))

  return <section className="agent-inspector" aria-label="Task inspector">
    <div className="agent-title"><div><div className="eyebrow">{task.id}</div><h2>{task.title}</h2><p>{task.task_type} · {task.backend}{task.model ? ` · ${task.model}` : ""}</p></div><StatusBadge value={task.status} /></div>
    <div className={`approval-banner ${task.backend_ready ? "" : "warning"}`}><ShieldCheck size={17} /><div><strong>{task.backend_ready ? "Backend readiness checked" : "Backend unavailable or not configured"}</strong><span>{task.backend_readiness?.message ?? "This backend has no readiness report."}</span></div></div>
    <div className="inspector-tabs" role="tablist" aria-label="Task details">
      {(["overview", "context", "execution", "patch"] as InspectorTab[]).map((value) => <button role="tab" aria-selected={tab === value} className={tab === value ? "active" : ""} onClick={() => onTab(value)} key={value}>{value}</button>)}
    </div>

    {tab === "overview" && <div className="agent-inspector-body">
      <AgentSection title="Instructions" items={[task.prompt]} />
      <AgentSection title="Dependencies" items={task.dependency_ids.map((id) => `${id} · ${tasks.find((item) => item.id === id)?.status ?? "missing"}`)} empty="No dependencies; this task may schedule independently." />
      <AgentSection title="Expected outputs" items={task.expected_outputs} />
      <AgentSection title="Constraints" items={task.constraints} />
      <div className="agent-metadata-grid"><Metric label="Owner" value={task.owner} /><Metric label="Priority" value={String(task.priority)} /><Metric label="Attempts" value={`${task.attempts.length}/${task.budget.max_attempts}`} /><Metric label="Timeout" value={`${task.budget.timeout_seconds}s`} /><Metric label="Token budget" value={task.budget.token_budget ? String(task.budget.token_budget) : "not tracked"} /><Metric label="Cost budget" value={task.budget.cost_budget_usd ? `$${task.budget.cost_budget_usd}` : "not tracked"} /></div>
      <AgentSection title="Approval policy" items={Object.entries(task.approval_policy).filter(([, enabled]) => enabled).map(([key]) => key.replaceAll("_", " "))} />
    </div>}

    {tab === "context" && <div className="agent-inspector-body">
      {task.context_bundle ? <><div className="context-fingerprint"><FileCheck2 size={15} /><div><strong>Immutable context bundle</strong><code>{task.context_bundle.fingerprint}</code></div></div><AgentSection title="Selected files" items={task.context_bundle.files.map((file) => `${file.relative_path} · ${file.sha256.slice(0, 12)}${file.redacted ? " · redacted" : ""}`)} /><AgentSection title="Canonical objects" items={task.context_bundle.objects.map((item) => `${item.object_type}:${item.object_id} — ${item.provenance}`)} /><AgentSection title="Provenance" items={task.context_bundle.provenance} /><AgentSection title="Redactions" items={task.context_bundle.redactions} empty="No sensitive values were detected in the selected context." /></> : <EmptyState title="Context not materialized" detail="A bounded, fingerprinted bundle is created before the first attempt." action={<button className="button secondary" onClick={() => action.mutate({ path: `${taskPath}/context?refresh=false` })}>Build context</button>} />}
    </div>}

    {tab === "execution" && <div className="agent-inspector-body">
      <div className="live-state"><Activity size={15} /><div><strong>Live execution</strong><span>{running ? "Streaming durable events" : `Latest state: ${task.status}`}</span></div>{running && <i />}</div>
      <div className="attempt-list">{task.attempts.length ? task.attempts.map((attempt) => <article key={attempt.id}><div><strong>Attempt {attempt.number}</strong><code>{attempt.id}</code></div><StatusBadge value={attempt.status} /><dl><div><dt>Backend</dt><dd>{attempt.backend} {attempt.backend_version ?? ""}</dd></div><div><dt>Context</dt><dd>{attempt.context_fingerprint.slice(0, 12)}</dd></div><div><dt>Duration</dt><dd>{attempt.duration_seconds === undefined ? "—" : `${attempt.duration_seconds.toFixed(2)}s`}</dd></div><div><dt>Usage</dt><dd>{attempt.token_usage ?? "unavailable"}</dd></div></dl>{attempt.verification_report && <div className="verification-results"><div><strong>{attempt.verification_report.passed ? "Verification passed" : "Verification failed"}</strong><code>{attempt.verification_report.fingerprint.slice(0, 12)}</code></div>{attempt.verification_report.results.map((result) => <div className="verification-result" key={result.id}><StatusBadge value={result.status} /><span>{result.label}</span>{result.exit_code !== undefined && <code>exit {result.exit_code}</code>}</div>)}</div>}{attempt.error && <p className="inline-error">{attempt.error}</p>}</article>) : <p className="muted">No execution attempt has been created.</p>}</div>
      <AgentSection title="Declared verification" items={task.verification_commands} empty="No command was declared; the runtime records an explicit no-declared-verification result." />
      {Object.keys(task.outputs).length > 0 && <section className="result-log structured-output"><div className="row-title"><strong>Structured agent output</strong><span>proposed, bounded, and redacted</span></div><pre>{JSON.stringify(task.outputs, null, 2)}</pre></section>}
      {log.data?.content && <section className="result-log"><div className="row-title"><strong>Redacted bounded log</strong><span>{currentAttempt?.log_path}</span></div><pre>{log.data.content}</pre></section>}
      <section className="event-timeline"><h3>Durable events</h3>{task.events.length ? task.events.map((event) => <div className="timeline-row" key={event.id}><i className="timeline-dot" /><div><strong>{event.type.replaceAll("_", " ")}</strong><span>{event.message} · {new Date(event.created_at).toLocaleString()}</span></div></div>) : <p className="muted">No events recorded.</p>}</section>
    </div>}

    {tab === "patch" && <div className="agent-inspector-body">
      {currentPatch ? <><div className="patch-summary"><GitBranch size={16} /><div><strong>{currentPatch.task_branch}</strong><span>{currentPatch.files.length} files · +{currentPatch.additions} −{currentPatch.deletions}</span></div><StatusBadge value={currentPatch.status} /></div><div className="changed-files">{currentPatch.files.map((file) => <div key={file.path}><code>{file.path}</code><span>+{file.additions} −{file.deletions}</span></div>)}</div>{diff.isLoading ? <LoadingState label="Loading reviewed diff" /> : diff.error ? <ErrorState error={diff.error} retry={() => diff.refetch()} /> : <pre className="patch-diff">{diff.data}</pre>}<code className="hash-line">SHA-256 {currentPatch.diff_hash}</code>{currentPatch.status === "proposed" && <div className="patch-actions"><button className="button" disabled={!confirmed || action.isPending} onClick={() => action.mutate({ path: `${taskPath}/patches/${currentPatch.id}/decision`, body: { decision: "accept", expected_hash: currentPatch.diff_hash, confirmed: true } })}><Check size={14} />Accept patch</button><button className="button secondary" disabled={!confirmed || action.isPending} onClick={() => action.mutate({ path: `${taskPath}/patches/${currentPatch.id}/decision`, body: { decision: "request_revision", expected_hash: currentPatch.diff_hash, confirmed: true } })}><RefreshCw size={14} />Request revision</button><button className="button danger" disabled={!confirmed || action.isPending} onClick={() => action.mutate({ path: `${taskPath}/patches/${currentPatch.id}/decision`, body: { decision: "reject", expected_hash: currentPatch.diff_hash, confirmed: true } })}><X size={14} />Reject</button></div>}</> : <EmptyState title="No coding patch" detail="Coding output appears here only after an isolated worktree attempt produces a Git diff." />}
    </div>}

    <div className="agent-action-bar"><label className="confirm-check"><input type="checkbox" checked={confirmed} onChange={(event) => onConfirmed(event.target.checked)} />I reviewed the task context and consequential action</label><div>{canRun && <button className="button" disabled={!confirmed || action.isPending || !task.backend_ready} onClick={() => action.mutate({ path: `${taskPath}/start`, body: { confirmed: true, asynchronous: true } })}><Play size={14} />Run</button>}{running && <button className="button danger" disabled={!confirmed || action.isPending} onClick={() => action.mutate({ path: `${taskPath}/cancel`, body: { propagate: false } })}><CircleStop size={14} />Cancel</button>}{canRetry && <button className="button secondary" disabled={!confirmed || action.isPending} onClick={() => action.mutate({ path: `${taskPath}/retry`, body: { confirmed: true, asynchronous: true } })}><RefreshCw size={14} />Retry</button>}{task.status === "needs_review" && !currentPatch && !hasSpecializedApproval && <button className="button" disabled={!confirmed || action.isPending} onClick={() => action.mutate({ path: `${taskPath}/accept`, body: { confirmed: true } })}><Check size={14} />Accept verified output</button>}</div></div>
    {action.error && <div className="inline-error" role="alert">{action.error.message}</div>}{message && <p className="agent-action-message">{message}</p>}
    {tasks.length > 1 && <section className="handoff-composer"><h3><Send size={14} />Structured handoff</h3><select aria-label="Handoff target" value={handoffTarget} onChange={(event) => setHandoffTarget(event.target.value)}><option value="">Select target task</option>{tasks.filter((item) => item.id !== task.id).map((item) => <option value={item.id} key={item.id}>{item.title} · {item.backend}</option>)}</select><textarea aria-label="Handoff summary" value={handoffSummary} onChange={(event) => setHandoffSummary(event.target.value)} placeholder="Verified facts, unresolved issues, and recommended next action" /><button className="button secondary" disabled={!handoffTarget || !handoffSummary || action.isPending} onClick={() => action.mutate({ path: `/projects/${task.project_id}/agents/handoffs`, body: { source_task_id: task.id, target_task_id: handoffTarget, summary: handoffSummary, verification_status: currentAttempt?.verification_report_id ? "passed" : "not_run", recommended_next_action: handoffSummary } })}><Send size={14} />Create handoff</button></section>}
  </section>
}

function DagView({ tasks, selected, onSelect, inspector }: { tasks: AgentTask[]; selected?: AgentTask; onSelect: (task: AgentTask) => void; inspector: ReactNode }) {
  const projectId = selected?.project_id ?? tasks[0]?.project_id
  const projectTasks = tasks.filter((task) => task.project_id === projectId)
  const levels = taskLevels(projectTasks)
  const nodes: Node[] = projectTasks.map((task, index) => ({ id: task.id, data: { label: <div className="dag-node-label"><strong>{task.title}</strong><span>{task.backend} · {task.status}</span></div> }, position: { x: (levels.get(task.id) ?? 0) * 260, y: index * 92 }, className: `agent-dag-node ${selected?.id === task.id ? "selected" : ""}` }))
  const edges: Edge[] = projectTasks.flatMap((task) => task.dependency_ids.map((dependency) => ({ id: `${dependency}-${task.id}`, source: dependency, target: task.id, markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 } })))
  return <div className="agent-dag-layout"><section className="agent-dag-canvas"><header><div><h2>Task dependency graph</h2><span>{projectId ?? "No project"} · scheduling is dependency-aware</span></div><select aria-label="Focus DAG task" value={selected?.id ?? ""} onChange={(event) => { const task = projectTasks.find((item) => item.id === event.target.value); if (task) onSelect(task) }}><option value="">Focus task</option>{projectTasks.map((task) => <option value={task.id} key={task.id}>{task.title}</option>)}</select><div className="dag-legend"><i />ready <i />blocked <i />human gate</div></header>{nodes.length ? <ReactFlow nodes={nodes} edges={edges} onNodeClick={(_event, node) => { const task = projectTasks.find((item) => item.id === node.id); if (task) onSelect(task) }} fitView fitViewOptions={{ padding: 0.25 }} minZoom={0.3} maxZoom={1.4}><Background gap={20} size={1} /><MiniMap pannable /><Controls showInteractive={false} /></ReactFlow> : <EmptyState title="No task DAG" detail="Create tasks and select dependencies to make orchestration visible." />}</section>{inspector}</div>
}

function ApprovalInbox({ approvals, tasks, confirmed, onConfirmed, onSelect, action }: { approvals: AgentApproval[]; tasks: AgentTask[]; confirmed: boolean; onConfirmed: (value: boolean) => void; onSelect: (task: AgentTask, tab: InspectorTab) => void; action: AgentAction }) {
  const pending = approvals.filter((approval) => approval.status === "pending")
  const decide = (approval: AgentApproval, approve: boolean) => {
    const task = tasks.find((item) => item.id === approval.task_id)
    if (!task) return
    const base = `/projects/${task.project_id}/agents/${task.id}`
    if (approve && approval.kind === "patch" && approval.object_id) {
      action.mutate({ path: `${base}/patches/${approval.object_id}/decision`, body: { decision: "accept", expected_hash: approval.payload_hash, confirmed: true } })
    } else if (approve && approval.kind === "writing_patch" && approval.object_id) {
      action.mutate({ path: `${base}/writing/accept`, body: { patch_id: approval.object_id, expected_hash: approval.payload_hash, confirmed: true } })
    } else if (approve && approval.kind === "experiment") {
      action.mutate({ path: `${base}/experiment/launch`, body: { approval_id: approval.id, expected_hash: approval.payload_hash, confirmed: true } })
    } else if (approve && approval.kind === "claim") {
      action.mutate({ path: `${base}/claim/accept`, body: { approval_id: approval.id, expected_hash: approval.payload_hash, confirmed: true } })
    } else {
      action.mutate({ path: `${base}/approvals/${approval.id}/${approve ? "approve" : "reject"}`, body: { expected_hash: approval.payload_hash, decided_by: "researcher" } })
    }
  }
  return <section className="approval-inbox"><header><div><h2>Approval inbox</h2><p>Hash-bound gates for commands, patches, writing, experiments, and claims.</p></div><label className="confirm-check"><input type="checkbox" checked={confirmed} onChange={(event) => onConfirmed(event.target.checked)} />I reviewed the selected payload hashes</label></header>{pending.length ? <div className="approval-grid">{pending.map((approval) => { const task = tasks.find((item) => item.id === approval.task_id); return <article key={approval.id}><div className="approval-kind"><ShieldCheck size={15} /><span>{approval.kind.replaceAll("_", " ")}</span><StatusBadge value={approval.status} /></div><h3>{task?.title ?? approval.task_id}</h3><p>{approval.policy}</p><dl><div><dt>Task</dt><dd>{approval.task_id}</dd></div><div><dt>Payload hash</dt><dd><code>{approval.payload_hash}</code></dd></div><div><dt>Requested</dt><dd>{new Date(approval.requested_at).toLocaleString()}</dd></div></dl><div className="approval-actions"><button className="button secondary" onClick={() => task && onSelect(task, approval.kind === "patch" ? "patch" : "overview")}>Inspect</button><button className="button" disabled={!confirmed || action.isPending} onClick={() => decide(approval, true)}><Check size={14} />Approve</button><button className="button danger" disabled={!confirmed || action.isPending} onClick={() => decide(approval, false)}><X size={14} />Reject</button></div></article> })}</div> : <EmptyState title="No pending approvals" detail="Consequential agent outputs will appear here before canonical state changes." />}{action.error && <div className="inline-error" role="alert">{action.error.message}</div>}</section>
}

function HistoryView({ tasks, search, statusFilter, onSearch, onStatusFilter, onSelect }: { tasks: AgentTask[]; search: string; statusFilter: string; onSearch: (value: string) => void; onStatusFilter: (value: string) => void; onSelect: (task: AgentTask) => void }) {
  const attempts = tasks.flatMap((task) => task.attempts.map((attempt) => ({ task, attempt }))).sort((a, b) => b.attempt.created_at.localeCompare(a.attempt.created_at))
  return <section className="agent-history"><header><div><h2>Task and attempt history</h2><p>Prior attempts stay attributable; retry never overwrites history.</p></div><div className="history-filters"><label><Search size={14} /><input aria-label="Search history" value={search} onChange={(event) => onSearch(event.target.value)} placeholder="Search task, backend, project" /></label><select aria-label="Filter history status" value={statusFilter} onChange={(event) => onStatusFilter(event.target.value)}><option value="all">All statuses</option>{["completed", "failed", "cancelled", "needs_review", "blocked"].map((status) => <option value={status} key={status}>{status.replaceAll("_", " ")}</option>)}</select></div></header>{attempts.length ? <div className="history-table"><div className="history-table-head"><span>Task</span><span>Attempt</span><span>Backend</span><span>Verification</span><span>Status</span><span>Created</span></div>{attempts.map(({ task, attempt }) => <button key={attempt.id} onClick={() => onSelect(task)}><span><strong>{task.title}</strong><small>{task.project_id}</small></span><code>#{attempt.number}</code><span>{attempt.backend}<small>{attempt.backend_version}</small></span><span>{attempt.verification_report_id ? "recorded" : "not recorded"}</span><StatusBadge value={attempt.status} /><time>{new Date(attempt.created_at).toLocaleString()}</time></button>)}</div> : <EmptyState title="No attempts match" detail="Run a task or clear the current filters." />}</section>
}

function TaskComposer({ projects, tasks, backends, templates, onClose, onCreated }: { projects: Project[]; tasks: AgentTask[]; backends: AgentBackendReadiness[]; templates: AgentTaskTemplate[]; onClose: () => void; onCreated: (task: AgentTask) => void }) {
  const [projectId, setProjectId] = useState(projects[0]?.id ?? "")
  const [title, setTitle] = useState("")
  const [taskType, setTaskType] = useState("analysis")
  const [backend, setBackend] = useState(backends.find((item) => item.configured)?.backend ?? "manual")
  const [prompt, setPrompt] = useState("")
  const [dependencies, setDependencies] = useState<string[]>([])
  const [contextPaths, setContextPaths] = useState("")
  const [verification, setVerification] = useState("")
  const [repository, setRepository] = useState("")
  const [experimentId, setExperimentId] = useState("")
  const [remoteProfileId, setRemoteProfileId] = useState("")
  const [maxAttempts, setMaxAttempts] = useState(2)
  const [includeClaims, setIncludeClaims] = useState(true)
  const [includeRuns, setIncludeRuns] = useState(true)
  const [includePaper, setIncludePaper] = useState(false)
  const [templateId, setTemplateId] = useState("")
  const selectedTemplate = templates.find((item) => item.id === templateId)
  const create = useMutation({ mutationFn: () => api<ObjectResponse<AgentTask>>(`/projects/${projectId}/agents`, { method: "POST", body: JSON.stringify({ title, task_type: taskType, backend, prompt: prompt || title, dependency_ids: dependencies, repository_scope: taskType === "coding" && repository ? { relative_path: repository } : null, remote_experiment_scope: taskType === "experiment" && (experimentId || remoteProfileId) ? { experiment_id: experimentId || null, remote_profile_id: remoteProfileId || null } : null, context_selection: { include_project_summary: true, include_claims: includeClaims, include_runs: includeRuns, include_paper_sections: includePaper, relative_paths: contextPaths.split("\n").map((item) => item.trim()).filter(Boolean) }, execution_policy: { isolation: taskType === "coding" ? "git_worktree" : "project", command_mode: "explicit_argv", require_clean_repository: true }, verification_policy: { commands: verification ? [verification.trim().split(/\s+/)] : [] }, capability_requirements: selectedTemplate?.capability_requirements ?? [], expected_outputs: selectedTemplate?.expected_outputs ?? [taskType === "coding" ? "Reviewed Git patch" : "Reviewed structured proposal"], budget: { max_attempts: maxAttempts }, approval_policy: { before_execution: true, before_commands: true, before_patch_acceptance: true, before_experiment_submission: true, before_writing_acceptance: true, before_claim_acceptance: true } }) }), onSuccess: (response) => onCreated(response.item) })
  const candidateDependencies = tasks.filter((task) => task.project_id === projectId)
  return <section className="task-composer" role="dialog" aria-modal="true" aria-labelledby="task-composer-title"><div className="task-composer-backdrop" onClick={onClose} /><form onSubmit={(event) => { event.preventDefault(); create.mutate() }}><header><div><div className="eyebrow">Human-created orchestration</div><h2 id="task-composer-title">Create bounded agent task</h2><p>Agent output is a proposal until verification and explicit acceptance.</p></div><button type="button" className="icon-button" aria-label="Close task composer" onClick={onClose}><X size={17} /></button></header><div className="task-form-grid"><label className="wide">Reusable template<select value={templateId} onChange={(event) => { const next = templates.find((item) => item.id === event.target.value); setTemplateId(event.target.value); if (next) { setTaskType(next.task_type); setTitle(next.title); setPrompt(next.prompt) } }}><option value="">Start from a blank task</option>{templates.map((item) => <option value={item.id} key={item.id}>{item.title}</option>)}</select></label><label>Project<select required value={projectId} onChange={(event) => { setProjectId(event.target.value); setDependencies([]) }}><option value="">Select project</option>{projects.map((project) => <option value={project.id} key={project.id}>{project.title}</option>)}</select></label><label>Task type<select value={taskType} onChange={(event) => setTaskType(event.target.value)}>{["planning", "literature", "coding", "experiment", "analysis", "writing", "review", "claim", "latex"].map((value) => <option value={value} key={value}>{value}</option>)}</select></label><label className="wide">Title<input required value={title} onChange={(event) => setTitle(event.target.value)} placeholder="Reproduce baseline and summarize verified differences" /></label><label>Backend<select value={backend} onChange={(event) => setBackend(event.target.value)}>{backends.map((item) => <option value={item.backend} key={item.backend}>{item.backend} · {item.configured ? "ready" : "unavailable"}</option>)}</select></label><label>Attempt budget<input type="number" min={1} max={20} value={maxAttempts} onChange={(event) => setMaxAttempts(Number(event.target.value))} /></label>{taskType === "coding" && <label className="wide">Repository path<input required value={repository} onChange={(event) => setRepository(event.target.value)} placeholder="repositories/my-study" /></label>}{taskType === "experiment" && <><label>Experiment ID<input value={experimentId} onChange={(event) => setExperimentId(event.target.value)} placeholder="exp-baseline" /></label><label>Remote profile ID<input value={remoteProfileId} onChange={(event) => setRemoteProfileId(event.target.value)} placeholder="cluster-a" /></label></>}<label className="wide">Instructions<textarea required value={prompt} onChange={(event) => setPrompt(event.target.value)} placeholder="Describe the bounded task, expected result, and non-goals." /></label><fieldset className="wide"><legend>Dependencies</legend>{candidateDependencies.length ? <div className="dependency-picker">{candidateDependencies.map((task) => <label key={task.id}><input type="checkbox" checked={dependencies.includes(task.id)} onChange={(event) => setDependencies((current) => event.target.checked ? [...current, task.id] : current.filter((id) => id !== task.id))} />{task.title}<StatusBadge value={task.status} /></label>)}</div> : <p className="muted">No existing tasks in this project.</p>}</fieldset><fieldset className="wide"><legend>Context selection</legend><div className="context-checkboxes"><label><input type="checkbox" checked={includeClaims} onChange={(event) => setIncludeClaims(event.target.checked)} />Claims and evidence</label><label><input type="checkbox" checked={includeRuns} onChange={(event) => setIncludeRuns(event.target.checked)} />Experiments and runs</label><label><input type="checkbox" checked={includePaper} onChange={(event) => setIncludePaper(event.target.checked)} />Paper sections</label></div><textarea value={contextPaths} onChange={(event) => setContextPaths(event.target.value)} placeholder="Optional workspace-relative files, one per line" /></fieldset><label className="wide">Verification command<input value={verification} onChange={(event) => setVerification(event.target.value)} placeholder="python -m pytest tests/test_model.py" /><small>Stored and executed as explicit argv, never through a shell.</small></label></div><footer><span><ShieldCheck size={14} />Execution and acceptance gates are enabled.</span><button type="button" className="button secondary" onClick={onClose}>Cancel</button><button className="button" disabled={!projectId || !title || create.isPending}><Plus size={14} />{create.isPending ? "Creating…" : "Create task"}</button></footer>{create.error && <div className="inline-error" role="alert">{create.error.message}</div>}</form></section>
}

function AgentSection({ title, items, empty = "None recorded." }: { title: string; items: Array<string | undefined>; empty?: string }) {
  const values = items.filter(Boolean) as string[]
  return <section className="agent-section"><h3>{title}</h3>{values.length ? <ul>{values.map((item, index) => <li key={`${item}-${index}`}>{item}</li>)}</ul> : <p className="muted">{empty}</p>}</section>
}

function Metric({ label, value }: { label: string; value: string }) {
  return <div><span>{label}</span><strong>{value}</strong></div>
}

function taskLevels(tasks: AgentTask[]) {
  const values = new Map<string, number>()
  const visit = (task: AgentTask, seen = new Set<string>()): number => {
    if (values.has(task.id)) return values.get(task.id) ?? 0
    if (seen.has(task.id)) return 0
    seen.add(task.id)
    const level = task.dependency_ids.length ? 1 + Math.max(...task.dependency_ids.map((id) => { const dependency = tasks.find((item) => item.id === id); return dependency ? visit(dependency, seen) : 0 })) : 0
    values.set(task.id, level)
    return level
  }
  tasks.forEach((task) => visit(task))
  return values
}
