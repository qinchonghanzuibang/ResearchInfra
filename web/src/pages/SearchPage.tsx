import { useQuery } from "@tanstack/react-query"
import { ArrowRight, FileSearch, Search, SlidersHorizontal } from "lucide-react"
import { Link, useSearchParams } from "react-router-dom"

import { api } from "../api"
import {
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  StatusBadge,
  WarningList,
} from "../components"
import type { RetrievalHit, RetrievalMode, SearchResults } from "../types"

const modes: RetrievalMode[] = ["keyword", "semantic", "hybrid"]

export function SearchPage() {
  const [params, setParams] = useSearchParams()
  const query = params.get("q") ?? ""
  const mode = (params.get("mode") as RetrievalMode | null) ?? "hybrid"
  const request = params.toString()
  const results = useQuery({
    queryKey: ["search", request],
    queryFn: () => api<SearchResults>(`/search?${request}`),
    enabled: Boolean(query),
  })

  const submit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const next = new URLSearchParams()
    for (const key of ["q", "mode", "object_type", "project_id", "author", "year", "tag"]) {
      const value = String(form.get(key) ?? "").trim()
      if (value) next.set(key, value)
    }
    setParams(next)
  }

  return (
    <div className="page search-page">
      <PageHeader
        eyebrow="Semantic evidence engine"
        title="Search"
        description="Rank canonical workspace evidence with inspectable keyword, semantic, or hybrid retrieval."
      />
      <form className="search-page-form semantic-search-form" onSubmit={submit}>
        <div className="semantic-query-row">
          <Search size={18} />
          <input
            name="q"
            defaultValue={query}
            placeholder="Search papers, claims, drafts, metrics, and exact evidence…"
            autoFocus
          />
          <button className="button">Search</button>
        </div>
        <div className="retrieval-controls">
          <div className="segmented" aria-label="Retrieval mode">
            {modes.map((value) => (
              <label className={mode === value ? "active" : ""} key={value}>
                <input type="radio" name="mode" value={value} defaultChecked={mode === value} />
                {value}
              </label>
            ))}
          </div>
          <SlidersHorizontal size={15} />
          <select name="object_type" defaultValue={params.get("object_type") ?? ""} aria-label="Object type">
            <option value="">All object types</option>
            <option value="source">Sources</option>
            <option value="document_chunk">Document chunks</option>
            <option value="evidence_span">Evidence spans</option>
            <option value="claim">Claims</option>
            <option value="draft">Drafts</option>
            <option value="run">Runs</option>
          </select>
          <input name="project_id" defaultValue={params.get("project_id") ?? ""} placeholder="Project ID" />
          <input name="author" defaultValue={params.get("author") ?? ""} placeholder="Author" />
          <input name="year" type="number" defaultValue={params.get("year") ?? ""} placeholder="Year" />
          <input name="tag" defaultValue={params.get("tag") ?? ""} placeholder="Tag" />
        </div>
      </form>

      {!query ? (
        <EmptyState
          title="Search the workspace"
          detail="Every result retains its source object, canonical path, retrieval ranks, and navigation target."
        />
      ) : results.isLoading ? (
        <LoadingState />
      ) : results.error ? (
        <ErrorState error={results.error} retry={() => results.refetch()} />
      ) : (
        <SearchResultList results={results.data!} />
      )}
    </div>
  )
}

function SearchResultList({ results }: { results: SearchResults }) {
  return (
    <div className="search-results">
      <WarningList warnings={results.warnings} />
      <div className="result-count">
        {results.total} results · requested {results.requested_mode} · effective {results.effective_mode}
      </div>
      {results.items.length ? (
        results.items.map((item) => <SearchResult item={item} key={item.unit_id} />)
      ) : (
        <EmptyState
          title="No matching research evidence"
          detail="Try keyword mode, broaden the filters, or rebuild the semantic index in Settings."
        />
      )}
    </div>
  )
}

function SearchResult({ item }: { item: RetrievalHit }) {
  return (
    <Link className="search-result" to={item.navigation_target}>
      <div className="object-icon"><FileSearch size={16} /></div>
      <div>
        <div className="row-title">
          <strong>{item.title}</strong>
          <StatusBadge value={item.object_type} />
        </div>
        <HighlightedSnippet value={item.excerpt} />
        <span>
          {item.relative_path}
          {item.project_ids.length ? ` · ${item.project_ids.join(", ")}` : ""}
          {item.source_id ? ` · source ${item.source_id}` : ""}
          {item.document_id ? ` · document ${item.document_id}` : ""}
        </span>
        {item.tags.length > 0 && <div className="result-tags">{item.tags.map((tag) => <span className="tag" key={tag}>{tag}</span>)}</div>}
        <div className="retrieval-ranks">
          <code>combined {item.combined_rank ?? "–"}</code>
          <code>keyword {item.lexical_rank ?? "–"}</code>
          <code>semantic {item.semantic_rank ?? "–"}</code>
        </div>
      </div>
      <ArrowRight size={15} />
    </Link>
  )
}

function HighlightedSnippet({ value }: { value: string }) {
  const parts = String(value).split(/(<mark>.*?<\/mark>)/gi)
  return (
    <p>
      {parts.map((part, index) =>
        part.toLowerCase().startsWith("<mark>") ? (
          <mark key={index}>{part.slice(6, -7)}</mark>
        ) : (
          <span key={index}>{part}</span>
        ),
      )}
    </p>
  )
}
