import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import * as Tabs from "@radix-ui/react-tabs"
import {
  AlertTriangle,
  ArrowLeft,
  BookOpen,
  Bot,
  CheckCircle2,
  FileCheck2,
  FileText,
  Link2,
  Link2Off,
  Plus,
  RefreshCw,
  Save,
  Search,
} from "lucide-react"
import ReactMarkdown from "react-markdown"
import { Link, useParams, useSearchParams } from "react-router-dom"

import { ApiError, api } from "../api"
import { EmptyState, ErrorState, LoadingState, PageHeader, Panel, StatusBadge, WarningList } from "../components"
import type {
  CandidateClaim,
  Claim,
  Collection,
  DraftFile,
  Evidence,
  EvidenceSuggestion,
  ObjectResponse,
  Project,
  ProjectDetail,
  RetrievalHit,
} from "../types"

const tabs = ["overview", "literature", "experiments", "results", "claims", "draft", "submission", "agents", "activity"]

export function ProjectPage() {
  const { projectId = "" } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const tab = searchParams.get("tab") ?? "overview"
  const detail = useQuery({ queryKey: ["project", projectId], queryFn: () => api<ObjectResponse<ProjectDetail>>(`/projects/${projectId}`) })
  if (detail.isLoading) return <LoadingState />
  if (detail.error) return <ErrorState error={detail.error} retry={() => detail.refetch()} />
  const data = detail.data!.item

  return <div className="page project-page">
    <Link className="back-link" to="/projects"><ArrowLeft size={14} />All projects</Link>
    <PageHeader eyebrow={data.project.id} title={data.project.title} description={data.project.research_question || "Research question not set."} actions={<StatusBadge value={data.project.status} />} />
    <WarningList warnings={data.warnings} />
    <Tabs.Root value={tab} onValueChange={(value) => setSearchParams({ tab: value })} className="project-tabs">
      <Tabs.List className="tabs-list" aria-label="Project workbench sections">
        {tabs.map((value) => <Tabs.Trigger value={value} key={value}>{value}</Tabs.Trigger>)}
      </Tabs.List>
      <Tabs.Content value="overview"><Overview project={data.project} /></Tabs.Content>
      <Tabs.Content value="literature"><Literature project={data.project} /></Tabs.Content>
      <Tabs.Content value="experiments"><Experiments data={data} /></Tabs.Content>
      <Tabs.Content value="results"><Results data={data} /></Tabs.Content>
      <Tabs.Content value="claims"><ClaimsWorkbench projectId={projectId} initial={data.claims} /></Tabs.Content>
      <Tabs.Content value="draft"><DraftWorkbench projectId={projectId} drafts={data.drafts} /></Tabs.Content>
      <Tabs.Content value="submission"><Submission project={data.project} /></Tabs.Content>
      <Tabs.Content value="agents"><ProjectAgents projectId={projectId} tasks={data.agents} /></Tabs.Content>
      <Tabs.Content value="activity"><Activity projectId={projectId} /></Tabs.Content>
    </Tabs.Root>
  </div>
}

