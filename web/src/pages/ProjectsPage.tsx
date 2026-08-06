import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import * as Dialog from "@radix-ui/react-dialog"
import { ArrowRight, FolderPlus, Plus, X } from "lucide-react"
import { Link } from "react-router-dom"

import { api } from "../api"
import { EmptyState, ErrorState, LoadingState, PageHeader, StatusBadge } from "../components"
import type { Collection, ObjectResponse, Project } from "../types"

export function ProjectsPage() {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [name, setName] = useState("")
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => api<Collection<Project>>("/projects") })
  const create = useMutation({
    mutationFn: () => api<ObjectResponse<Project>>("/projects", { method: "POST", body: JSON.stringify({ name }) }),
    onSuccess: () => { setOpen(false); setName(""); queryClient.invalidateQueries({ queryKey: ["projects"] }) },
  })

  return <div className="page">
    <PageHeader eyebrow="Research programs" title="Projects" description="Ideas become scoped, evidence-gated research work here." actions={<button className="button" onClick={() => setOpen(true)}><Plus size={15} />New project</button>} />
    {projects.isLoading ? <LoadingState /> : projects.error ? <ErrorState error={projects.error} retry={() => projects.refetch()} /> : projects.data?.items.length ? (
      <div className="project-grid">
        {projects.data.items.map((project) => <Link className="project-card" to={`/projects/${project.id}`} key={project.id}>
          <div className="project-card-top"><div className="project-icon"><FolderPlus size={18} /></div><StatusBadge value={project.status} /></div>
          <h2>{project.title}</h2><p>{project.research_question || project.description || "Research question not set."}</p>
          <dl className="project-stats"><div><dt>Papers</dt><dd>{project.papers.length}</dd></div><div><dt>Experiments</dt><dd>{project.experiments.length}</dd></div><div><dt>Claims</dt><dd>{project.claims.length}</dd></div></dl>
          <div className="project-next"><span>{project.next_actions?.[0] || "Define the next action"}</span><ArrowRight size={15} /></div>
        </Link>)}
      </div>
    ) : <EmptyState title="No projects yet" detail="Start manually or promote an existing idea, Paper Card, or reading." action={<button className="button" onClick={() => setOpen(true)}>Create project</button>} />}

    <Dialog.Root open={open} onOpenChange={setOpen}><Dialog.Portal><Dialog.Overlay className="dialog-overlay" /><Dialog.Content className="form-dialog"><div className="dialog-title-row"><div><Dialog.Title>Create project</Dialog.Title><Dialog.Description>Start a file-backed project with editable research state.</Dialog.Description></div><Dialog.Close className="icon-button"><X size={17} /></Dialog.Close></div><form onSubmit={(event) => { event.preventDefault(); create.mutate() }}><label>Project title<input autoFocus value={name} onChange={(event) => setName(event.target.value)} placeholder="Grounded evaluation study" required /></label>{create.error && <div className="inline-error">{create.error.message}</div>}<div className="dialog-actions"><Dialog.Close className="button ghost" type="button">Cancel</Dialog.Close><button className="button" disabled={create.isPending}>Create project</button></div></form></Dialog.Content></Dialog.Portal></Dialog.Root>
  </div>
}
