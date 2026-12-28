// Under a reply: the document passages it was given, with where they came from
// and how they scored.
import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import ContextUsedChips from "../ContextUsedChips";

const passages = {
  legs: ["vector", "bm25"],
  items: [
    { source: "lease.pdf", text: "Rent is due on the first.", page: "4", section: "Payment", score: 0.912, similarity: 0.7 },
    { source: "lease.pdf", text: "Late rent adds a fee.", score: 0 },
    { source: "house-rules.md", text: "Quiet hours start at ten." },
  ],
};

describe("ContextUsedChips passages", () => {
  it("names each document once, closed until it is pressed", () => {
    render(<ContextUsedChips passages={passages} />);
    expect(screen.getByRole("button", { name: /lease\.pdf/ })).toHaveTextContent("lease.pdf · 2 passages");
    expect(screen.getByRole("button", { name: /house-rules\.md/ })).toHaveTextContent("house-rules.md · 1 passage");
    expect(screen.queryByText("Rent is due on the first.")).not.toBeInTheDocument();
  });

  it("opens a document's passages with their place and scores, and closes them again", async () => {
    render(<ContextUsedChips passages={passages} />);
    const lease = screen.getByRole("button", { name: /lease\.pdf/ });
    fireEvent.click(lease);
    expect(lease).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Rent is due on the first.")).toBeInTheDocument();
    expect(screen.getByText("Payment · page 4 · relevance 0.91 · similarity 0.70")).toBeInTheDocument();
    // A score of zero is a score.
    expect(screen.getByText("relevance 0.00")).toBeInTheDocument();
    expect(screen.getByText("Found by meaning and by keyword.")).toBeInTheDocument();
    expect(screen.queryByText("Quiet hours start at ten.")).not.toBeInTheDocument();
    fireEvent.click(lease);
    await waitFor(() => expect(screen.queryByText("Rent is due on the first.")).not.toBeInTheDocument());
  });

  it("shows nothing for a reply that was given none", () => {
    const { container } = render(<ContextUsedChips passages={{ items: [], legs: [] }} items={[]} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("keeps what the reply looked up elsewhere beside them", () => {
    render(<ContextUsedChips passages={passages} items={[{ ref: "memory:1", kind: "memory", title: "Prefers short answers" }]} />);
    expect(screen.getByTestId("context-used")).toHaveTextContent("Memory · Prefers short answers");
    expect(screen.getByTestId("passages-used")).toBeInTheDocument();
  });
});