function Overview({ project }: { project: Project }) {
  const queryClient = useQueryClient()
  const [form, setForm] = useState({ title: project.title, description: project.description ?? "", thesis: project.thesis ?? "", research_question: project.research_question ?? "", motivation: project.motivation ?? "", status: project.status, owner: project.owner ?? "", target_venue: project.target_venue ?? "", open_questions: project.open_questions.join("\n"), decisions: project.decisions.join("\n"), risks: project.risks.join("\n"), next_actions: project.next_actions.join("\n") })
  const save = useMutation({
    mutationFn: () => api<ObjectResponse<Project>>(`/projects/${project.id}`, { method: "PATCH", body: JSON.stringify({ ...form, open_questions: lines(form.open_questions), decisions: lines(form.decisions), risks: lines(form.risks), next_actions: lines(form.next_actions) }) }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["project", project.id] }),
  })
  const field = (key: keyof typeof form) => ({ value: form[key], onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => setForm((current) => ({ ...current, [key]: event.target.value })) })
  return <div className="overview-grid"><Panel title="Research definition" subtitle="Editable canonical project fields" className="span-2"><form className="project-form" onSubmit={(event) => { event.preventDefault(); save.mutate() }}><label className="span-2">Title<input {...field("title")} /></label><label className="span-2">Description<textarea rows={2} {...field("description")} /></label><label className="span-2">Thesis<textarea rows={3} {...field("thesis")} /></label><label className="span-2">Research question<textarea rows={3} {...field("research_question")} /></label><label className="span-2">Motivation<textarea rows={3} {...field("motivation")} /></label><label>Status<select {...field("status")}><option>planning</option><option>active</option><option>paused</option><option>submitted</option><option>archived</option></select></label><label>Owner<input {...field("owner")} placeholder="Unassigned" /></label><label>Target venue<input {...field("target_venue")} placeholder="e.g. arxiv" /></label><div /><label>Open questions<textarea rows={6} {...field("open_questions")} /></label><label>Decisions<textarea rows={6} {...field("decisions")} /></label><label>Risks<textarea rows={6} {...field("risks")} /></label><label>Next actions<textarea rows={6} {...field("next_actions")} /></label><div className="form-footer span-2">{save.error && <span className="inline-error">{save.error.message}</span>}<button className="button" disabled={save.isPending}><Save size={15} />Save project</button></div></form></Panel><Panel title="Linked state"><DefinitionList values={{ Ideas: project.ideas, Papers: project.papers, Readings: project.readings, Experiments: project.experiments, Claims: project.claims }} /></Panel></div>
}

function Literature({ project }: { project: Project }) {
  return <div className="three-columns"><Panel title="Paper Cards">{project.papers.length ? project.papers.map((item) => <Link className="simple-row" to={`/library?focus=${item}`} key={item}><BookOpen size={15} />{item}</Link>) : <EmptyState title="No linked papers" detail="Link a Paper Card from the Library or project actions." />}</Panel><Panel title="Readings">{project.readings.length ? project.readings.map((item) => <Link className="simple-row" to={`/library?focus=${item}`} key={item}><FileText size={15} />{item}</Link>) : <EmptyState title="No readings" detail="Reading passes connected to this project will appear here." />}</Panel><Panel title="Ideas">{project.ideas.length ? project.ideas.map((item) => <Link className="simple-row" to={`/library?focus=${item}`} key={item}><Link2 size={15} />{item}</Link>) : <EmptyState title="No linked ideas" detail="This manually created project has no Idea Card link." />}</Panel></div>
}

function Experiments({ data }: { data: ProjectDetail }) {
  const queryClient = useQueryClient()
  const [experimentId, setExperimentId] = useState(data.experiments[0]?.id ?? "")
  const [metrics, setMetrics] = useState("")
  const plan = useMutation({ mutationFn: () => api(`/projects/${data.project.id}/experiments/plan`, { method: "POST" }), onSuccess: () => queryClient.invalidateQueries({ queryKey: ["project", data.project.id] }) })
  const run = useMutation({ mutationFn: () => api(`/projects/${data.project.id}/runs`, { method: "POST", body: JSON.stringify({ experiment_id: experimentId, metrics: parseMetrics(metrics) }) }), onSuccess: () => { setMetrics(""); queryClient.invalidateQueries({ queryKey: ["project", data.project.id] }) } })
  return <div className="workbench-stack"><div className="section-actions"><div><h2>Experiments and runs</h2><p>Missing values stay empty; recorded metrics come only from explicit runs.</p></div><button className="button secondary" onClick={() => plan.mutate()}><Plus size={15} />Plan experiment</button></div>{data.experiments.length ? <div className="experiment-grid">{data.experiments.map((experiment) => <Panel key={experiment.id} title={experiment.title}><div className="row-title"><StatusBadge value={experiment.status} /><span>{experiment.run_count} runs</span></div><Coverage label="Baseline coverage" value={experiment.baselines.length} /><Coverage label="Ablation coverage" value={experiment.ablations.length} /><div className="inline-meta">{experiment.plan_path || "No plan file"}</div></Panel>)}</div> : <EmptyState title="No experiment plan" detail="Plan an experiment before recording runs or results." />}
    <Panel title="Run registry" subtitle="Every metric retains its run and experiment provenance">{data.runs.length ? <div className="data-table"><div className="table-row table-head"><span>Run</span><span>Experiment</span><span>Status</span><span>Metrics</span></div>{data.runs.map((item) => <div className="table-row" key={item.id}><strong>{item.id}</strong><span>{item.experiment_id}</span><StatusBadge value={item.status} /><code>{Object.entries(item.metrics).map(([key, value]) => `${key}=${String(value)}`).join(", ") || "No metrics"}</code></div>)}</div> : <EmptyState title="No runs recorded" detail="The interface will not invent experimental values." />}</Panel>
    {data.experiments.length > 0 && <Panel title="Add explicit run"><form className="inline-form" onSubmit={(event) => { event.preventDefault(); run.mutate() }}><label>Experiment<select value={experimentId} onChange={(event) => setExperimentId(event.target.value)}>{data.experiments.map((item) => <option value={item.id} key={item.id}>{item.id}</option>)}</select></label><label className="grow">Metrics<input value={metrics} onChange={(event) => setMetrics(event.target.value)} placeholder="accuracy=0.91, status=verified" /></label><button className="button">Add run</button></form>{run.error && <div className="inline-error">{run.error.message}</div>}</Panel>}</div>
}

