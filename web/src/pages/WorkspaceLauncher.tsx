import { useState } from "react"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Boxes, Clock3, FolderOpen, Plus, ShieldCheck, Trash2 } from "lucide-react"

import { api } from "../api"
import type { LauncherStatus, ObjectResponse } from "../types"

export function WorkspaceLauncher({ status }: { status: LauncherStatus }) {
  const queryClient = useQueryClient()
  const [mode, setMode] = useState<"open" | "create">("open")
  const [path, setPath] = useState("")
  const [name, setName] = useState("")
  const open = useMutation({
    mutationFn: (workspacePath: string) =>
      api<ObjectResponse<unknown>>("/launcher/open", {
        method: "POST",
        body: JSON.stringify({ path: workspacePath }),
      }),
    onSuccess: () => queryClient.invalidateQueries(),
  })
  const create = useMutation({
    mutationFn: () =>
      api<ObjectResponse<unknown>>("/launcher/workspaces", {
        method: "POST",
        body: JSON.stringify({ path, name: name.trim() || undefined }),
      }),
    onSuccess: () => queryClient.invalidateQueries(),
  })
  const remove = useMutation({
    mutationFn: (workspacePath: string) =>
      api<ObjectResponse<LauncherStatus>>(`/launcher/recent?path=${encodeURIComponent(workspacePath)}`, {
        method: "DELETE",
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["launcher"] }),
  })
  const pending = open.isPending || create.isPending
  const error = open.error || create.error

  return (
    <main className="launcher-page">
      <section className="launcher-card" aria-labelledby="launcher-title">
        <div className="launcher-brand">
          <span className="launcher-mark" aria-hidden="true"><Boxes /></span>
          <div><strong>ResearchInfra</strong><span>Local research workbench</span></div>
        </div>
        <div className="launcher-intro">
          <div className="eyebrow">Workspace launcher</div>
          <h1 id="launcher-title">Open your research workspace</h1>
          <p>Scientific records stay as inspectable files. The SQLite search index can always be rebuilt.</p>
        </div>

        <div className="launcher-tabs" role="tablist" aria-label="Workspace action">
          <button role="tab" aria-selected={mode === "open"} className={mode === "open" ? "active" : ""} onClick={() => setMode("open")}><FolderOpen />Open existing</button>
          <button role="tab" aria-selected={mode === "create"} className={mode === "create" ? "active" : ""} onClick={() => setMode("create")}><Plus />Create new</button>
        </div>
        <form className="launcher-form" onSubmit={(event) => { event.preventDefault(); if (mode === "create") create.mutate(); else open.mutate(path) }}>
          <label>Workspace path<input autoFocus value={path} onChange={(event) => setPath(event.target.value)} placeholder="/Users/you/Research/my-workspace" required /></label>
          {mode === "create" && <label>Display name <span className="optional">optional</span><input value={name} onChange={(event) => setName(event.target.value)} placeholder="My Research Workspace" /></label>}
          {error && <div className="launcher-error" role="alert">{error.message}</div>}
          <button className="button launcher-submit" disabled={pending || !path.trim()}>{pending ? "Validating…" : mode === "create" ? "Create workspace" : "Open workspace"}</button>
        </form>

        <div className="recent-section">
          <div className="recent-heading"><div><Clock3 /><strong>Recent workspaces</strong></div><span>{status.recent.length}</span></div>
          {status.recent.length ? <div className="recent-list">{status.recent.map((workspace) => <div className="recent-workspace" key={workspace.path}>
            <button className="recent-open" onClick={() => open.mutate(workspace.path)}><span className="recent-icon"><FolderOpen /></span><span><strong>{workspace.name}</strong><small>{workspace.path}</small></span></button>
            <button className="icon-button" aria-label={`Remove ${workspace.name} from recent workspaces`} onClick={() => remove.mutate(workspace.path)}><Trash2 /></button>
          </div>)}</div> : <div className="recent-empty">Your recently opened workspaces will appear here.</div>}
        </div>
        <div className="launcher-security"><ShieldCheck /><span>Paths are accepted only by this loopback-only launcher and are never exposed by ordinary workspace APIs.</span></div>
      </section>
    </main>
  )
}
