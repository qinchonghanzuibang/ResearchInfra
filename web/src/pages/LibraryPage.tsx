import { useMemo, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  BookmarkPlus,
  ChevronLeft,
  ChevronRight,
  FileText,
  Filter,
  Highlighter,
  Search,
} from "lucide-react"
import { Document as PdfDocument, Page, pdfjs } from "react-pdf"

import { api } from "../api"
import { EmptyState, ErrorState, LoadingState, PageHeader, StatusBadge, WarningList } from "../components"
import type { Collection, DocumentRecord, Evidence, ObjectResponse, Project } from "../types"

pdfjs.GlobalWorkerOptions.workerSrc = new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url).toString()

const objectTypes = [
  ["sources", "Sources"],
  ["documents", "Documents"],
  ["readings", "Readings"],
  ["papers", "Paper Cards"],
  ["ideas", "Idea Cards"],
  ["evidence", "Evidence"],
] as const

export function LibraryPage() {
  const [type, setType] = useState<(typeof objectTypes)[number][0]>("documents")
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [search, setSearch] = useState("")
  const data = useQuery({
    queryKey: ["library", type],
    queryFn: () => api<Collection<any>>(endpointFor(type)),
  })
  const items = useMemo(() => (data.data?.items ?? []).filter((item) => JSON.stringify(item).toLowerCase().includes(search.toLowerCase())), [data.data, search])
  const selected = items.find((item) => identifier(item) === selectedId) ?? items[0]

  return <div className="page library-page">
    <PageHeader eyebrow="Durable evidence" title="Library" description="Inspect sources, extracted text, research memory, and saved spans." />
    <div className="library-layout">
      <aside className="library-filters">
        <div className="pane-label"><Filter size={14} />Object types</div>
        {objectTypes.map(([value, label]) => <button className={`filter-button ${type === value ? "active" : ""}`} key={value} onClick={() => { setType(value); setSelectedId(null) }}><span>{label}</span><span>{type === value ? data.data?.total ?? "–" : ""}</span></button>)}
        <div className="filter-rule" />
        <div className="pane-label">Research filters</div>
        <label className="check-filter"><input type="checkbox" disabled />Linked to project</label>
        <label className="check-filter"><input type="checkbox" disabled />Has warnings</label>
        <p className="filter-note">Filters activate when matching metadata is present.</p>
      </aside>

      <section className="library-center">
        <label className="pane-search"><Search size={15} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder={`Search ${type.replaceAll("_", " ")}`} /></label>
        {data.isLoading ? <LoadingState /> : data.error ? <ErrorState error={data.error} retry={() => data.refetch()} /> : items.length ? <div className="object-list">{items.map((item) => <button key={identifier(item)} className={`object-row ${identifier(selected) === identifier(item) ? "selected" : ""}`} onClick={() => setSelectedId(identifier(item))}><div className="object-icon"><FileText size={16} /></div><div><strong>{labelFor(item)}</strong><span>{subtitleFor(item)}</span></div>{item.status && <StatusBadge value={item.status} />}{item.extraction_status && <StatusBadge value={item.extraction_status} />}</button>)}</div> : <EmptyState title={`No ${type}`} detail="Canonical workspace records will appear here as they are created." />}
      </section>

      <section className="library-inspector">
        {selected ? <LibraryInspector type={type} item={selected} /> : <EmptyState title="Select an object" detail="Metadata, evidence links, and safe actions appear in this inspector." />}
      </section>
    </div>
  </div>
}

function LibraryInspector({ type, item }: { type: string; item: any }) {
  if (type === "documents") return <DocumentInspector document={item as DocumentRecord} />
  return <div className="inspector-content"><div className="eyebrow">{type.replaceAll("_", " ")}</div><h2>{labelFor(item)}</h2>{item.status && <StatusBadge value={item.status} />}<Metadata data={item} />{item.quote && <blockquote className="evidence-quote">{item.quote}</blockquote>}{item.abstract && <div className="prose-block"><h3>Abstract</h3><p>{item.abstract}</p></div>}{item.warning && <WarningList warnings={[item.warning]} />}</div>
}