function Results({ data }: { data: ProjectDetail }) {
  const queryClient = useQueryClient()
  const table = useMutation({ mutationFn: () => api(`/projects/${data.project.id}/tables/from-runs`, { method: "POST" }), onSuccess: () => queryClient.invalidateQueries({ queryKey: ["project", data.project.id] }) })
  return <div className="workbench-stack"><div className="section-actions"><div><h2>Run-grounded results</h2><p>Metrics, tables, and figures stay linked to their input records.</p></div><button className="button secondary" onClick={() => table.mutate()}>Create table from runs</button></div><Panel title="Metrics">{data.results.metrics.length ? <div className="data-table"><div className="table-row table-head"><span>Metric</span><span>Value</span><span>Run</span><span>Source</span></div>{data.results.metrics.map((metric) => <div className="table-row" key={metric.id}><strong>{metric.name}</strong><code>{String(metric.value)}</code><span>{metric.run_id}</span><span className="truncate">{metric.source_path}</span></div>)}</div> : <EmptyState title="No run-grounded metrics" detail="Record a run before creating result summaries." />}</Panel><div className="two-columns"><Panel title="Tables">{data.results.tables.length ? data.results.tables.map((item) => <ArtifactCard key={item.id} item={item} />) : <EmptyState title="No tables" detail="Tables can be created only from stored run metrics." />}</Panel><Panel title="Figures">{data.results.figures.length ? data.results.figures.map((item) => <ArtifactCard key={item.id} item={item} />) : <EmptyState title="No figures" detail="Figure provenance will appear after a figure record exists." />}</Panel></div></div>
}

