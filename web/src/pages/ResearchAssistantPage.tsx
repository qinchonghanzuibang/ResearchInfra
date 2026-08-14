import { useState } from "react"
import { useMutation, useQuery } from "@tanstack/react-query"
import { Bot, ExternalLink, Send, ShieldCheck } from "lucide-react"
import { Link } from "react-router-dom"

import { api } from "../api"
import { EmptyState, ErrorState, PageHeader, Panel, StatusBadge } from "../components"
import type {
  AssistantCitation,
  Claim,
  Collection,
  GroundedAssistantAnswer,
  ObjectResponse,
  Project,
  RetrievalMode,
} from "../types"

export function ResearchAssistantPage() {
  const [question, setQuestion] = useState("")
  const [projectId, setProjectId] = useState("")
  const [mode, setMode] = useState<RetrievalMode>("hybrid")
  const [claimId, setClaimId] = useState("")
  const [history, setHistory] = useState<string[]>([])
  const projects = useQuery({
    queryKey: ["projects"],
    queryFn: () => api<Collection<Project>>("/projects"),
  })
  const ask = useMutation({
    mutationFn: (submittedQuestion: string) =>
      api<ObjectResponse<GroundedAssistantAnswer>>("/assistant/ask", {
        method: "POST",
        body: JSON.stringify({
          question: submittedQuestion,
          project_id: projectId || null,
          mode,
          context_questions: history.slice(-3),
        }),
      }),
    onSuccess: (_response, submittedQuestion) =>
      setHistory((items) => [...items, submittedQuestion]),
  })
  const claims = useQuery({
    queryKey: ["claims", projectId],
    queryFn: () => api<Collection<Claim>>(`/projects/${projectId}/claims`),
    enabled: Boolean(projectId),
  })
  const attach = useMutation({
    mutationFn: (citation: AssistantCitation) =>
      api(`/projects/${projectId}/claims/${claimId}/evidence`, {
        method: "POST",
        body: JSON.stringify({
          ...citationAttachment(citation),
          relationship: "related",
        }),
      }),
  })

  return (
    <div className="page assistant-page">
      <PageHeader
        eyebrow="Grounded workspace synthesis"
        title="Research Assistant"
        description="Ask questions over imported workspace evidence. Answers cite only retrieved local objects and expose uncertainty."
        actions={<StatusBadge value="workspace only" />}
      />
      <div className="assistant-layout">
        <Panel title="Ask ResearchInfra" subtitle="No outside knowledge is silently mixed into the answer">
          <form
            className="assistant-form"
            onSubmit={(event) => {
              event.preventDefault()
              if (question.trim()) ask.mutate(question.trim())
            }}
          >
            <label>
              Project scope
              <select value={projectId} onChange={(event) => setProjectId(event.target.value)}>
                <option value="">Entire workspace</option>
                {projects.data?.items.map((project) => (
                  <option value={project.id} key={project.id}>{project.title}</option>
                ))}
              </select>
            </label>
            <label>
              Retrieval mode
              <select value={mode} onChange={(event) => setMode(event.target.value as RetrievalMode)}>
                <option value="hybrid">Hybrid</option>
                <option value="semantic">Semantic</option>
                <option value="keyword">Keyword</option>
              </select>
            </label>
            {projectId && (
              <label className="assistant-claim-select">
                Optional claim for cited evidence
                <select value={claimId} onChange={(event) => setClaimId(event.target.value)}>
                  <option value="">Do not attach</option>
                  {claims.data?.items.filter((claim) => claim.managed).map((claim) => (
                    <option value={claim.id} key={claim.id}>{claim.text}</option>
                  ))}
                </select>
              </label>
            )}
            <label className="assistant-question">
              Question
              <textarea
                rows={6}
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
                placeholder="What evidence supports the project's central claim?"
              />
            </label>
            <button className="button" disabled={!question.trim() || ask.isPending}>
              <Send size={15} />
              {ask.isPending ? "Retrieving evidence…" : history.length ? "Ask follow-up" : "Ask with evidence"}
            </button>
          </form>
          {ask.error && <ErrorState error={ask.error} retry={() => ask.mutate(question.trim())} />}
        </Panel>

        <section className="assistant-answer" aria-live="polite">
          {ask.data ? (
            <Answer
              answer={ask.data.item}
              attach={claimId ? (citation) => attach.mutate(citation) : undefined}
              attaching={attach.isPending}
            />
          ) : (
            <EmptyState
              title="No answer generated"
              detail="Ask a question to retrieve workspace evidence. Insufficient evidence is reported explicitly."
            />
          )}
        </section>
      </div>
    </div>
  )
}

function Answer({
  answer,
  attach,
  attaching,
}: {
  answer: GroundedAssistantAnswer
  attach?: (citation: AssistantCitation) => void
  attaching: boolean
}) {
  return (
    <>
      <div className="assistant-answer-head">
        <div className="assistant-avatar"><Bot size={19} /></div>
        <div>
          <div className="eyebrow">Grounded answer</div>
          <div className="row-title">
            <StatusBadge value={answer.insufficient_evidence ? "insufficient evidence" : "cited"} />
            <StatusBadge value={answer.retrieval_mode} />
          </div>
        </div>
      </div>
      <div className="assistant-prose">{answer.answer}</div>
      {answer.uncertainty && (
        <div className="uncertainty-note"><ShieldCheck size={16} /><span>{answer.uncertainty}</span></div>
      )}
      <div className="citation-list">
        <h2>Workspace citations</h2>
        {answer.citations.map((citation, index) => (
          <Link className="citation-card" to={citation.navigation_target} key={citation.unit_id}>
            <span>{index + 1}</span>
            <div>
              <strong>{citation.object_type.replaceAll("_", " ")} · {citation.object_id}</strong>
              <p>{citation.excerpt}</p>
              <code>{citation.unit_id}</code>
              {attach && (
                <button
                  className="text-button"
                  disabled={attaching}
                  onClick={(event) => {
                    event.preventDefault()
                    attach(citation)
                  }}
                >
                  Attach to selected claim
                </button>
              )}
            </div>
            <ExternalLink size={14} />
          </Link>
        ))}
        {!answer.citations.length && (
          <p className="muted">No retrieved unit could ground a factual answer.</p>
        )}
      </div>
    </>
  )
}

function citationAttachment(citation: AssistantCitation) {
  if (citation.object_type === "evidence_span") {
    return { kind: "evidence_span", reference: citation.object_id }
  }
  if (citation.document_id) return { kind: "document", reference: citation.document_id }
  if (citation.source_id) return { kind: "source", reference: citation.source_id }
  return { kind: citation.object_type, reference: citation.object_id }
}
