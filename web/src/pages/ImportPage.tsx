import { useCallback, useRef, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { AlertTriangle, ArrowLeft, ArrowRight, CheckCircle2, FileArchive, FileText, FolderOpen, Link2, LoaderCircle, RefreshCw, RotateCcw, UploadCloud, XCircle } from "lucide-react"
import { Link } from "react-router-dom"

import { api } from "../api"
import { EmptyState, PageHeader, StatusBadge, WarningList } from "../components"
import type { Collection, ImportBatch, ImportBatchItem, ObjectResponse, Project } from "../types"

type Method = "files" | "bibliography" | "arxiv" | "doi" | "url"
const methods: Array<{ id: Method; label: string; detail: string; icon: typeof UploadCloud }> = [
  { id: "files", label: "Files & folders", detail: "PDF, Markdown, text, HTML, BibTeX, RIS or JSON", icon: UploadCloud },
  { id: "bibliography", label: "Bibliography", detail: "Paste BibTeX or RIS, or upload an export", icon: FileArchive },
  { id: "arxiv", label: "arXiv", detail: "One identifier or URL per line", icon: FileText },
  { id: "doi", label: "DOI", detail: "Crossref metadata, with optional open PDF", icon: Link2 },
  { id: "url", label: "Existing URL", detail: "Bounded HTTP or HTTPS import", icon: Link2 },
]

export function ImportPage() {
  const queryClient = useQueryClient()
  const [method, setMethod] = useState<Method>("files")
  const [batch, setBatch] = useState<ImportBatch | null>(null)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const [remoteValues, setRemoteValues] = useState("")
  const [bibliography, setBibliography] = useState("")
  const [bibliographyFormat, setBibliographyFormat] = useState("bibliography.bib")
  const [download, setDownload] = useState(true)
  const fileRef = useRef<HTMLInputElement>(null)
  const folderRef = useRef<HTMLInputElement>(null)
  const recent = useQuery({ queryKey: ["imports"], queryFn: () => api<Collection<ImportBatch>>("/imports/batches") })
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => api<Collection<Project>>("/projects") })
  const analyze = useMutation({
    mutationFn: async (files?: File[]) => {
      if (method === "files") {
        const form = new FormData()
        for (const file of files ?? []) {
          form.append("files", file)
          form.append("relative_paths", (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name)
        }
        return api<ObjectResponse<ImportBatch>>("/imports/upload", { method: "POST", body: form })
      }
      if (method === "bibliography") return api<ObjectResponse<ImportBatch>>("/imports/bibliography", { method: "POST", body: JSON.stringify({ content: bibliography, filename: bibliographyFormat }) })
      if (method === "url") return api<ObjectResponse<ImportBatch>>("/imports/url", { method: "POST", body: JSON.stringify({ url: remoteValues.trim(), download }) })
      return api<ObjectResponse<ImportBatch>>(`/imports/${method}`, { method: "POST", body: JSON.stringify({ values: remoteValues.split(/\n+/).map((value) => value.trim()).filter(Boolean), download_pdf: download }) })
    },
    onSuccess: ({ item }) => { setBatch(item); setSelectedId(item.items[0]?.candidate.id ?? null); queryClient.invalidateQueries({ queryKey: ["imports"] }) },
  })
  const update = useMutation({
    mutationFn: ({ candidateId, values }: { candidateId: string; values: Record<string, unknown> }) => api<ObjectResponse<ImportBatch>>(`/imports/batches/${batch?.id}/candidates/${candidateId}`, { method: "PATCH", body: JSON.stringify(values) }),
    onSuccess: ({ item }) => setBatch(item),
  })
  const commit = useMutation({
    mutationFn: () => api<ObjectResponse<ImportBatch>>(`/imports/batches/${batch?.id}/commit`, { method: "POST" }),
    onSuccess: ({ item }) => { setBatch(item); queryClient.invalidateQueries({ queryKey: ["imports"] }) },
  })
  const retry = useMutation({
    mutationFn: (candidateId?: string) => api<ObjectResponse<ImportBatch>>(`/imports/batches/${batch?.id}/retry${candidateId ? `?candidate_id=${candidateId}` : ""}`, { method: "POST" }),
    onSuccess: ({ item }) => setBatch(item),
  })
  const cancel = useMutation({
    mutationFn: () => api<ObjectResponse<ImportBatch>>(`/imports/batches/${batch?.id}/cancel`, { method: "POST" }),
    onSuccess: ({ item }) => setBatch(item),
  })
  const polling = useQuery({
    queryKey: ["import-batch", batch?.id],
    queryFn: () => api<ObjectResponse<ImportBatch>>(`/imports/batches/${batch?.id}`),
    enabled: Boolean(batch && ["queued", "processing"].includes(batch.status)),
    refetchInterval: (query) => ["queued", "processing"].includes(query.state.data?.item.status ?? batch?.status ?? "") ? 400 : false,
  })
  const processFiles = useCallback((files: FileList | File[]) => { const list = Array.from(files); if (list.length) analyze.mutate(list) }, [analyze])
  const currentBatch = polling.data?.item ?? batch
  const selected = currentBatch?.items.find((item) => item.candidate.id === selectedId) ?? currentBatch?.items[0]
  const phase = !currentBatch ? "Select" : currentBatch.status === "preview" ? (currentBatch.duplicate_count ? "Resolve" : "Preview") : ["queued", "processing"].includes(currentBatch.status) ? "Import" : "Results"

  return <div className="page import-page">
    <PageHeader eyebrow="Canonical intake" title="Import Hub" description="Analyze first, resolve metadata and duplicates, then commit managed files to the workspace." actions={currentBatch && <button className="button secondary" onClick={() => { setBatch(null); setSelectedId(null); analyze.reset() }}><RotateCcw />New import</button>} />
    <ImportSteps current={phase} />
    {!currentBatch ? <section className="import-select-layout">
      <div>
        <div className="method-grid">{methods.map(({ id, label, detail, icon: Icon }) => <button key={id} className={`method-card ${method === id ? "active" : ""}`} onClick={() => { setMethod(id); analyze.reset() }}><Icon /><span><strong>{label}</strong><small>{detail}</small></span></button>)}</div>
        <div className="import-source-panel">
          {method === "files" ? <>
            <div className={`drop-zone ${dragging ? "dragging" : ""}`} onDragEnter={(event) => { event.preventDefault(); setDragging(true) }} onDragOver={(event) => event.preventDefault()} onDragLeave={() => setDragging(false)} onDrop={(event) => { event.preventDefault(); setDragging(false); processFiles(event.dataTransfer.files) }}>
              <UploadCloud /><h2>Drop research files here</h2><p>Files are streamed into temporary staging and do not become canonical until you approve the preview.</p><div className="drop-actions"><button className="button" onClick={() => fileRef.current?.click()}>Choose files</button><button className="button secondary" onClick={() => folderRef.current?.click()}><FolderOpen />Choose folder</button></div>
              <input ref={fileRef} className="sr-only" aria-label="Choose import files" type="file" multiple accept=".pdf,.md,.markdown,.txt,.text,.html,.htm,.bib,.ris,.json" onChange={(event) => event.target.files && processFiles(event.target.files)} />
              <input ref={folderRef} className="sr-only" aria-label="Choose import folder" type="file" multiple {...({ webkitdirectory: "" } as React.InputHTMLAttributes<HTMLInputElement>)} onChange={(event) => event.target.files && processFiles(event.target.files)} />
            </div>
            <div className="format-strip"><span>PDF</span><span>Markdown</span><span>Text</span><span>HTML</span><span>BibTeX</span><span>RIS</span><span>CSL / Zotero JSON</span></div>
          </> : method === "bibliography" ? <form className="import-text-form" onSubmit={(event) => { event.preventDefault(); analyze.mutate(undefined) }}><label>Export format<select value={bibliographyFormat} onChange={(event) => setBibliographyFormat(event.target.value)}><option value="bibliography.bib">BibTeX (.bib)</option><option value="bibliography.ris">RIS (.ris)</option><option value="bibliography.json">CSL or Zotero JSON</option></select></label><label>Bibliography content<textarea rows={12} value={bibliography} onChange={(event) => setBibliography(event.target.value)} placeholder="Paste exported bibliography records…" required /></label><button className="button" disabled={analyze.isPending || !bibliography.trim()}>Analyze bibliography <ArrowRight /></button></form>
          : <form className="import-text-form" onSubmit={(event) => { event.preventDefault(); analyze.mutate(undefined) }}><label>{method === "url" ? "HTTP or HTTPS URL" : `${method === "doi" ? "DOI" : "arXiv identifier or URL"} — one per line`}<textarea rows={method === "url" ? 3 : 8} value={remoteValues} onChange={(event) => setRemoteValues(event.target.value)} placeholder={method === "doi" ? "10.1000/example\nhttps://doi.org/10.1000/another" : method === "arxiv" ? "2401.01234\nhttps://arxiv.org/abs/2301.00001" : "https://example.org/research-paper"} required /></label><label className="inline-check"><input type="checkbox" checked={download} onChange={(event) => setDownload(event.target.checked)} />{method === "doi" ? "Download an explicitly advertised open PDF when available" : method === "arxiv" ? "Download the official PDF" : "Store a managed copy of this resource"}</label><button className="button" disabled={analyze.isPending || !remoteValues.trim()}>{analyze.isPending ? <LoaderCircle className="spin" /> : null}Analyze {method} <ArrowRight /></button></form>}
          {analyze.error && <div className="import-error" role="alert"><XCircle /> <div><strong>Could not analyze this import</strong><span>{analyze.error.message}</span></div></div>}
        </div>
      </div>
      <RecentImports batches={recent.data?.items ?? []} openBatch={(value) => { setBatch(value); setSelectedId(value.items[0]?.candidate.id ?? null) }} />
    </section> : currentBatch.status === "preview" ? <PreviewWorkspace batch={currentBatch} selected={selected} projects={projects.data?.items ?? []} update={(candidateId, values) => update.mutate({ candidateId, values })} updating={update.isPending} select={setSelectedId} commit={() => commit.mutate()} committing={commit.isPending} /> : ["queued", "processing"].includes(currentBatch.status) ? <ImportProgress batch={currentBatch} cancel={() => cancel.mutate()} /> : <ImportResults batch={currentBatch} retry={(candidateId) => retry.mutate(candidateId)} />}
  </div>
}