function ClaimsWorkbench({ projectId, initial }: { projectId: string; initial: Claim[] }) {
  const queryClient = useQueryClient()
  const [filter, setFilter] = useState("all")
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [candidateSearch, setCandidateSearch] = useState("")
  const [newText, setNewText] = useState("")
  const [suggestions, setSuggestions] = useState<EvidenceSuggestion[]>([])
  const claimsQuery = useQuery({ queryKey: ["claims", projectId], initialData: { items: initial, total: initial.length }, queryFn: () => api<Collection<Claim>>(`/projects/${projectId}/claims`) })
  const evidence = useQuery({ queryKey: ["evidence", projectId], queryFn: () => api<Collection<Evidence>>(`/evidence?project_id=${projectId}`) })
  const filtered = claimsQuery.data.items.filter((claim) => filter === "all" || claim.support_state === filter || claim.status === filter)
  const selected = filtered.find((claim) => claim.id === selectedId) ?? filtered[0]
  const check = useMutation({ mutationFn: () => api(`/projects/${projectId}/claims/check`, { method: "POST" }), onSuccess: () => { queryClient.invalidateQueries({ queryKey: ["claims", projectId] }); queryClient.invalidateQueries({ queryKey: ["project", projectId] }) } })
  const create = useMutation({ mutationFn: (text: string) => api(`/projects/${projectId}/claims`, { method: "POST", body: JSON.stringify({ text }) }), onSuccess: () => { setNewText(""); queryClient.invalidateQueries({ queryKey: ["claims", projectId] }) } })
  const attach = useMutation({ mutationFn: ({ kind, reference, relationship = "supports" }: { kind: string; reference: string; relationship?: string }) => api(`/projects/${projectId}/claims/${selected?.id}/evidence`, { method: "POST", body: JSON.stringify({ kind, reference, relationship }) }), onSuccess: () => queryClient.invalidateQueries({ queryKey: ["claims", projectId] }) })
  const detach = useMutation({ mutationFn: ({ kind, ref }: { kind: string; ref: string }) => api(`/projects/${projectId}/claims/${selected?.id}/evidence/${kind}/${ref}`, { method: "DELETE" }), onSuccess: () => queryClient.invalidateQueries({ queryKey: ["claims", projectId] }) })
  const manage = useMutation({ mutationFn: () => api(`/projects/${projectId}/claims`, { method: "POST", body: JSON.stringify({ text: selected?.text }) }), onSuccess: () => queryClient.invalidateQueries({ queryKey: ["claims", projectId] }) })
  const findEvidence = useMutation({ mutationFn: () => api<Collection<EvidenceSuggestion>>(`/projects/${projectId}/claims/evidence-suggestions`, { method: "POST", body: JSON.stringify({ claim_text: selected?.text }) }), onSuccess: (response) => setSuggestions(response.items) })
  const numeric = useMutation({ mutationFn: () => api<ObjectResponse<{ status: string; message: string; evidence_id?: string; needs_human_verification: boolean }>>(`/projects/${projectId}/claims/${selected?.id}/numeric-check`, { method: "POST" }) })
  const candidates = (evidence.data?.items ?? []).filter((item) => item.quote.toLowerCase().includes(candidateSearch.toLowerCase()))

  return <div className="claims-workbench">
    <section className="claim-list-pane"><div className="pane-header"><div><h2>Claims</h2><span>{claimsQuery.data.total} tracked</span></div><button className="icon-button" onClick={() => check.mutate()} aria-label="Re-run claim checks"><RefreshCw size={16} /></button></div><div className="claim-filters">{["all", "supported", "partial", "missing", "challenged", "contradicted"].map((value) => <button className={filter === value ? "active" : ""} key={value} onClick={() => setFilter(value)}>{value}</button>)}</div><div className="claim-list">{filtered.map((claim) => <button className={`claim-row ${selected?.id === claim.id ? "selected" : ""}`} onClick={() => setSelectedId(claim.id)} key={claim.id}><StatusDot state={claim.support_state} /><span>{claim.text}</span></button>)}</div><form className="new-claim" onSubmit={(event) => { event.preventDefault(); create.mutate(newText) }}><textarea value={newText} onChange={(event) => setNewText(event.target.value)} placeholder="Add a falsifiable claim…" /><button className="button small" disabled={!newText.trim()}><Plus size={14} />Add claim</button></form></section>
    <section className="claim-detail-pane">{selected ? <><div className="eyebrow">Selected claim</div><h2>{selected.text}</h2><div className="row-title"><StatusBadge value={selected.status} /><StatusBadge value={selected.support_state} /></div>{!selected.managed && <div className="callout"><AlertTriangle size={16} /><div><strong>Legacy inline claim</strong><p>Convert this claim to a durable claim file before editing evidence relationships.</p><button className="button small secondary" onClick={() => manage.mutate()}>Manage claim</button></div></div>}<WarningList warnings={selected.warnings} /><div className="detail-section"><h3>Draft occurrences</h3>{selected.draft_occurrences.length ? selected.draft_occurrences.map((item) => <div className="simple-row" key={`${item.relative_path}-${item.offset}`}><FileText size={14} /><span>{item.relative_path} · character {item.offset}</span></div>) : <p className="muted">No exact draft occurrence discovered.</p>}</div><div className="detail-section"><h3>Conservative checks</h3><p className="muted">A relationship remains partial until the checker and a human verify entailment. Numeric checks only compare one clear number against one linked run, metric, or table value.</p><button className="button small secondary" disabled={!selected.managed || numeric.isPending} onClick={() => numeric.mutate()}>Check numeric consistency</button>{numeric.data && <div className="numeric-check-result"><StatusBadge value={numeric.data.item.status} /><span>{numeric.data.item.message}</span>{numeric.data.item.needs_human_verification && <strong>Needs human verification</strong>}</div>}{numeric.error && <div className="inline-error">{numeric.error.message}</div>}</div></> : <EmptyState title="No claims" detail="Add a claim to begin evidence review." />}</section>
    <section className="claim-evidence-pane"><div className="pane-header"><div><h2>Evidence</h2><span>Linked and candidate records</span></div><button className="button small secondary" disabled={!selected || findEvidence.isPending} onClick={() => findEvidence.mutate()}><Search size={14} />Find evidence</button></div>{selected?.evidence.length ? <div className="linked-evidence">{selected.evidence.map((item) => { const span = evidence.data?.items.find((candidate) => candidate.id === item.ref); return <div className="evidence-card" key={`${item.kind}-${item.ref}`}><div className="row-title"><StatusBadge value={item.relationship || "linked"} /><span>{item.kind}</span></div><strong>{item.ref}</strong>{span && <><blockquote>{span.quote}</blockquote><Link className="text-button" to={`/library?focus=${span.document_id}`}>{span.document_id} · {span.chunk_id || "exact text"}</Link></>}{item.note && <p>{item.note}</p>}{selected.managed && <button className="text-button danger" onClick={() => detach.mutate({ kind: item.kind, ref: item.ref })}><Link2Off size={14} />Detach</button>}</div> })}</div> : <div className="missing-evidence"><Link2Off size={18} /><strong>Missing evidence link</strong><span>This is different from an invalid reference: no relationship has been recorded.</span></div>}{findEvidence.error && <div className="inline-error">{findEvidence.error.message}</div>}{suggestions.length > 0 && <div className="semantic-suggestions"><div className="pane-label">Ranked suggestions · human review required</div>{suggestions.map((item) => <div className="candidate-card" key={item.hit.unit_id}><div className="row-title"><StatusBadge value={item.suggestion} /><code>rank {item.hit.combined_rank}</code></div><blockquote>{item.hit.excerpt.replaceAll("<mark>", "").replaceAll("</mark>", "")}</blockquote><p>{item.rationale}</p><div className="inline-meta">{item.hit.relative_path}</div><button className="button small secondary" disabled={!selected?.managed || attach.isPending} onClick={() => attach.mutate(attachmentFor(item.hit, item.suggestion))}><Link2 size={14} />Attach reviewed suggestion</button></div>)}</div>}<label className="pane-search"><Search size={14} /><input value={candidateSearch} onChange={(event) => setCandidateSearch(event.target.value)} placeholder="Search saved evidence" /></label><div className="candidate-list">{candidates.map((item) => <div className="candidate-card" key={item.id}><blockquote>{item.quote}</blockquote><div className="inline-meta">{item.document_id} · {item.chunk_id || "exact text"}</div><button className="button small secondary" disabled={!selected?.managed || attach.isPending} onClick={() => attach.mutate({ kind: "evidence_span", reference: item.id })}><Link2 size={14} />Attach</button></div>)}{!candidates.length && <EmptyState title="No candidate spans" detail="Save exact extracted text from the Library and link it to this project." />}</div></section>
  </div>
}

