export type Collection<T> = { items: T[]; total: number }
export type ObjectResponse<T> = { item: T }

export type Workspace = {
  name: string
  description?: string
  schema_version: string
  package_version: string
  workspace_path: string
}

export type Project = {
  id: string
  title: string
  description?: string
  thesis?: string
  research_question?: string
  motivation?: string
  status: string
  ideas: string[]
  papers: string[]
  readings: string[]
  claims: string[]
  experiments: string[]
  artifacts: string[]
  open_questions: string[]
  decisions: string[]
  risks: string[]
  next_actions: string[]
  target_venue?: string
  owner?: string
  updated_at: string
}

export type InboxItem = {
  id: string
  title: string
  abstract?: string
  authors: string[]
  published_at?: string
  feed_id: string
  url: string
  tags: string[]
  status: string
  type: string
}

export type Source = {
  id: string
  title?: string
  abstract?: string
  authors: string[]
  target: string
  source_type: string
  tags: string[]
  local?: { path: string; filename: string; extension?: string }
}

export type DocumentRecord = {
  id: string
  source_id: string
  title?: string
  content_type: string
  extraction_status: string
  text_path: string
  chunks: Chunk[]
  warnings: string[]
}

export type Chunk = {
  id: string
  section?: string
  text: string
  start_char?: number
  end_char?: number
}

export type Evidence = {
  id: string
  source_id: string
  document_id: string
  section?: string
  chunk_id?: string
  quote: string
  start_char?: number
  end_char?: number
  note?: string
  tags: string[]
  project_ids: string[]
}

export type Claim = {
  id: string
  text: string
  status: string
  support_state: "supported" | "partial" | "missing" | "contradicted"
  evidence: Array<{
    kind: string
    ref: string
    note?: string
    relationship?: string
  }>
  warnings: string[]
  draft_occurrences: Array<{ relative_path: string; offset: number }>
  managed: boolean
}

export type ProjectDetail = {
  project: Project
  warnings: Array<{ code: string; message: string }>
  experiments: any[]
  runs: any[]
  results: { metrics: any[]; tables: any[]; figures: any[] }
  claims: Claim[]
  drafts: DraftFile[]
  agents: any[]
}

export type DraftFile = {
  id: string
  title: string
  relative_path: string
  format: string
  content_hash: string
  modified_at: string
}

export type Dashboard = {
  active_projects: Project[]
  unprocessed_inbox: InboxItem[]
  running_or_failed_runs: any[]
  claim_attention: Array<Claim & { project_id: string }>
  agent_review: any[]
  submission_blockers: any[]
  recent_changes: any[]
  warnings: any[]
}

export type GraphData = {
  nodes: Array<{
    id: string
    type: string
    label: string
    relative_path?: string
    dangling: boolean
  }>
  edges: Array<{
    id: string
    source: string
    target: string
    label: string
    relationship?: string
    dangling: boolean
  }>
}