function ImportSteps({ current }: { current: string }) {
  const steps = ["Select", "Preview", "Resolve", "Import", "Results"]
  const currentIndex = steps.indexOf(current)
  return <ol className="import-steps" aria-label="Import progress">{steps.map((step, index) => <li key={step} className={index < currentIndex ? "done" : index === currentIndex ? "active" : ""}><span>{index < currentIndex ? <CheckCircle2 /> : index + 1}</span><strong>{step}</strong></li>)}</ol>
}

function PreviewWorkspace({ batch, selected, projects, update, updating, select, commit, committing }: { batch: ImportBatch; selected?: ImportBatchItem; projects: Project[]; update: (id: string, values: Record<string, unknown>) => void; updating: boolean; select: (id: string) => void; commit: () => void; committing: boolean }) {
  const selectedCount = batch.items.filter((item) => item.candidate.selected).length
  return <section className="preview-workspace">
    <div className="preview-toolbar"><div><strong>{batch.candidate_count} candidates</strong><span>{batch.duplicate_count} possible duplicates · {selectedCount} selected</span></div><div><StatusBadge value={batch.status} /><button className="button" disabled={!selectedCount || committing || updating} onClick={commit}>Import {selectedCount} selected <ArrowRight /></button></div></div>
    <div className="preview-grid">
      <div className="preview-table-wrap"><table className="preview-table"><thead><tr><th><span className="sr-only">Selected</span></th><th>Title / authors</th><th>Year</th><th>Type</th><th>Identifier</th><th>Attachment</th><th>Duplicate</th><th>Warnings</th></tr></thead><tbody>{batch.items.map((item) => { const candidate = item.candidate; return <tr key={candidate.id} className={selected?.candidate.id === candidate.id ? "selected" : ""} onClick={() => select(candidate.id)}><td><input aria-label={`Select ${candidate.title || "untitled candidate"}`} type="checkbox" checked={candidate.selected} onClick={(event) => event.stopPropagation()} onChange={(event) => update(candidate.id, { selected: event.target.checked })} /></td><td><strong>{candidate.title || "Untitled candidate"}</strong><span>{candidate.authors.join(", ") || "Authors not provided"}</span></td><td>{candidate.year || "—"}</td><td><StatusBadge value={candidate.source_type} /></td><td><code>{candidate.doi || candidate.arxiv_id || candidate.citation_key || "—"}</code></td><td>{candidate.attachment_available ? "Managed file" : "Metadata only"}</td><td>{candidate.duplicate ? <span className="duplicate-label"><AlertTriangle />{candidate.duplicate.confidence}</span> : "New"}</td><td>{candidate.warnings.length ? `${candidate.warnings.length} warning` : "Ready"}</td></tr> })}</tbody></table></div>
      <aside className="candidate-inspector" aria-label="Candidate metadata inspector">{selected ? <CandidateEditor item={selected} projects={projects} update={(values) => update(selected.candidate.id, values)} /> : <EmptyState title="Select a candidate" detail="Inspect and correct parsed metadata before import." />}</aside>
    </div>
  </section>
}