function DraftWorkbench({ projectId, drafts }: { projectId: string; drafts: DraftFile[] }) {
  const [selectedPath, setSelectedPath] = useState(drafts[0]?.relative_path ?? "")
  const selected = drafts.find((item) => item.relative_path === selectedPath) ?? drafts[0]
  if (!selected) return <EmptyState title="No draft files" detail="Create a draft outline or initialize a paper before editing." />
  return <div className="draft-workbench"><aside className="draft-files"><div className="pane-label">Project drafts</div>{drafts.map((draft) => <button className={draft.relative_path === selected.relative_path ? "active" : ""} key={draft.relative_path} onClick={() => setSelectedPath(draft.relative_path)}><FileText size={15} /><span>{draft.title}</span><small>{draft.format}</small></button>)}</aside><DraftEditor key={selected.relative_path} projectId={projectId} draft={selected} /></div>
}

function DraftEditor({ projectId, draft }: { projectId: string; draft: DraftFile }) {
  const queryClient = useQueryClient()
  const [content, setContent] = useState("")
  const [hash, setHash] = useState(draft.content_hash)
  const [dirty, setDirty] = useState(false)
  const [conflict, setConflict] = useState("")
  const [candidates, setCandidates] = useState<CandidateClaim[]>([])
  const file = useQuery({ queryKey: ["draft-file", draft.relative_path], queryFn: () => api<ObjectResponse<{ content: string; content_hash: string }>>(`/drafts/file?path=${encodeURIComponent(draft.relative_path)}`) })
  const displayContent = dirty ? content : (file.data?.item.content ?? "")
  const effectiveHash = dirty ? hash : (file.data?.item.content_hash ?? hash)
  const save = useMutation({ mutationFn: () => api<ObjectResponse<{ content_hash: string }>>(`/drafts/file?path=${encodeURIComponent(draft.relative_path)}`, { method: "PUT", body: JSON.stringify({ content: displayContent, expected_hash: effectiveHash }) }), onSuccess: (response) => { setHash(response.item.content_hash); setDirty(false); setConflict("") }, onError: (error) => { if (error instanceof ApiError && error.status === 409) setConflict(error.message) } })
  const extract = useMutation({ mutationFn: () => api<Collection<CandidateClaim>>(`/projects/${projectId}/claims/extract`, { method: "POST", body: JSON.stringify({ relative_path: draft.relative_path }) }), onSuccess: (response) => setCandidates(response.items) })
  const accept = useMutation({ mutationFn: (candidate: CandidateClaim) => api(`/projects/${projectId}/claims/accept`, { method: "POST", body: JSON.stringify({ candidate }) }), onSuccess: (_response, candidate) => { setCandidates((items) => items.filter((item) => item.id !== candidate.id)); queryClient.invalidateQueries({ queryKey: ["claims", projectId] }); queryClient.invalidateQueries({ queryKey: ["project", projectId] }) } })
  if (file.isLoading) return <LoadingState />
  if (file.error) return <ErrorState error={file.error} />
  return <section className="draft-editor"><div className="editor-toolbar"><div><strong>{draft.title}</strong><span>{dirty ? "Unsaved changes" : "Saved"}</span></div><div className="row-actions"><button className="button secondary" onClick={() => extract.mutate()} disabled={dirty || extract.isPending}><FileCheck2 size={15} />Extract candidate claims</button><button className="button" onClick={() => save.mutate()} disabled={!dirty || save.isPending}><Save size={15} />Save</button></div></div>{conflict && <div className="conflict-message" role="alert"><AlertTriangle size={17} /><div><strong>External edit conflict</strong><p>{conflict}</p><button className="button small secondary" onClick={() => { file.refetch(); setDirty(false); setConflict("") }}>Reload external version</button></div></div>}{extract.error && <div className="inline-error">{extract.error.message}</div>}{candidates.length > 0 && <div className="candidate-review"><div><strong>Candidate claims</strong><span>Nothing becomes canonical until you accept it.</span></div>{candidates.map((candidate) => <div className="candidate-claim-card" key={candidate.id}><div className="row-title"><StatusBadge value={candidate.claim_type} /><code>{candidate.start_char}–{candidate.end_char}</code></div><label>Editable claim text<textarea rows={2} value={candidate.candidate_text} onChange={(event) => setCandidates((items) => items.map((item) => item.id === candidate.id ? { ...item, candidate_text: event.target.value } : item))} /></label><div className="row-actions"><button className="button small ghost" onClick={() => setCandidates((items) => items.filter((item) => item.id !== candidate.id))}>Reject</button><button className="button small" disabled={accept.isPending || !candidate.candidate_text.trim()} onClick={() => accept.mutate(candidate)}>Accept claim</button></div></div>)}</div>}<div className="editor-split"><textarea aria-label="Draft editor" value={displayContent} onChange={(event) => { setContent(event.target.value); setDirty(true); if (!dirty) setHash(file.data!.item.content_hash) }} spellCheck="true" /><div className="markdown-preview">{draft.format === "md" ? <ReactMarkdown>{displayContent}</ReactMarkdown> : <pre>{displayContent}</pre>}</div></div><div className="editor-footer"><span>Optimistic concurrency · {effectiveHash.slice(0, 10)}</span><Link className="text-button" to={`/projects/${projectId}?tab=claims`}>Review claim warnings</Link><Link className="text-button" to={`/projects/${projectId}?tab=submission`}>Run paper checks</Link></div></section>
}

