import React from "react";
import { beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { OpportunityDetail, OpportunityList, useOpportunityInbox } from "../OpportunityInbox";
import { fetchOpportunities, runPass, updateOpportunity, unmuteCommunity } from "../../../api/outreachService";

vi.mock("../../../api/outreachService", () => ({
  fetchOpportunities: vi.fn(), updateOpportunity: vi.fn(), runPass: vi.fn(), unmuteCommunity: vi.fn(),
}));

const item = {
  id: 19, revision: "r1", action: "comment", score: 70, checked: true,
  source: { title: "Which local model?", author: "reader", community: "tools", why: "Asks for a recommendation" },
  platform: "reddit", target_url: "https://example.com/thread", points: { fit: 55, freshness: 0, question: 15 },
};
function Harness({ onDraft }) {
  const inbox = useOpportunityInbox(true, onDraft);
  return <MemoryRouter><OpportunityList inbox={inbox} /><OpportunityDetail inbox={inbox} /></MemoryRouter>;
}
beforeEach(() => {
  vi.resetAllMocks();
  fetchOpportunities.mockResolvedValue({ items: [item], muted: [] });
});

it("explains ranking and only drafts the selected row", async () => {
  const onDraft = vi.fn();
  updateOpportunity.mockResolvedValue({ draft: { id: 19, status: "drafted" } });
  render(<Harness onDraft={onDraft} />);
  expect(await screen.findByText("Asks for a recommendation")).toBeInTheDocument();
  expect(screen.getByText("Relevance 55/70")).toBeInTheDocument();
  expect(screen.getByText("Post date unknown")).toBeInTheDocument();
  expect(updateOpportunity).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Draft reply" }));
  await waitFor(() => expect(onDraft).toHaveBeenCalledWith({ id: 19, status: "drafted" }));
  expect(updateOpportunity).toHaveBeenCalledWith(item, "draft");
});

it("requests discovery without drafting and links to Jobs", async () => {
  runPass.mockResolvedValue({ task_id: 42 });
  render(<Harness />);
  fireEvent.change(screen.getByLabelText("Topic (optional)"), { target: { value: "local search" } });
  fireEvent.click(screen.getByRole("button", { name: "Find conversations" }));
  expect(await screen.findByText("Track search #42 in Jobs")).toHaveAttribute("href", "/tasks");
  expect(runPass).toHaveBeenCalledWith({ platform: "recon", topics: ["local search"], inbox_only: true, chain_draft: false });
  expect(updateOpportunity).not.toHaveBeenCalled();
});

it("filters saved items, blocks repeat replies and lets the reviewer unmute", async () => {
  const muted = { platform: "reddit", community: "savedgroup" };
  fetchOpportunities.mockResolvedValue({ items: [item, {
    ...item, id: 20, saved: true, checked: false, blocked: "Already replied",
    source: { title: "Other thread", community: "ideas" },
  }], muted: [muted] });
  unmuteCommunity.mockResolvedValue({ ok: true });
  render(<Harness />);
  await screen.findByText("Asks for a recommendation");
  fireEvent.click(screen.getByRole("button", { name: "Saved" }));
  expect(screen.getByRole("button", { name: "Draft reply" })).toBeDisabled();
  expect(screen.getByText("Already replied")).toBeInTheDocument();
  expect(screen.getByText("Relevance unchecked")).toBeInTheDocument();
  fireEvent.click(screen.getByText("Muted (1)"));
  fireEvent.click(screen.getByText(/Unmute/));
  await waitFor(() => expect(unmuteCommunity).toHaveBeenCalledWith(muted));
});

it("keeps the conversation being read when a higher ranking item arrives", async () => {
  const { rerender } = render(<Harness />);
  await screen.findByText("Asks for a recommendation");
  const other = { ...item, id: 21, score: 99, source: { title: "A newer question" } };
  fetchOpportunities.mockResolvedValue({ items: [other, { ...item, saved: true }], muted: [] });
  updateOpportunity.mockResolvedValue({ ok: true });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await screen.findByText("A newer question");
  rerender(<Harness />);
  expect(screen.getByText("Asks for a recommendation")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Remove from saved" })).toBeEnabled();
});
