import type { ReactElement } from "react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { vi } from "vitest"

export function renderWithApp(element: ReactElement, initialPath = "/") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialPath]}>{element}</MemoryRouter>
    </QueryClientProvider>,
  )
}

export function jsonResponse(value: unknown, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: async () => value,
  } as Response)
}

export function mockApi(
  handler: (path: string, init?: RequestInit) => Promise<Response>,
) {
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
    handler(String(input), init),
  )
  vi.stubGlobal("fetch", fetchMock)
  return fetchMock
}

export const project = {
  id: "project-demo",
  title: "Inspectable Research",
  description: "A local project",
  thesis: "Evidence should remain inspectable.",
  research_question: "How does provenance survive editing?",
  motivation: "Reliable research state",
  status: "active",
  ideas: [], papers: [], sources: ["src-demo"], readings: [], claims: [], experiments: [], artifacts: [],
  open_questions: [], decisions: [], risks: [], next_actions: ["Review evidence"],
  target_venue: "arxiv",
  owner: "Researcher",
  updated_at: "2026-08-06T00:00:00Z",
}

export const dashboard = {
  active_projects: [project],
  unprocessed_inbox: [],
  running_or_failed_runs: [],
  claim_attention: [],
  agent_review: [],
  submission_blockers: [],
  recent_changes: [],
  warnings: [],
  imports: { interrupted: [], failed: [], recent: [], unextracted_sources: [], duplicate_attention: [] },
  experiment_attention: { missing_baselines: [], incomplete_seed_groups: [], stale_tables: [], stale_figures: [], stale_claims: [] },
}

export const projectDetail = {
  project,
  warnings: [],
  experiments: [],
  runs: [],
  results: { metrics: [], tables: [], figures: [] },
  claims: [],
  drafts: [],
  agents: [],
  run_groups: [],
  analyses: [],
  coverage: { planned_baselines: [], completed_baselines: [], missing_baselines: [], planned_ablations: [], completed_ablations: [], missing_ablations: [], seed_coverage: {}, failed_runs: [], interrupted_runs: [] },
  stale_state: { analyses: [], tables: [], figures: [], affected_claims: [], affected_drafts: [], warning: null },
  experiment_capabilities: {},
  paper_workspace: {
    paper: { id: "paper-demo", title: "Inspectable Research", phase: "drafting", anonymous: true, venue_profile_id: "arxiv", paper_authors: [], affiliations: [], claims: [], tables: [], figures: [] },
    sections: [], source_files: [], patches: [], claim_links: [], citations: [],
    related_work: { cited: [], relevant_not_cited: [], candidate_notice: "Workspace sources only." },
    checks: null, reviews: [], snapshots: [], revisions: [], stale_state: {},
    capabilities: { assisted_drafting: false, latexmk: false, pdflatex: false },
  },
}