function Submission({ project }: { project: Project }) {
  const [venue, setVenue] = useState(project.target_venue || "arxiv")
  const [phase, setPhase] = useState("draft")
  const [confirmed, setConfirmed] = useState(false)
  const report = useMutation({ mutationFn: () => api<ObjectResponse<{ content: string; relative_path: string }>>(`/projects/${project.id}/paper-check/report?venue=${venue}`) })
  const initialize = useMutation({ mutationFn: () => api<ObjectResponse<{ tex_path: string }>>(`/projects/${project.id}/paper/init`, { method: "POST", body: JSON.stringify({ venue }) }) })
  const check = useMutation({ mutationFn: () => api<ObjectResponse<{ warnings: string[]; report_path: string }>>(`/projects/${project.id}/paper-check?venue=${venue}`, { method: "POST" }), onSuccess: () => report.mutate() })
  const pack = useMutation({ mutationFn: () => api<ObjectResponse<{ package_path: string; zip_path: string }>>(`/projects/${project.id}/paper-package`, { method: "POST", body: JSON.stringify({ venue, phase, confirmed }) }) })
  return <div className="two-columns"><Panel title="Paper checks" subtitle="Conservative checks write a local report"><label>Venue<select value={venue} onChange={(event) => setVenue(event.target.value)}><option>arxiv</option><option>acl</option><option>neurips</option><option>iclr</option><option>icml</option></select></label><div className="row-actions"><button className="button secondary section-button" onClick={() => initialize.mutate()}>Initialize venue paper</button><button className="button section-button" onClick={() => check.mutate()}><FileCheck2 size={15} />Run paper checks</button></div>{initialize.data && <div className="healthy-state">Created {initialize.data.item.tex_path}</div>}{initialize.error && <div className="inline-error">{initialize.error.message}</div>}{check.data && <><WarningList warnings={check.data.item.warnings} /><div className="inline-meta">{check.data.item.report_path}</div></>}{report.data && <pre className="check-report">{report.data.item.content}</pre>}</Panel><Panel title="Submission accountability"><div className="check-list"><div><CheckCircle2 size={16} /><span>Canonical draft stays in the project</span></div><div><CheckCircle2 size={16} /><span>Packaging requires an explicit user action</span></div><div><AlertTriangle size={16} /><span>Warnings do not certify scientific correctness</span></div></div><label>Package phase<select value={phase} onChange={(event) => setPhase(event.target.value)}><option value="draft">Draft</option><option value="anonymous">Anonymous review</option><option value="camera-ready">Camera ready</option><option value="arxiv">arXiv</option></select></label><label className="confirm-check"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />I reviewed the check warnings and package phase</label><button className="button section-button" disabled={!confirmed || pack.isPending} onClick={() => pack.mutate()}>Create local package</button>{pack.data && <div className="healthy-state">Created {pack.data.item.zip_path}</div>}{pack.error && <div className="inline-error">{pack.error.message}</div>}</Panel></div>
}

