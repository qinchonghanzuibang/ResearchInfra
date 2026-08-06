import { screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import { EvidenceGraphPage } from "../pages/EvidenceGraphPage"
import { jsonResponse, mockApi, renderWithApp } from "./test-utils"

describe("evidence graph", () => {
  it("shows a precise empty state", async () => {
    mockApi((path) => path.endsWith("/evidence-graph")
      ? jsonResponse({ nodes: [], edges: [] })
      : path.endsWith("/projects")
        ? jsonResponse({ items: [], total: 0 })
        : Promise.reject(new Error(`Unexpected request: ${path}`)))
    renderWithApp(<EvidenceGraphPage />)
    expect(await screen.findByText("No evidence relationships")).toBeInTheDocument()
  })

  it("renders only populated nodes and edges returned by the API", async () => {
    mockApi((path) => path.endsWith("/evidence-graph")
      ? jsonResponse({ nodes: [{ id: "src-1", type: "source", label: "Paper", dangling: false }, { id: "doc-1", type: "document", label: "Extracted paper", dangling: false }], edges: [{ id: "edge-1", source: "doc-1", target: "src-1", label: "extracted from", dangling: false }] })
      : path.endsWith("/projects")
        ? jsonResponse({ items: [], total: 0 })
        : Promise.reject(new Error(`Unexpected request: ${path}`)))
    renderWithApp(<EvidenceGraphPage />)
    expect(await screen.findByTestId("react-flow")).toHaveTextContent("2 nodes · 1 edges")
  })
})