function CandidateEditor({ item, projects, update }: { item: ImportBatchItem; projects: Project[]; update: (values: Record<string, unknown>) => void }) {
  const candidate = item.candidate
  const [title, setTitle] = useState(candidate.title ?? "")
  const [authors, setAuthors] = useState(candidate.authors.join("; "))
  const [year, setYear] = useState(candidate.year?.toString() ?? "")
  const [tags, setTags] = useState(candidate.tags.join(", "))
  return <div className="candidate-editor"><div className="inspector-heading"><div className="eyebrow">Candidate metadata</div><h2>{candidate.title || "Untitled candidate"}</h2><span>{candidate.upload_name || candidate.doi || candidate.arxiv_id || "Remote bibliographic record"}</span></div>
    {candidate.duplicate && <div className="duplicate-card"><AlertTriangle /><div><strong>{candidate.duplicate.confidence === "high" ? "Duplicate detected" : "Possible duplicate"}</strong><span>{candidate.duplicate.reasons.join(" · ")}</span><code>{candidate.duplicate.source_id}</code></div></div>}
    <div className="candidate-fields"><label>Title<input value={title} onChange={(event) => setTitle(event.target.value)} onBlur={() => title !== candidate.title && update({ title })} /></label><label>Authors <span className="optional">separate with semicolons</span><textarea rows={3} value={authors} onChange={(event) => setAuthors(event.target.value)} onBlur={() => update({ authors: authors.split(";").map((value) => value.trim()).filter(Boolean) })} /></label><div className="field-pair"><label>Year<input type="number" value={year} onChange={(event) => setYear(event.target.value)} onBlur={() => update({ year: year ? Number(year) : null })} /></label><label>Venue<input defaultValue={candidate.venue ?? ""} onBlur={(event) => update({ venue: event.target.value })} /></label></div><label>Tags<input value={tags} onChange={(event) => setTags(event.target.value)} onBlur={() => update({ tags: tags.split(",").map((value) => value.trim()).filter(Boolean) })} /></label><label>Link to project<select value={candidate.project_id ?? ""} onChange={(event) => update({ project_id: event.target.value || null })}><option value="">No project link</option>{projects.map((project) => <option value={project.id} key={project.id}>{project.title}</option>)}</select></label>{candidate.duplicate && <label>Duplicate decision<select value={candidate.duplicate_action} onChange={(event) => update({ duplicate_action: event.target.value })}><option value="skip">Skip duplicate</option><option value="merge">Merge missing metadata</option><option value="distinct">Import as distinct source</option></select></label>}</div>
    <WarningList warnings={candidate.warnings} />
    <dl className="candidate-facts"><div><dt>DOI</dt><dd>{candidate.doi || "Not provided"}</dd></div><div><dt>arXiv</dt><dd>{candidate.arxiv_id || "Not provided"}</dd></div><div><dt>Attachment</dt><dd>{candidate.attachment_available ? candidate.upload_name || "Available" : "Metadata only"}</dd></div>{candidate.file_sha256 && <div><dt>SHA-256</dt><dd><code>{candidate.file_sha256}</code></dd></div>}</dl>
  </div>
}