function ProjectAgents({ projectId, tasks }: { projectId: string; tasks: any[] }) {
  const queryClient = useQueryClient()
  const [title, setTitle] = useState("")
  const create = useMutation({ mutationFn: () => api(`/projects/${projectId}/agents`, { method: "POST", body: JSON.stringify({ task_type: "writing", title }) }), onSuccess: () => { setTitle(""); queryClient.invalidateQueries({ queryKey: ["project", projectId] }) } })
  return <div className="two-columns"><Panel title="Agent tasks">{tasks.length ? tasks.map((task) => <div className="agent-card" key={task.id}><div className="row-title"><strong>{task.title}</strong><StatusBadge value={task.status} /></div><p>{task.prompt}</p><div className="inline-meta">{task.backend} · approval {task.requires_human_approval ? "required" : "not required"}</div></div>) : <EmptyState title="No project tasks" detail="Agent work starts from an inspectable task specification." />}</Panel><Panel title="Create reviewed task"><form onSubmit={(event) => { event.preventDefault(); create.mutate() }}><label>Task title<input value={title} onChange={(event) => setTitle(event.target.value)} placeholder="Review claim evidence" /></label><button className="button section-button" disabled={!title.trim()}><Bot size={15} />Create manual task</button></form></Panel></div>
}

