import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  Archive,
  CheckCircle2,
  Clipboard,
  Database,
  EyeOff,
  FileWarning,
  GraduationCap,
  PackageCheck,
  Plus,
  RefreshCw,
  Server,
  Shield,
  Stethoscope,
  Trash2,
} from "lucide-react"

import { api } from "../api"
import { ErrorState, LoadingState, PageHeader, Panel, StatusBadge, WarningList } from "../components"
import type { Collection, ObjectResponse, RemoteProfile } from "../types"

const emptyProfile = {
  id: "", name: "", host: "", username: "", port: "", scheduler: "ssh",
  remote_repository_root: "", remote_working_directory_template: "", conda_environment: "",
  default_partition: "", default_account: "", default_qos: "", gpu: "",
}

type PluginDraft = { workspace: string, user: string, secret_environment: string }

function parseObject(value: string, label: string) {
  const parsed = JSON.parse(value || "{}")
  if (!parsed || Array.isArray(parsed) || typeof parsed !== "object") throw new Error(`${label} must be a JSON object.`)
  return parsed
}

export function SettingsPage() {
  const queryClient = useQueryClient()
  const settings = useQuery({ queryKey: ["settings"], queryFn: () => api<ObjectResponse<any>>("/settings") })
  const plugins = useQuery({ queryKey: ["plugins"], queryFn: () => api<Collection<any>>("/plugins") })
  const doctor = useQuery({ queryKey: ["doctor"], queryFn: () => api<ObjectResponse<any>>("/doctor") })
  const migration = useQuery({ queryKey: ["migration-preview"], queryFn: () => api<ObjectResponse<any>>("/migrations/preview") })
  const profiles = useQuery({ queryKey: ["remote-profiles"], queryFn: () => api<Collection<RemoteProfile>>("/remote-profiles") })

  const invalidatePlatform = () => {
    queryClient.invalidateQueries({ queryKey: ["settings"] })
    queryClient.invalidateQueries({ queryKey: ["plugins"] })
    queryClient.invalidateQueries({ queryKey: ["doctor"] })
    queryClient.invalidateQueries({ queryKey: ["migration-preview"] })
  }
  const rebuild = useMutation({ mutationFn: () => api<ObjectResponse<any>>("/index/rebuild", { method: "POST" }), onSuccess: invalidatePlatform })
  const rebuildSemantic = useMutation({ mutationFn: () => api<ObjectResponse<any>>("/semantic/rebuild", { method: "POST" }), onSuccess: invalidatePlatform })
  const rebuildLexical = useMutation({ mutationFn: () => api<ObjectResponse<any>>("/semantic/rebuild/lexical", { method: "POST" }), onSuccess: invalidatePlatform })
  const togglePlugin = useMutation({ mutationFn: ({ id, enabled }: { id: string, enabled: boolean }) => api(`/plugins/${id}/${enabled ? "disable" : "enable"}`, { method: "POST" }), onSuccess: invalidatePlatform })
  const testPlugin = useMutation({ mutationFn: (id: string) => api<ObjectResponse<any>>(`/plugins/${id}/test`, { method: "POST" }), onSuccess: invalidatePlatform })
  const [pluginDrafts, setPluginDrafts] = useState<Record<string, PluginDraft>>({})
  const configurePlugin = useMutation({
    mutationFn: ({ id, draft }: { id: string, draft: PluginDraft }) => api<ObjectResponse<any>>(`/plugins/${id}/config`, {
      method: "PUT",
      body: JSON.stringify({
        workspace: parseObject(draft.workspace, "Workspace configuration"),
        user: parseObject(draft.user, "User configuration"),
        secret_environment: parseObject(draft.secret_environment, "Secret environment mapping"),
      }),
    }),
    onSuccess: invalidatePlatform,
  })
  const applyMigration = useMutation({ mutationFn: () => api<ObjectResponse<any>>("/migrations", { method: "POST", body: JSON.stringify({ confirmed: true }) }), onSuccess: invalidatePlatform })
  const onboarding = useMutation({ mutationFn: () => api<ObjectResponse<any>>("/onboarding", { method: "POST", body: JSON.stringify({ completed: false }) }), onSuccess: () => queryClient.invalidateQueries({ queryKey: ["onboarding"] }) })

  const [backupPath, setBackupPath] = useState("")
  const [restore, setRestore] = useState({ archive: "", destination: "" })
  const backup = useMutation({ mutationFn: () => api<ObjectResponse<any>>("/backups", { method: "POST", body: JSON.stringify({ output: backupPath, confirmed: true }) }) })
  const previewRestore = useMutation({ mutationFn: () => api<ObjectResponse<any>>("/restore/preview", { method: "POST", body: JSON.stringify(restore) }) })
  const applyRestore = useMutation({ mutationFn: () => api<ObjectResponse<any>>("/restore", { method: "POST", body: JSON.stringify({ ...restore, confirmed: true, overwrite: false, migrate: true }) }) })

  const [profile, setProfile] = useState(emptyProfile)
  const saveProfile = useMutation({
    mutationFn: () => api("/remote-profiles", { method: "POST", body: JSON.stringify({ ...profile, port: profile.port ? Number(profile.port) : null, default_resources: profile.gpu ? { gres: profile.gpu } : {}, setup_command: [] }) }),
    onSuccess: () => { setProfile(emptyProfile); queryClient.invalidateQueries({ queryKey: ["remote-profiles"] }) },
  })
  const deleteProfile = useMutation({ mutationFn: (id: string) => api(`/remote-profiles/${id}`, { method: "DELETE" }), onSuccess: () => queryClient.invalidateQueries({ queryKey: ["remote-profiles"] }) })
  const testProfile = useMutation({ mutationFn: (id: string) => api<ObjectResponse<any>>(`/remote-profiles/${id}/test`, { method: "POST" }) })

  if (settings.isLoading) return <LoadingState />
  if (settings.error) return <ErrorState error={settings.error} retry={() => settings.refetch()} />
  const data = settings.data!.item
  const doctorData = doctor.data?.item
  const migrationData = migration.data?.item
  const lifecycleError = backup.error || previewRestore.error || applyRestore.error || applyMigration.error

  return <div className="page">
    <PageHeader eyebrow="Local configuration" title="Settings & diagnostics" description="Installed extensions, environment readiness, and explicit workspace lifecycle controls without exposing credentials." />
    <div className="settings-grid">
      <Panel title="Workspace">
        <dl className="metadata-list">
          <div><dt>Name</dt><dd>{data.name}</dd></div><div><dt>Path</dt><dd>{data.workspace_path}</dd></div>
          <div><dt>Schema</dt><dd>{data.schema_version}</dd></div><div><dt>Package</dt><dd>{data.package_version}</dd></div>
        </dl>
        <div className="security-note"><Shield size={16} /><span>The server binds to localhost unless remote access is explicitly allowed.</span></div>
      </Panel>

      <Panel title="Workspace doctor" subtitle="Read-only checks with explicit severity">
        {doctorData ? <><div className="index-status"><Stethoscope size={22} /><div><strong>{doctorData.counts.error} errors · {doctorData.counts.warning} warnings</strong><span>{doctorData.counts.healthy} healthy · {doctorData.counts.unavailable} unavailable</span></div><StatusBadge value={doctorData.status} /></div><div className="doctor-findings" data-testid="doctor-findings" tabIndex={0} aria-label="Workspace doctor findings">{doctorData.findings.filter((item: any) => item.severity !== "healthy").slice(0, 8).map((item: any) => <div className="provider-row" key={`${item.code}-${item.message}`}><div><strong>{item.code}</strong><span>{item.message}</span></div><StatusBadge value={item.severity} /></div>)}</div></> : <LoadingState />}
        <button className="button secondary section-button" onClick={() => doctor.refetch()}><RefreshCw size={15} />Run doctor</button>
      </Panel>

      <Panel title="Installed plugins" subtitle="Installed entry points are trusted code; workspace-local Python stays disabled" className="span-2">
        <div className="plugin-toolbar"><button className="button secondary small" onClick={() => navigator.clipboard?.writeText('conda run -n researchinfra python -m pip install PACKAGE')}><Clipboard size={14} />Copy Conda installation guidance</button><span>No browser-based package installation.</span></div>
        <div className="provider-list plugin-list" data-testid="plugin-list">
          {plugins.data?.items.map((item: any) => {
            const draft = pluginDrafts[item.id] || {
              workspace: JSON.stringify(item.configuration?.workspace || {}, null, 2),
              user: JSON.stringify(item.configuration?.user || {}, null, 2),
              secret_environment: JSON.stringify(item.configuration?.secret_environment || {}, null, 2),
            }
            const updateDraft = (changes: Partial<PluginDraft>) => setPluginDrafts((current) => ({ ...current, [item.id]: { ...draft, ...changes } }))
            return <div className="provider-row plugin-row" key={item.id}>
            <PackageCheck size={18} /><div><strong>{item.name}</strong><span><code>{item.id}</code> · v{item.version} · API {item.api_version}</span><small>{item.extension_types.join(", ")} · {item.capabilities.join(", ") || "no declared capabilities"}</small><small>{item.compatibility}</small></div>
            <StatusBadge value={item.state} />
            <button className="button small secondary" disabled={item.state === "failed" || item.state === "incompatible" || togglePlugin.isPending} onClick={() => togglePlugin.mutate({ id: item.id, enabled: item.enabled })}>{item.enabled ? "Disable" : "Enable"}</button>
            <button className="button small" disabled={!item.enabled || testPlugin.isPending} onClick={() => testPlugin.mutate(item.id)}>Test</button>
            <details className="plugin-config"><summary>Configuration & diagnostics</summary><div className="plugin-config-grid"><label>Workspace settings (JSON)<textarea aria-label={`${item.name} workspace configuration`} rows={4} value={draft.workspace} onChange={(event) => updateDraft({ workspace: event.target.value })} /></label><label>User settings (JSON)<textarea aria-label={`${item.name} user configuration`} rows={4} value={draft.user} onChange={(event) => updateDraft({ user: event.target.value })} /></label><label>Secret field → environment variable (JSON)<textarea aria-label={`${item.name} secret environment mapping`} rows={4} value={draft.secret_environment} onChange={(event) => updateDraft({ secret_environment: event.target.value })} /></label><div><span className="pane-label">Declared schema</span><pre tabIndex={0} aria-label={`${item.name} declared configuration schema`}>{JSON.stringify(item.config_schema || {}, null, 2)}</pre><button className="button small" disabled={configurePlugin.isPending} onClick={() => configurePlugin.mutate({ id: item.id, draft })}>Save configuration</button></div></div></details>
          </div>})}
          {!plugins.isLoading && !plugins.data?.items.length && <p className="muted">No installed ResearchInfra plugin entry points were discovered.</p>}
        </div>
        {testPlugin.data && <div className="healthy-state"><CheckCircle2 size={16} />{Array.isArray(testPlugin.data.item.readiness) ? testPlugin.data.item.readiness.map((item: any) => item.message).join(" · ") : String(testPlugin.data.item.readiness)}</div>}
        {configurePlugin.data && <div className="healthy-state"><CheckCircle2 size={16} />Plugin configuration saved without credential values.</div>}
        {(plugins.error || togglePlugin.error || testPlugin.error || configurePlugin.error) && <div className="inline-error">{(plugins.error || togglePlugin.error || testPlugin.error || configurePlugin.error)?.message}</div>}
      </Panel>

      <Panel title="Schema migration" subtitle="Preview, backup, ordered mutation, and recovery">
        {migrationData && <div className="index-status"><Database size={22} /><div><strong>{migrationData.current_schema} → {migrationData.target_schema}</strong><span>{migrationData.steps.length ? `${migrationData.steps.length} ordered step` : "Workspace schema is current"}</span></div><StatusBadge value={migrationData.status} /></div>}
        <button className="button section-button" disabled={!migrationData?.steps.length || applyMigration.isPending} onClick={() => applyMigration.mutate()}>{applyMigration.isPending ? "Migrating…" : "Back up and migrate"}</button>
        {applyMigration.data && <div className="healthy-state"><CheckCircle2 size={16} />Migration report saved and hashes verified.</div>}
      </Panel>

      <Panel title="Portable backup & restore" subtitle="Caches and secrets are excluded by default">
        <div className="lifecycle-form"><label>Backup archive path<input aria-label="Backup archive path" value={backupPath} onChange={(event) => setBackupPath(event.target.value)} placeholder="/path/workspace.rinfra.zip" /></label><button className="button secondary" disabled={!backupPath || backup.isPending} onClick={() => backup.mutate()}><Archive size={15} />Create verified backup</button><label>Restore archive<input aria-label="Restore archive" value={restore.archive} onChange={(event) => setRestore({ ...restore, archive: event.target.value })} /></label><label>New destination<input aria-label="Restore destination" value={restore.destination} onChange={(event) => setRestore({ ...restore, destination: event.target.value })} /></label><div className="row-actions"><button className="button secondary small" disabled={!restore.archive || !restore.destination} onClick={() => previewRestore.mutate()}>Preview conflicts</button><button className="button small" disabled={!previewRestore.data || Boolean(previewRestore.data.item.conflict_count)} onClick={() => applyRestore.mutate()}>Restore verified backup</button></div></div>
        {previewRestore.data && <div className={previewRestore.data.item.conflict_count ? "callout" : "healthy-state"}>{previewRestore.data.item.conflict_count ? <FileWarning size={16} /> : <CheckCircle2 size={16} />}{previewRestore.data.item.conflict_count} conflicts · {previewRestore.data.item.file_count} archive members</div>}
        {backup.data && <div className="healthy-state"><CheckCircle2 size={16} />{backup.data.item.files.length} files archived and hashed.</div>}
        {applyRestore.data && <div className="healthy-state"><CheckCircle2 size={16} />Restore complete and manifest verified.</div>}
        {lifecycleError && <div className="inline-error">{lifecycleError.message}</div>}
      </Panel>

      <Panel title="Derived index" subtitle="Disposable; canonical files remain authoritative"><div className="index-status"><Database size={22} /><div><strong>{data.diagnostics.index.document_count} indexed records</strong><span>FTS5 {data.diagnostics.index.fts_enabled ? "available" : "fallback search"} · {data.diagnostics.index.fresh ? "fresh" : "stale"}</span></div><StatusBadge value={data.diagnostics.index.state} /></div><button className="button secondary section-button" onClick={() => rebuild.mutate()} disabled={rebuild.isPending}><RefreshCw size={15} className={rebuild.isPending ? "spin" : ""} />Rebuild index</button></Panel>
      <Panel title="Semantic evidence index" subtitle="Embeddings are disposable cache state"><div className="index-status"><Database size={22} /><div><strong>{data.diagnostics.semantic_index.embedded_units} of {data.diagnostics.semantic_index.unit_count} units embedded</strong><span>{data.diagnostics.semantic_index.provider || "No embedding provider"} · {data.diagnostics.semantic_index.model || "keyword fallback available"}</span></div><StatusBadge value={data.diagnostics.semantic_index.semantic_state} /></div><WarningList warnings={data.diagnostics.semantic_index.warnings || []} /><div className="row-actions semantic-index-actions"><button className="button secondary" onClick={() => rebuildLexical.mutate()} disabled={rebuildLexical.isPending}><RefreshCw size={15} />Rebuild retrieval units</button><button className="button" onClick={() => rebuildSemantic.mutate()} disabled={rebuildSemantic.isPending || data.diagnostics.semantic_index.semantic_state === "unavailable"}><RefreshCw size={15} />Rebuild embeddings</button></div></Panel>

      <Panel title="Model providers" subtitle="Capability claims are adapter-backed; secret values are never returned"><div className="provider-list">{data.model_providers.map((provider: any) => <div className="provider-row" key={provider.id}><div><strong>{provider.id}</strong><span>{provider.provider} · {provider.model || "model not set"}</span><small>{provider.capabilities?.join(", ")}</small></div><div className="secret-state"><EyeOff size={14} />credentials hidden</div><StatusBadge value={provider.enabled ? "enabled" : "disabled"} /></div>)}</div></Panel>
      <Panel title="Agent backends"><div className="provider-list">{data.agent_backends.map((backend: any) => <div className="provider-row" key={backend.id}><div><strong>{backend.id}</strong><span>{backend.backend === "manual" ? "Manual rendering is ready" : backend.configured ? "Configured with approval" : "Unavailable until configured"}</span></div><StatusBadge value={backend.backend === "manual" ? "ready" : backend.available && backend.configured ? "configured" : "disabled"} /></div>)}</div></Panel>

      <Panel title="Remote experiment profiles" subtitle="Secret-free OS user preferences; authentication stays in OpenSSH" className="span-2"><div className="remote-settings-grid"><div className="provider-list">{profiles.data?.items.map((item) => <div className="provider-row remote-provider-row" key={item.id}><Server size={18} /><div><strong>{item.name}</strong><span>{item.username ? `${item.username}@` : ""}{item.host}{item.port ? `:${item.port}` : ""} · {item.scheduler}</span><code>{item.remote_repository_root} · Conda {item.conda_environment || "remote default"}</code></div><button className="button small secondary" onClick={() => testProfile.mutate(item.id)}>Test connection</button><button className="icon-button danger" aria-label={`Delete ${item.name}`} onClick={() => deleteProfile.mutate(item.id)}><Trash2 size={15} /></button></div>)}{!profiles.data?.items.length && <p className="muted">No remote execution profiles configured.</p>}{testProfile.data && <div className="healthy-state"><CheckCircle2 size={16} />Connected to {testProfile.data.item.host}</div>}</div><form className="project-form" onSubmit={(event) => { event.preventDefault(); saveProfile.mutate() }}><label>Profile ID<input required value={profile.id} onChange={(event) => setProfile({ ...profile, id: event.target.value })} placeholder="lab-a100" /></label><label>Display name<input required value={profile.name} onChange={(event) => setProfile({ ...profile, name: event.target.value })} placeholder="Lab A100 cluster" /></label><label>SSH host / alias<input required value={profile.host} onChange={(event) => setProfile({ ...profile, host: event.target.value })} placeholder="gpu-cluster" /></label><label>Username<input value={profile.username} onChange={(event) => setProfile({ ...profile, username: event.target.value })} /></label><label>Port<input value={profile.port} onChange={(event) => setProfile({ ...profile, port: event.target.value })} /></label><label>Scheduler<select value={profile.scheduler} onChange={(event) => setProfile({ ...profile, scheduler: event.target.value })}><option value="ssh">Direct SSH</option><option value="slurm">Remote Slurm</option></select></label><label className="span-2">Remote repository root<input required value={profile.remote_repository_root} onChange={(event) => setProfile({ ...profile, remote_repository_root: event.target.value })} placeholder="/home/researcher/projects/paper" /></label><label className="span-2">Remote working directory<input value={profile.remote_working_directory_template} onChange={(event) => setProfile({ ...profile, remote_working_directory_template: event.target.value })} /></label><label>Remote Conda environment<input value={profile.conda_environment} onChange={(event) => setProfile({ ...profile, conda_environment: event.target.value })} placeholder="project-exp" /></label><label>Default partition<input value={profile.default_partition} onChange={(event) => setProfile({ ...profile, default_partition: event.target.value })} /></label><label>Default account<input value={profile.default_account} onChange={(event) => setProfile({ ...profile, default_account: event.target.value })} /></label><label>Default QoS<input value={profile.default_qos} onChange={(event) => setProfile({ ...profile, default_qos: event.target.value })} /></label><label className="span-2">GPU resource<input value={profile.gpu} onChange={(event) => setProfile({ ...profile, gpu: event.target.value })} placeholder="gpu:a100:1" /></label><div className="form-footer span-2"><button className="button" disabled={saveProfile.isPending}><Plus size={15} />Save remote profile</button></div></form></div><div className="security-note"><Shield size={16} /><span>Private keys, passwords, tokens, and cloud credentials are rejected and never stored here.</span></div></Panel>

      <Panel title="Tool readiness"><div className="check-list"><div>{data.diagnostics.latex.latexmk ? <CheckCircle2 /> : <FileWarning />}<span>latexmk {data.diagnostics.latex.latexmk ? "available" : "not found"}</span></div><div>{data.diagnostics.latex.pdflatex ? <CheckCircle2 /> : <FileWarning />}<span>pdflatex {data.diagnostics.latex.pdflatex ? "available" : "not found"}</span></div><div>{data.diagnostics.watcher.running ? <CheckCircle2 /> : <FileWarning />}<span>File watcher {data.diagnostics.watcher.running ? "running" : "stopped"}</span></div></div></Panel>
      <Panel title="Malformed files" subtitle="Warnings are non-destructive"><WarningList warnings={data.diagnostics.warnings} />{!data.diagnostics.warnings.length && <div className="healthy-state"><CheckCircle2 size={18} />No malformed YAML detected.</div>}</Panel>
      <Panel title="First-run guide" subtitle="Progress is derived from real workspace state"><p>Reopen the adaptive onboarding checklist on Home. This preference stays outside scientific workspace records.</p><button className="button secondary section-button" onClick={() => onboarding.mutate()}><GraduationCap />Reopen onboarding</button></Panel>
    </div>
  </div>
}