function ImportProgress({ batch, cancel }: { batch: ImportBatch; cancel: () => void }) {
  const finished = batch.items.filter((item) => ["completed", "completed_with_warnings", "failed", "cancelled", "skipped"].includes(item.status)).length
  return <section className="progress-panel"><div className="progress-summary"><LoaderCircle className="spin" /><div><div className="eyebrow">Importing managed research</div><h2>{finished} of {batch.items.length} candidates resolved</h2><p>State is persisted after each operation. Closing the server will mark unfinished items as interrupted and retryable.</p></div><button className="button secondary" onClick={cancel}>Cancel pending</button></div><div className="measured-progress" aria-label={`${finished} of ${batch.items.length} complete`}><span style={{ width: `${batch.items.length ? finished / batch.items.length * 100 : 0}%` }} /></div><div className="progress-items">{batch.items.map((item) => <div className="progress-row" key={item.candidate.id}>{stateIcon(item.status)}<div><strong>{item.candidate.title || "Untitled candidate"}</strong><span>{item.operation || item.status}</span></div><StatusBadge value={item.status} /></div>)}</div></section>
}

function ImportResults({ batch, retry }: { batch: ImportBatch; retry: (candidateId?: string) => void }) {
  return <section className="results-panel"><div className="results-hero">{batch.failed_count ? <AlertTriangle /> : <CheckCircle2 />}<div><div className="eyebrow">Import results</div><h2>{batch.imported_count} source{batch.imported_count === 1 ? "" : "s"} imported</h2><p>{batch.skipped_count} skipped · {batch.failed_count} failed · {batch.duplicate_count} duplicate decision{batch.duplicate_count === 1 ? "" : "s"}</p></div>{batch.failed_count > 0 && <button className="button secondary" onClick={() => retry()}><RefreshCw />Retry failures</button>}</div><div className="result-list">{batch.items.map((item) => <div className="result-row" key={item.candidate.id}>{stateIcon(item.status)}<div><strong>{item.candidate.title || "Untitled candidate"}</strong><span>{item.error || item.operation || item.status}</span><div className="result-links">{item.source_id && <Link to={`/library?type=sources&id=${item.source_id}`}>Open source</Link>}{item.document_id && <Link to={`/library?type=documents&id=${item.document_id}`}>Inspect extracted text</Link>}</div></div><StatusBadge value={item.status} />{item.retryable && <button className="button small secondary" onClick={() => retry(item.candidate.id)}>Retry</button>}</div>)}</div><div className="result-actions"><Link className="button secondary" to="/library">Go to Library</Link><Link className="button secondary" to="/projects">Open Projects</Link></div></section>
}

function RecentImports({ batches, openBatch }: { batches: ImportBatch[]; openBatch: (batch: ImportBatch) => void }) {
  return <aside className="recent-imports"><div className="eyebrow">Durable batches</div><h2>Recent imports</h2><p>Preview, completed, failed and interrupted work can be reopened.</p>{batches.length ? <div>{batches.slice(0, 8).map((batch) => <button key={batch.id} onClick={() => openBatch(batch)}><span><strong>{batch.source_descriptor}</strong><small>{new Date(batch.created_at).toLocaleString()}</small></span><StatusBadge value={batch.status} /></button>)}</div> : <EmptyState title="No import batches" detail="Analyzed imports will be persisted here." />}</aside>
}

function stateIcon(status: string) {
  if (["completed", "completed_with_warnings"].includes(status)) return <CheckCircle2 className="state-success" />
  if (["failed", "interrupted"].includes(status)) return <XCircle className="state-danger" />
  if (["cancelled", "skipped"].includes(status)) return <ArrowLeft className="state-muted" />
  return <LoaderCircle className="spin state-working" />
}
