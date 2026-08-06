import { useMemo, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArchiveX, Check, Filter, Search } from "lucide-react"

import { api } from "../api"
import { EmptyState, ErrorState, LoadingState, PageHeader, StatusBadge } from "../components"
import type { Collection, InboxItem, ObjectResponse } from "../types"

export function InboxPage() {
  const queryClient = useQueryClient()
  const [search, setSearch] = useState("")
  const [status, setStatus] = useState("new")
  const [selected, setSelected] = useState<string[]>([])
  const inbox = useQuery({
    queryKey: ["inbox", status],
    queryFn: () => api<Collection<InboxItem>>(`/inbox${status ? `?status=${status}` : ""}`),
  })
  const action = useMutation({
    mutationFn: ({ id, verb }: { id: string; verb: "promote" | "skip" }) =>
      api<ObjectResponse<any>>(`/inbox/${id}/${verb}`, { method: "POST" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["inbox"] }),
  })

  const items = useMemo(() => {
    const needle = search.toLowerCase()
    return (inbox.data?.items ?? []).filter((item) =>
      [item.title, item.abstract, ...item.authors, ...item.tags].filter(Boolean).join(" ").toLowerCase().includes(needle),
    )
  }, [inbox.data, search])

  const runBulk = async (verb: "promote" | "skip") => {
    for (const id of selected) await action.mutateAsync({ id, verb })
    setSelected([])
  }

  return (
    <div className="page">
      <PageHeader eyebrow="Discovery queue" title="Inbox" description="Triage candidates before they become durable workspace sources." />
      <div className="toolbar">
        <label className="search-field"><Search size={15} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search titles, authors, abstracts, tags" /></label>
        <label className="select-field"><Filter size={15} /><select value={status} onChange={(event) => setStatus(event.target.value)}><option value="new">New</option><option value="saved">Promoted</option><option value="skipped">Skipped</option><option value="">All</option></select></label>
        {selected.length > 0 && <div className="bulk-actions"><span>{selected.length} selected</span><button className="button secondary" onClick={() => runBulk("skip")}><ArchiveX size={15} />Skip</button><button className="button" onClick={() => runBulk("promote")}><Check size={15} />Promote</button></div>}
      </div>

      {inbox.isLoading ? <LoadingState /> : inbox.error ? <ErrorState error={inbox.error} retry={() => inbox.refetch()} /> : items.length ? (
        <div className="inbox-table" role="table" aria-label="Research inbox">
          <div className="inbox-head" role="row"><span /><span>Candidate</span><span>Source</span><span>Status</span><span>Actions</span></div>
          {items.map((item) => (
            <article className="inbox-row" role="row" key={item.id}>
              <label className="checkbox"><input type="checkbox" checked={selected.includes(item.id)} onChange={(event) => setSelected((current) => event.target.checked ? [...current, item.id] : current.filter((id) => id !== item.id))} /><span /></label>
              <div className="inbox-paper"><div className="row-title"><strong>{item.title}</strong>{item.tags.map((tag) => <span className="tag" key={tag}>{tag}</span>)}</div><div className="paper-meta">{item.authors.join(", ") || "Unknown authors"}{item.published_at ? ` · ${new Date(item.published_at).toLocaleDateString()}` : ""}</div><p>{item.abstract || "No abstract supplied by this feed."}</p></div>
              <div className="source-cell"><strong>{item.feed_id}</strong><span>{item.type}</span></div>
              <div><StatusBadge value={item.status} /></div>
              <div className="row-actions"><button className="icon-button" title="Skip" aria-label={`Skip ${item.title}`} onClick={() => action.mutate({ id: item.id, verb: "skip" })}><ArchiveX size={16} /></button><button className="button small" onClick={() => action.mutate({ id: item.id, verb: "promote" })}><Check size={14} />Promote</button></div>
            </article>
          ))}
        </div>
      ) : <EmptyState title="Inbox is clear" detail="New candidates from configured feeds will appear here for review." />}
      {action.error && <div className="inline-error" role="alert">{action.error.message}</div>}
    </div>
  )
}