function Activity({ projectId }: { projectId: string }) {
  const changes = useQuery({ queryKey: ["changes"], queryFn: () => api<Collection<any>>("/changes") })
  const items = changes.data?.items.filter((item) => item.object_id === projectId || String(item.relative_path).includes(projectId.replace("project-", ""))) ?? []
  return <Panel title="Project activity" subtitle="Metadata-only audit records and external changes">{items.length ? items.map((item, index) => <div className="timeline-row" key={item.operation_id || index}><span className="timeline-dot" /><div><strong>{item.relative_path}</strong><span>{item.operation} · {item.timestamp}</span></div></div>) : <EmptyState title="No project activity recorded" detail="GUI mutations and detected file changes will appear here." />}</Panel>
}

function Coverage({ label, value }: { label: string; value: number }) { return <div className="coverage-row"><span>{label}</span><strong>{value ? `${value} defined` : "missing"}</strong><div className={`coverage-bar ${value ? "filled" : ""}`} /></div> }
function StatusDot({ state }: { state: string }) { return <span className={`status-dot ${state}`} title={state} /> }
function ArtifactCard({ item }: { item: any }) { return <div className="artifact-card"><div className="row-title"><strong>{item.title}</strong><StatusBadge value={item.warnings?.length ? "warning" : "ready"} /></div><p>{item.path}</p><div className="inline-meta">{(item.source_run_ids || item.input_run_ids || []).join(", ") || "No run inputs"}</div><WarningList warnings={item.warnings || []} /></div> }
function DefinitionList({ values }: { values: Record<string, string[]> }) { return <dl className="definition-list">{Object.entries(values).map(([label, items]) => <div key={label}><dt>{label}</dt><dd>{items.length ? items.map((item) => <code key={item}>{item}</code>) : <span>None linked</span>}</dd></div>)}</dl> }
function attachmentFor(hit: RetrievalHit, suggestion: EvidenceSuggestion["suggestion"]) {
  const relationship = suggestion === "potentially_contradictory" ? "contradicts" : suggestion === "potentially_supporting" ? "supports" : "related"
  if (hit.object_type === "evidence_span") return { kind: "evidence_span", reference: hit.object_id, relationship }
  if (hit.document_id) return { kind: "document", reference: hit.document_id, relationship }
  if (hit.source_id) return { kind: "source", reference: hit.source_id, relationship }
  if (["claim", "project", "paper", "reading", "run", "experiment", "metric", "table", "figure", "agent_task"].includes(hit.object_type)) return { kind: hit.object_type, reference: hit.object_id, relationship }
  return { kind: "draft", reference: hit.relative_path, relationship }
}
function lines(value: string) { return value.split("\n").map((item) => item.trim()).filter(Boolean) }
function parseMetrics(value: string) { return Object.fromEntries(value.split(",").map((part) => part.trim()).filter(Boolean).map((part) => { const [key, raw = ""] = part.split("=", 2); const number = Number(raw); return [key.trim(), raw !== "" && !Number.isNaN(number) ? number : raw] })) }
