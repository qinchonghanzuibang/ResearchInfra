import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { CheckCircle2, Database, EyeOff, FileWarning, GraduationCap, RefreshCw, Shield } from "lucide-react"

import { api } from "../api"
import { ErrorState, LoadingState, PageHeader, Panel, StatusBadge, WarningList } from "../components"
import type { ObjectResponse } from "../types"

export function SettingsPage() {
  const queryClient = useQueryClient()
  const settings = useQuery({ queryKey: ["settings"], queryFn: () => api<ObjectResponse<any>>("/settings") })
  const rebuild = useMutation({ mutationFn: () => api<ObjectResponse<any>>("/index/rebuild", { method: "POST" }), onSuccess: () => queryClient.invalidateQueries({ queryKey: ["settings"] }) })
  const onboarding = useMutation({ mutationFn: () => api<ObjectResponse<any>>("/onboarding", { method: "POST", body: JSON.stringify({ completed: false }) }), onSuccess: () => queryClient.invalidateQueries({ queryKey: ["onboarding"] }) })
  if (settings.isLoading) return <LoadingState />
  if (settings.error) return <ErrorState error={settings.error} retry={() => settings.refetch()} />
  const data = settings.data!.item
  return <div className="page"><PageHeader eyebrow="Local configuration" title="Settings & diagnostics" description="Environment readiness without exposing credentials or arbitrary file access." />
    <div className="settings-grid"><Panel title="Workspace"><dl className="metadata-list"><div><dt>Name</dt><dd>{data.name}</dd></div><div><dt>Path</dt><dd>{data.workspace_path}</dd></div><div><dt>Schema</dt><dd>{data.schema_version}</dd></div><div><dt>Package</dt><dd>{data.package_version}</dd></div></dl><div className="security-note"><Shield size={16} /><span>The server binds to localhost unless remote access is explicitly allowed.</span></div></Panel>
      <Panel title="Derived index" subtitle="Disposable; canonical files remain authoritative"><div className="index-status"><Database size={22} /><div><strong>{data.diagnostics.index.document_count} indexed records</strong><span>FTS5 {data.diagnostics.index.fts_enabled ? "available" : "fallback search"} · {data.diagnostics.index.fresh ? "fresh" : "stale"}</span></div><StatusBadge value={data.diagnostics.index.state} /></div><button className="button secondary section-button" onClick={() => rebuild.mutate()} disabled={rebuild.isPending}><RefreshCw size={15} className={rebuild.isPending ? "spin" : ""} />Rebuild index</button></Panel>
      <Panel title="Model providers" subtitle="Secret values are never returned"><div className="provider-list">{data.model_providers.map((provider: any) => <div className="provider-row" key={provider.id}><div><strong>{provider.id}</strong><span>{provider.provider} · {provider.model || "model not set"}</span></div><div className="secret-state"><EyeOff size={14} />credentials hidden</div><StatusBadge value={provider.enabled ? "enabled" : "disabled"} /></div>)}</div></Panel>
      <Panel title="Agent backends"><div className="provider-list">{data.agent_backends.map((backend: any) => <div className="provider-row" key={backend.id}><div><strong>{backend.id}</strong><span>{backend.backend === "manual" ? "Manual rendering is ready" : backend.configured ? "Configured with approval" : "Placeholder—not executable"}</span></div><StatusBadge value={backend.backend === "manual" ? "ready" : backend.enabled ? "configured" : "disabled"} /></div>)}</div></Panel>
      <Panel title="Tool readiness"><div className="check-list"><div>{data.diagnostics.latex.latexmk ? <CheckCircle2 /> : <FileWarning />}<span>latexmk {data.diagnostics.latex.latexmk ? "available" : "not found"}</span></div><div>{data.diagnostics.latex.pdflatex ? <CheckCircle2 /> : <FileWarning />}<span>pdflatex {data.diagnostics.latex.pdflatex ? "available" : "not found"}</span></div><div>{data.diagnostics.watcher.running ? <CheckCircle2 /> : <FileWarning />}<span>File watcher {data.diagnostics.watcher.running ? "running" : "stopped"}</span></div></div></Panel>
      <Panel title="Malformed files" subtitle="Warnings are non-destructive"><WarningList warnings={data.diagnostics.warnings} />{!data.diagnostics.warnings.length && <div className="healthy-state"><CheckCircle2 size={18} />No malformed YAML detected.</div>}</Panel>
      <Panel title="First-run guide" subtitle="Progress is derived from real workspace state"><p>Reopen the adaptive onboarding checklist on Home. This preference stays outside scientific workspace records.</p><button className="button secondary section-button" onClick={() => onboarding.mutate()}><GraduationCap />Reopen onboarding</button></Panel>
    </div>
  </div>
}