function DocumentInspector({ document }: { document: DocumentRecord }) {
  const queryClient = useQueryClient()
  const [view, setView] = useState<"text" | "pdf">("text")
  const [selection, setSelection] = useState<{ quote: string; start: number; end: number } | null>(null)
  const [projectIds, setProjectIds] = useState<string[]>([])
  const text = useQuery({ queryKey: ["document-text", document.id], queryFn: () => api<ObjectResponse<{ text: string }>>(`/documents/${document.id}/text`) })
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => api<Collection<Project>>("/projects") })
  const save = useMutation({
    mutationFn: () => {
      const chunk = document.chunks.find((item) => selection && item.start_char !== undefined && item.end_char !== undefined && selection.start >= item.start_char && selection.end <= item.end_char)
      return api<ObjectResponse<Evidence>>("/evidence", { method: "POST", body: JSON.stringify({ source_id: document.source_id, document_id: document.id, quote: selection?.quote, start_char: selection?.start, end_char: selection?.end, chunk_id: chunk?.id, section: chunk?.section, project_ids: projectIds }) })
    },
    onSuccess: () => { setSelection(null); queryClient.invalidateQueries({ queryKey: ["library", "evidence"] }) },
  })
  const captureSelection = () => {
    const quote = window.getSelection()?.toString() ?? ""
    const sourceText = text.data?.item.text ?? ""
    if (!quote.trim()) return
    const start = sourceText.indexOf(quote)
    if (start >= 0) setSelection({ quote, start, end: start + quote.length })
  }

  return <div className="document-inspector">
    <div className="inspector-sticky"><div><div className="eyebrow">Extracted document</div><h2>{document.title || document.id}</h2></div><div className="segmented"><button className={view === "text" ? "active" : ""} onClick={() => setView("text")}>Text</button>{document.content_type === "pdf" && <button className={view === "pdf" ? "active" : ""} onClick={() => setView("pdf")}>PDF</button>}</div></div>
    <div className="document-meta"><StatusBadge value={document.extraction_status} /><span>{document.chunks.length} chunks</span><span>{document.content_type}</span></div>
    <WarningList warnings={document.warnings} />
    {view === "pdf" ? <div className="pdf-evidence-split"><PdfViewer url={`/api/v1/documents/${document.id}/file`} />{text.isLoading ? <LoadingState /> : text.error ? <ErrorState error={text.error} /> : <div className="text-selection-area"><div className="selection-hint"><Highlighter size={14} />Select exact extracted text; PDF coordinates are not treated as text offsets.</div><pre onMouseUp={captureSelection}>{text.data?.item.text}</pre></div>}</div> : text.isLoading ? <LoadingState /> : text.error ? <ErrorState error={text.error} /> : <div className="text-selection-area"><div className="selection-hint"><Highlighter size={14} />Select exact extracted text to save a durable evidence span.</div><pre onMouseUp={captureSelection}>{text.data?.item.text}</pre></div>}
    {selection && <div className="save-evidence-card"><div className="row-title"><strong>Save selected evidence</strong><BookmarkPlus size={16} /></div><blockquote>{selection.quote}</blockquote><div className="offsets">Characters {selection.start}–{selection.end}</div><label>Link to projects<select multiple value={projectIds} onChange={(event) => setProjectIds(Array.from(event.target.selectedOptions, (option) => option.value))}>{projects.data?.items.map((project) => <option value={project.id} key={project.id}>{project.title}</option>)}</select></label><div className="row-actions"><button className="button ghost" onClick={() => setSelection(null)}>Cancel</button><button className="button" onClick={() => save.mutate()} disabled={save.isPending}>Save evidence</button></div>{save.error && <div className="inline-error">{save.error.message}</div>}</div>}
  </div>
}

function PdfViewer({ url }: { url: string }) {
  const [pages, setPages] = useState(0)
  const [page, setPage] = useState(1)
  return <div className="pdf-viewer"><div className="pdf-controls"><button className="icon-button" disabled={page <= 1} onClick={() => setPage((value) => value - 1)}><ChevronLeft size={16} /></button><span>Page {page}{pages ? ` of ${pages}` : ""}</span><button className="icon-button" disabled={page >= pages} onClick={() => setPage((value) => value + 1)}><ChevronRight size={16} /></button></div><PdfDocument file={url} onLoadSuccess={({ numPages }) => setPages(numPages)} loading={<LoadingState label="Loading PDF" />} error={<EmptyState title="PDF unavailable" detail="The source file could not be rendered. Extracted text remains available." />}><Page pageNumber={page} width={640} /></PdfDocument></div>
}

function Metadata({ data }: { data: Record<string, any> }) {
  const hidden = new Set(["abstract", "quote", "raw_metadata", "warning", "chunks", "sections"])
  return <dl className="metadata-list">{Object.entries(data).filter(([key, value]) => !hidden.has(key) && value !== null && value !== "" && (!Array.isArray(value) || value.length)).slice(0, 16).map(([key, value]) => <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{Array.isArray(value) ? value.join(", ") : typeof value === "object" ? JSON.stringify(value) : String(value)}</dd></div>)}</dl>
}

function endpointFor(type: string) {
  return { sources: "/sources", documents: "/documents", readings: "/readings", papers: "/cards/papers", ideas: "/cards/ideas", evidence: "/evidence" }[type]!
}

function identifier(item: any) { return String(item?.id ?? item?.source_id ?? item?.relative_path ?? "") }
function labelFor(item: any) { return String(item?.title ?? item?.name ?? item?.id ?? item?.quote?.slice(0, 80) ?? "Untitled") }
function subtitleFor(item: any) { return String(item?.source_type ?? item?.content_type ?? item?.mode ?? item?.source_id ?? item?.relative_path ?? "Workspace record") }
