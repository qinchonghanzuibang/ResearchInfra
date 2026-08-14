export type Collection<T> = { items: T[]; total: number }
export type ObjectResponse<T> = { item: T }
export type RetrievalMode = "keyword" | "semantic" | "hybrid"

export type Workspace = {
  name: string
  description?: string
  schema_version: string
  package_version: string
  workspace_path: string
}

export type RecentWorkspace = {
  path: string
  name: string
  last_opened_at: string
}

export type LauncherStatus = {
  launcher_enabled: boolean
  switching_enabled: boolean
  selected: { name: string; path?: string } | null
  recent: RecentWorkspace[]
}

export type OnboardingState = {
  completed: boolean
  show: boolean
  empty: boolean
  steps: Array<{ id: string; label: string; complete: boolean }>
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
  sources: string[]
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

export type AgentBackendReadiness = {
  backend: string
  available: boolean
  configured: boolean
  capabilities: string[]
  version?: string
  message: string
}

export type AgentTaskTemplate = {
  id: string
  title: string
  task_type: string
  prompt: string
  expected_outputs: string[]
  capability_requirements: string[]
}

export type AgentApproval = {
  id: string
  task_id: string
  attempt_id?: string
  kind: string
  object_id?: string
  status: string
  payload_hash: string
  policy: string
  requested_at: string
  decided_at?: string
}

export type AgentAttempt = {
  id: string
  task_id: string
  number: number
  backend: string
  backend_version?: string
  model?: string
  status: string
  context_bundle_id: string
  context_fingerprint: string
  prompt_fingerprint: string
  log_path?: string
  patch_id?: string
  verification_report_id?: string
  verification_report?: {
    id: string
    passed: boolean
    fingerprint: string
    results: Array<{
      id: string
      kind: string
      label: string
      passed: boolean
      status: string
      command: string[]
      exit_code?: number
      stdout?: string
      stderr?: string
      duration_seconds?: number
    }>
  }
  duration_seconds?: number
  token_usage?: number
  cost_usd?: number
  error?: string
  created_at: string
}

export type AgentPatch = {
  id: string
  task_id: string
  attempt_id: string
  repository: string
  task_branch: string
  base_sha: string
  resulting_sha?: string
  files: Array<{ path: string; additions: number; deletions: number }>
  additions: number
  deletions: number
  diff_hash: string
  status: string
}

export type AgentEvent = {
  id: string
  sequence: number
  task_id: string
  attempt_id?: string
  type: string
  message: string
  metadata: Record<string, unknown>
  created_at: string
}

export type AgentTask = {
  id: string
  project_id: string
  title: string
  task_type: string
  status: string
  backend: string
  model?: string
  priority: number
  owner: string
  prompt?: string
  dependency_ids: string[]
  child_task_ids: string[]
  context_files: string[]
  context_bundle?: {
    id: string
    fingerprint: string
    files: Array<{ relative_path: string; sha256: string; redacted: boolean }>
    objects: Array<{ object_id: string; object_type: string; provenance: string }>
    provenance: string[]
    redactions: string[]
  }
  expected_outputs: string[]
  constraints: string[]
  safe_commands: string[]
  verification_commands: string[]
  execution_policy?: { isolation: string; command_mode: string; require_clean_repository: boolean }
  verification_policy: Record<string, unknown>
  approval_policy: Record<string, boolean>
  budget: { max_attempts: number; timeout_seconds: number; token_budget?: number; cost_budget_usd?: number }
  outputs: Record<string, unknown>
  attempts: AgentAttempt[]
  patches: AgentPatch[]
  approvals: AgentApproval[]
  events: AgentEvent[]
  backend_readiness?: AgentBackendReadiness
  backend_ready: boolean
  current_attempt_id?: string
  blocked_reason?: string
  requires_human_approval: boolean
  created_at: string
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
  url?: { url: string; domain?: string }
  doi?: string
  arxiv_id?: string
  citation_key?: string
  venue?: string
  year?: number
  import_batch_id?: string
  file_sha256?: string
  duplicate_of?: string
  raw_metadata?: Record<string, unknown>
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
  run_groups: any[]
  analyses: any[]
  coverage: any
  stale_state: any
  experiment_capabilities: Record<string, any>
  paper_workspace: PaperWorkspace
}

export type PaperWorkspace = {
  paper: {
    id: string
    title: string
    short_title?: string
    abstract?: string
    phase: string
    anonymous: boolean
    venue_profile_id?: string
    paper_authors: Array<{ name: string; email?: string; affiliation_ids: string[] }>
    affiliations: Array<{ id: string; name: string; address?: string }>
    claims: string[]
    tables: string[]
    figures: string[]
  } | null
  sections: Array<{
    id: string
    title: string
    level: number
    relative_path: string
    start_char: number
    end_char: number
    content_hash: string
  }>
  source_files: DraftFile[]
  patches: Array<any>
  claim_links: Array<any>
  citations: Array<any>
  related_work: { cited: any[]; relevant_not_cited: any[]; candidate_notice: string }
  checks: { id: string; findings: Array<any>; source_fingerprint: string } | null
  reviews: Array<any>
  snapshots: Array<any>
  revisions: Array<any>
  stale_state: any
  capabilities: Record<string, any>
}

export type DraftFile = {
  id: string
  title: string
  relative_path: string
  format: string
  content_hash: string
  modified_at: string
}

export type RetrievalHit = {
  unit_id: string
  object_id: string
  object_type: string
  title: string
  excerpt: string
  relative_path: string
  navigation_target: string
  project_ids: string[]
  source_id?: string
  document_id?: string
  chunk_id?: string
  start_char?: number
  end_char?: number
  tags: string[]
  lexical_rank?: number
  semantic_rank?: number
  combined_rank?: number
  score: number
}

export type SearchResults = {
  query: string
  requested_mode: RetrievalMode
  effective_mode: RetrievalMode
  items: RetrievalHit[]
  total: number
  warnings: string[]
  semantic_available: boolean
}

export type AssistantCitation = {
  unit_id: string
  object_id: string
  object_type: string
  excerpt: string
  navigation_target: string
  source_id?: string
  document_id?: string
}

export type GroundedAssistantAnswer = {
  answer: string
  citations: AssistantCitation[]
  uncertainty?: string
  insufficient_evidence: boolean
  retrieval_mode: RetrievalMode
  project_id?: string
  provider?: string
}

export type EvidenceSuggestion = {
  hit: RetrievalHit
  suggestion: "potentially_supporting" | "potentially_contradictory" | "related_unclear"
  rationale: string
  model_generated: boolean
}

export type CandidateClaim = {
  id: string
  project_id: string
  source_draft: string
  start_char: number
  end_char: number
  original_text: string
  candidate_text: string
  claim_type: string
  extraction_model: string
  extracted_at: string
}

export type LiteratureComparisonCell = {
  value: string
  citations: AssistantCitation[]
  insufficient_evidence: boolean
}

export type LiteratureComparison = {
  id: string
  document_ids: string[]
  project_id?: string
  fields: string[]
  matrix: Record<string, Record<string, LiteratureComparisonCell>>
  created_at: string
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
  imports: {
    interrupted: ImportBatch[]
    failed: ImportBatch[]
    recent: ImportBatch[]
    unextracted_sources: Source[]
    duplicate_attention: Array<{ batch_id: string; candidate_id: string; title?: string }>
  }
  experiment_attention: Record<string, any[]>
}

export type RemoteProfile = {
  id: string
  name: string
  host: string
  username?: string
  port?: number
  scheduler: "ssh" | "slurm"
  remote_repository_root: string
  remote_working_directory_template?: string
  conda_environment?: string
  setup_command: string[]
  default_partition?: string
  default_account?: string
  default_qos?: string
  default_resources: Record<string, string>
}

export type DuplicateMatch = {
  source_id: string
  confidence: "high" | "possible"
  reasons: string[]
  compared_identifiers: Record<string, string>
}

export type ImportCandidate = {
  id: string
  selected: boolean
  title?: string
  authors: string[]
  year?: number
  venue?: string
  source_type: string
  doi?: string
  arxiv_id?: string
  url?: string
  abstract?: string
  keywords: string[]
  tags: string[]
  citation_key?: string
  attachment_available: boolean
  upload_name?: string
  size_bytes?: number
  file_sha256?: string
  warnings: string[]
  duplicate?: DuplicateMatch
  duplicate_action: "skip" | "merge" | "distinct"
  project_id?: string
}

export type ImportBatchItem = {
  candidate: ImportCandidate
  status: string
  operation?: string
  source_id?: string
  document_id?: string
  warnings: string[]
  error?: string
  retry_count: number
  retryable: boolean
}

export type ImportBatch = {
  id: string
  created_at: string
  updated_at: string
  input_type: string
  status: string
  source_descriptor: string
  items: ImportBatchItem[]
  warnings: string[]
  error?: string
  candidate_count: number
  imported_count: number
  skipped_count: number
  duplicate_count: number
  failed_count: number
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
