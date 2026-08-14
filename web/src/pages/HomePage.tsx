import { useQuery } from "@tanstack/react-query"
import {
  ArrowRight,
  Bot,
  CircleAlert,
  FileWarning,
  FlaskConical,
  Inbox,
  Link2Off,
  UploadCloud,
} from "lucide-react"
import { Link } from "react-router-dom"

import { api } from "../api"
import { EmptyState, ErrorState, LoadingState, PageHeader, Panel, StatusBadge } from "../components"
import type { Dashboard } from "../types"
import { OnboardingPanel } from "./OnboardingPanel"

export function HomePage() {
  const dashboard = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => api<Dashboard>("/dashboard"),
  })

  if (dashboard.isLoading) return <LoadingState />
  if (dashboard.error) return <ErrorState error={dashboard.error} retry={() => dashboard.refetch()} />
  const data = dashboard.data!
  const experimentAttentionCount = Object.values(data.experiment_attention || {}).reduce((total, items) => total + items.length, 0)
  const attentionCount =
    data.unprocessed_inbox.length +
    data.running_or_failed_runs.length +
    data.claim_attention.length +
    data.agent_review.length +
    data.submission_blockers.length +
    experimentAttentionCount

  return (
    <div className="page">
      <PageHeader
        eyebrow="Research state"
        title="Workbench"
        description="What needs evidence, review, or a decision now."
        actions={<StatusBadge value={attentionCount ? `${attentionCount} need attention` : "ready"} />}
      />

      <OnboardingPanel />

      {!data.active_projects.length && !data.unprocessed_inbox.length && !data.imports.recent.length && <section className="empty-workspace-hero"><div className="empty-hero-icon"><UploadCloud /></div><div><div className="eyebrow">Empty workspace</div><h2>Bring in the research you already have</h2><p>Start with a PDF, notes, a bibliography export, arXiv identifiers, DOIs, or an existing web source. You will preview everything before it changes canonical state.</p></div><Link className="button" to="/import">Open Import Hub <ArrowRight /></Link></section>}

      <div className="summary-grid">
        <SummaryCard icon={<UploadCloud />} label="Recent imports" value={data.imports.recent.length} to="/import" />
        <SummaryCard icon={<Inbox />} label="Unprocessed inbox" value={data.unprocessed_inbox.length} to="/inbox" />
        <SummaryCard icon={<FlaskConical />} label="Running or failed runs" value={data.running_or_failed_runs.length} to="/projects" />
        <SummaryCard icon={<FileWarning />} label="Experiment gaps or stale outputs" value={experimentAttentionCount} to="/projects" />
        <SummaryCard icon={<Link2Off />} label="Claims needing evidence" value={data.claim_attention.length} to="/projects" />
        <SummaryCard icon={<Bot />} label="Agent tasks for review" value={data.agent_review.length} to="/agents" />
      </div>

      <div className="home-grid">
        <Panel title="Active projects" subtitle="Current research questions and next actions">
          {data.active_projects.length ? (
            <div className="stack-list">
              {data.active_projects.map((project) => (
                <Link className="research-row" to={`/projects/${project.id}`} key={project.id}>
                  <div className="row-main">
                    <div className="row-title"><strong>{project.title}</strong><StatusBadge value={project.status} /></div>
                    <p>{project.research_question || "Research question not set."}</p>
                    <div className="inline-meta">{project.next_actions?.[0] || "No next action recorded."}</div>
                  </div>
                  <ArrowRight size={16} />
                </Link>
              ))}
            </div>
          ) : (
            <EmptyState title="No active projects" detail="Create a project from an idea, paper, reading, or a manual research question." action={<Link className="button" to="/projects">Create project</Link>} />
          )}
        </Panel>

        <Panel title="Evidence attention" subtitle="Claims are never marked supported by proximity alone">
          {data.claim_attention.length ? (
            <div className="stack-list compact">
              {data.claim_attention.slice(0, 8).map((claim) => (
                <Link className="attention-row" to={`/projects/${claim.project_id}?tab=claims&claim=${claim.id}`} key={`${claim.project_id}-${claim.id}`}>
                  <CircleAlert size={16} />
                  <div><strong>{claim.text}</strong><span>{claim.warnings?.[0] || "Evidence relationship needs review."}</span></div>
                  <StatusBadge value={claim.support_state} />
                </Link>
              ))}
            </div>
          ) : (
            <EmptyState title="No claim warnings" detail="Checked claims with missing, partial, or contradictory evidence will appear here." />
          )}
        </Panel>

        <Panel title="Experiment attention" subtitle="Coverage gaps and stale scientific outputs">
          {experimentAttentionCount ? <div className="stack-list compact">
            {Object.entries(data.experiment_attention).flatMap(([category, items]) => items.slice(0, 4).map((item, index) => <Link className="attention-row" to={`/projects/${item.project_id}?tab=experiments`} key={`${category}-${item.project_id}-${item.id || item.baseline_id || index}`}><FlaskConical size={16} /><div><strong>{category.replaceAll("_", " ")}</strong><span>{item.id || item.baseline_id || item.family || "Review experiment provenance"}</span></div><StatusBadge value={category.startsWith("stale") ? "stale" : "incomplete"} /></Link>))}
          </div> : <EmptyState title="Experiment evidence is current" detail="Missing baselines, seed gaps, and stale tables, figures, or claims will appear here." />}
        </Panel>

        <Panel title="Recent changes" subtitle="GUI and external file activity">
          <div className="timeline">
            {data.recent_changes.slice(0, 8).map((change, index) => (
              <div className="timeline-row" key={change.operation_id || `${change.relative_path}-${index}`}>
                <span className="timeline-dot" />
                <div><strong>{change.relative_path}</strong><span>{change.operation?.replaceAll("_", " ")} · {relativeTime(change.timestamp)}</span></div>
              </div>
            ))}
          </div>
        </Panel>

        <Panel title="Workspace warnings" subtitle="Validation and submission blockers">
          {[...data.warnings, ...data.submission_blockers].length ? (
            <div className="stack-list compact">
              {data.warnings.map((warning, index) => (
                <div className="attention-row" key={`${warning.code}-${index}`}><FileWarning size={16} /><div><strong>{warning.message}</strong><span>{warning.relative_path}</span></div></div>
              ))}
              {data.submission_blockers.map((blocker, index) => (
                <div className="attention-row" key={`${blocker.project_id}-${index}`}><FileWarning size={16} /><div><strong>{blocker.project_id}</strong><span>{blocker.warnings?.[0]}</span></div></div>
              ))}
            </div>
          ) : (
            <EmptyState title="No validation warnings" detail="Malformed files and submission blockers will surface here without changing them." />
          )}
        </Panel>

        <Panel title="Import state" subtitle="Durable batches and extraction attention">
          {data.imports.interrupted.length || data.imports.failed.length || data.imports.unextracted_sources.length || data.imports.duplicate_attention.length ? <div className="stack-list compact">
            {data.imports.interrupted.map((batch) => <Link className="attention-row" to="/import" key={batch.id}><CircleAlert /><div><strong>{batch.source_descriptor}</strong><span>Interrupted import can be retried safely.</span></div><StatusBadge value="interrupted" /></Link>)}
            {data.imports.failed.map((batch) => <Link className="attention-row" to="/import" key={batch.id}><FileWarning /><div><strong>{batch.source_descriptor}</strong><span>{batch.failed_count} item failed.</span></div><StatusBadge value="failed" /></Link>)}
            {data.imports.duplicate_attention.map((item) => <Link className="attention-row" to="/import" key={item.candidate_id}><Link2Off /><div><strong>{item.title || "Untitled candidate"}</strong><span>Duplicate decision needs review.</span></div></Link>)}
          </div> : <EmptyState title="Imports are settled" detail="Interrupted, failed, unextracted, or unresolved imports will appear here." action={<Link className="button secondary" to="/import">Import research</Link>} />}
        </Panel>
      </div>
    </div>
  )
}

function SummaryCard({ icon, label, value, to }: { icon: React.ReactNode; label: string; value: number; to: string }) {
  return <Link to={to} className="summary-card"><div className="summary-icon">{icon}</div><div><span>{label}</span><strong>{value}</strong></div><ArrowRight size={15} /></Link>
}

function relativeTime(value: string) {
  const seconds = Math.max(0, Math.round((Date.now() - new Date(value).getTime()) / 1000))
  if (seconds < 60) return "just now"
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`
  return `${Math.floor(seconds / 86400)}d ago`
}
