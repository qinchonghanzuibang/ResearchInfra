import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowRight, Check, Database, FileText, X } from "lucide-react"
import { Link } from "react-router-dom"

import { api } from "../api"
import type { ObjectResponse, OnboardingState } from "../types"

export function OnboardingPanel() {
  const queryClient = useQueryClient()
  const onboarding = useQuery({
    queryKey: ["onboarding"],
    queryFn: () => api<ObjectResponse<OnboardingState>>("/onboarding"),
  })
  const dismiss = useMutation({
    mutationFn: () => api<ObjectResponse<OnboardingState>>("/onboarding", { method: "POST", body: JSON.stringify({ completed: true }) }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["onboarding"] }),
  })
  const state = onboarding.data?.item
  if (!state?.show) return null
  return <section className="onboarding-panel" aria-labelledby="onboarding-title">
    <button className="icon-button onboarding-dismiss" aria-label="Dismiss onboarding" onClick={() => dismiss.mutate()}><X /></button>
    <div className="onboarding-copy"><div className="eyebrow">Start with your own research</div><h2 id="onboarding-title">A clean, inspectable workspace</h2><p>Imports become canonical files and metadata. Search uses a disposable derived index—no provider or API key is needed.</p><Link className="button" to="/import">Import papers <ArrowRight /></Link></div>
    <ol className="onboarding-steps">{state.steps.map((step, index) => <li className={step.complete ? "complete" : ""} key={step.id}><span>{step.complete ? <Check /> : index + 1}</span><div><strong>{step.label}</strong><small>{step.complete ? "Completed from workspace state" : stepHint(step.id)}</small></div></li>)}</ol>
    <div className="onboarding-principles"><span><FileText />Canonical YAML, Markdown, JSON and source files</span><span><Database />Disposable SQLite search index</span></div>
  </section>
}

function stepHint(id: string) {
  return ({ import: "PDF, text, bibliography, arXiv, DOI or URL", inspect: "Open extracted text in Library", evidence: "Select an exact span and save it", project: "Scope a concrete research question", claim: "Attach evidence with an explicit relationship" } as Record<string, string>)[id]
}
