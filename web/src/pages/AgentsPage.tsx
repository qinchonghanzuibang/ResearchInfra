import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Bot, CheckCircle2, Play, ShieldCheck, TerminalSquare } from "lucide-react"

import { api } from "../api"
import { EmptyState, ErrorState, LoadingState, PageHeader, StatusBadge } from "../components"
import type { Collection, ObjectResponse } from "../types"

export function AgentsPage() {
  const queryClient = useQueryClient()
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const tasks = useQuery({ queryKey: ["agents"], queryFn: () => api<Collection<any>>("/agents") })
  const selected = tasks.data?.items.find((task) => task.id === selectedId) ?? tasks.data?.items[0]
  const run = useMutation({
    mutationFn: ({ backend, dryRun }: { backend: string; dryRun: boolean }) => api<ObjectResponse<any>>(`/projects/${selected.project_id}/agents/${selected.id}/run`, { method: "POST", body: JSON.stringify({ backend, dry_run: dryRun, confirmed }) }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agents"] }),
  })

  return <div className="page agents-page"><PageHeader eyebrow="Human-agent coordination" title="Agents" description="Task context, constraints, approvals, and results remain inspectable before execution." />
    {tasks.isLoading ? <LoadingState /> : tasks.error ? <ErrorState error={tasks.error} retry={() => tasks.refetch()} /> : tasks.data?.items.length ? <div className="agents-layout"><section className="agent-queue"><div className="pane-header"><div><h2>Task queue</h2><span>{tasks.data.total} tasks</span></div></div>{tasks.data.items.map((task) => <button className={`agent-queue-row ${selected?.id === task.id ? "selected" : ""}`} onClick={() => { setSelectedId(task.id); setConfirmed(false) }} key={`${task.project_id}-${task.id}`}><div className="object-icon"><Bot size={16} /></div><div><strong>{task.title}</strong><span>{task.project_id} · {task.task_type}</span></div><StatusBadge value={task.status} /></button>)}</section><section className="agent-inspector"><div className="agent-title"><div><div className="eyebrow">{selected.id}</div><h2>{selected.title}</h2></div><StatusBadge value={selected.status} /></div><div className="approval-banner"><ShieldCheck size={17} /><div><strong>Human approval {selected.requires_human_approval ? "required" : "not recorded"}</strong><span>No shell command runs silently.</span></div></div><AgentSection title="Prompt" items={[selected.prompt]} /><AgentSection title="Context files" items={selected.context_files} /><AgentSection title="Expected outputs" items={selected.expected_outputs} /><AgentSection title="Constraints" items={selected.constraints} /><AgentSection title="Safe commands" items={selected.safe_commands} empty="No shell commands are declared." /><AgentSection title="Verification" items={selected.verification_commands} /><div className="agent-run-controls"><button className="button secondary" onClick={() => run.mutate({ backend: "manual", dryRun: true })}><TerminalSquare size={15} />Render manual task</button><button className="button secondary" onClick={() => run.mutate({ backend: "shell", dryRun: true })}><Play size={15} />Dry-run shell</button>{selected.safe_commands.length > 0 && <><label className="confirm-check"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />I reviewed the declared safe commands</label><button className="button" disabled={!confirmed || run.isPending} onClick={() => run.mutate({ backend: "shell", dryRun: false })}><Play size={15} />Run confirmed shell</button></>}</div>{run.error && <div className="inline-error">{run.error.message}</div>}{run.data && <ResultLog result={run.data.item} />}{selected.results?.map((result: any, index: number) => <ResultLog key={index} result={result} />)}</section></div> : <EmptyState title="No agent tasks" detail="Create a project task to establish context, expected outputs, constraints, and approval state." />}
  </div>
}

function AgentSection({ title, items, empty = "None recorded." }: { title: string; items: Array<string | undefined>; empty?: string }) { const values = items.filter(Boolean) as string[]; return <section className="agent-section"><h3>{title}</h3>{values.length ? <ul>{values.map((item) => <li key={item}>{item}</li>)}</ul> : <p className="muted">{empty}</p>}</section> }
function ResultLog({ result }: { result: any }) { return <section className="result-log"><div className="row-title"><strong>Task result</strong><StatusBadge value={result.status || "recorded"} /></div>{result.instructions && <pre>{result.instructions}</pre>}{result.stdout && <><h4>stdout</h4><pre>{result.stdout}</pre></>}{result.stderr && <><h4>stderr</h4><pre>{result.stderr}</pre></>}{result.message && <p>{result.message}</p>}{result.returncode === 0 && <div className="inline-meta"><CheckCircle2 size={14} />Completed without a shell error</div>}</section> }
