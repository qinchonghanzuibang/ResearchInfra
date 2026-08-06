import { useQuery } from "@tanstack/react-query"
import { ArrowRight, FileSearch, Search } from "lucide-react"
import { Link, useSearchParams } from "react-router-dom"

import { api } from "../api"
import { EmptyState, ErrorState, LoadingState, PageHeader, StatusBadge } from "../components"

export function SearchPage() {
  const [params, setParams] = useSearchParams()
  const query = params.get("q") ?? ""
  const results = useQuery({ queryKey: ["search", query], queryFn: () => api<any>(`/search?q=${encodeURIComponent(query)}`), enabled: Boolean(query) })
  return <div className="page"><PageHeader eyebrow="Workspace index" title="Search" description="Find objects and text while preserving their canonical relative paths." /><form className="search-page-form" onSubmit={(event) => { event.preventDefault(); const value = new FormData(event.currentTarget).get("q"); setParams({ q: String(value || "") }) }}><Search size={18} /><input name="q" defaultValue={query} placeholder="Search papers, claims, drafts, metrics, agent tasks…" autoFocus /><button className="button">Search</button></form>
    {!query ? <EmptyState title="Search the workspace" detail="Results include object type, highlighted context, project context, and navigation target." /> : results.isLoading ? <LoadingState /> : results.error ? <ErrorState error={results.error} retry={() => results.refetch()} /> : results.data.items.length ? <div className="search-results"><div className="result-count">{results.data.total} results for “{query}”</div>{results.data.items.map((item: any, index: number) => <Link className="search-result" to={item.navigation_target} key={`${item.object_type}-${item.object_id}-${index}`}><div className="object-icon"><FileSearch size={16} /></div><div><div className="row-title"><strong>{item.title}</strong><StatusBadge value={item.object_type} /></div><HighlightedSnippet value={item.snippet} /><span>{item.relative_path}{item.project_id ? ` · ${item.project_id}` : ""}</span></div><ArrowRight size={15} /></Link>)}</div> : <EmptyState title="No matching research objects" detail="Try an object ID, author, claim phrase, metric name, or draft text." />}
  </div>
}

function HighlightedSnippet({ value }: { value: string }) {
  const parts = String(value).split(/(<mark>.*?<\/mark>)/gi)
  return <p>{parts.map((part, index) => part.toLowerCase().startsWith("<mark>")
    ? <mark key={index}>{part.slice(6, -7)}</mark>
    : <span key={index}>{part}</span>)}</p>
}
