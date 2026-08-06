import { screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it } from "vitest"

import { InboxPage } from "../pages/InboxPage"
import { jsonResponse, mockApi, renderWithApp } from "./test-utils"

describe("inbox actions", () => {
  it("filters candidates and promotes the selected record", async () => {
    const fetchMock = mockApi((path, init) => {
      if (path.includes("/inbox?") && !init?.method) return jsonResponse({ items: [{ id: "inbox-1", title: "Evidence Paper", abstract: "Exact provenance", authors: ["Ada"], feed_id: "feed-1", url: "https://example.test", tags: ["evidence"], status: "new", type: "paper" }], total: 1 })
      if (path.endsWith("/inbox/inbox-1/promote") && init?.method === "POST") return jsonResponse({ item: { id: "src-1" } })
      throw new Error(`Unexpected request: ${path}`)
    })
    const user = userEvent.setup()
    renderWithApp(<InboxPage />)

    expect(await screen.findByText("Evidence Paper")).toBeInTheDocument()
    await user.type(screen.getByPlaceholderText(/Search titles/), "Ada")
    await user.click(screen.getByRole("button", { name: "Promote" }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/inbox/inbox-1/promote",
      expect.objectContaining({ method: "POST" }),
    ))
  })
})
