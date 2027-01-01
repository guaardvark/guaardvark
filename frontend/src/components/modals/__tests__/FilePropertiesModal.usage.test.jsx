import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";

vi.mock("../../../api", () => ({
  getClients: vi.fn(async () => []), getProjects: vi.fn(async () => []), getWebsites: vi.fn(async () => []),
}));
vi.mock("../../../api/documentService", () => ({ getDocumentUsage: vi.fn() }));

import { getDocumentUsage } from "../../../api/documentService";
import FilePropertiesModal from "../FilePropertiesModal";

const FILE = { id: 7, filename: "lease.pdf", index_status: "INDEXED", tags: [], notes: "" };
const usage = (more) => ({ reply_count: 0, last_used: null, matched_by_name: 0, unclear: 0, replies: [], ...more });
const reply = (more) => ({
  message_id: 41, session_id: "session_9", project_id: null, question: "When is rent due?",
  answered_at: "2026-12-30T10:00:00-05:00", passages: 2, relevance: 0.91, matched_by: "id", ...more,
});

const Address = () => { const { pathname, search } = useLocation(); return <div data-testid="address">{pathname + search}</div>; };
const show = (file = FILE) => {
  const onClose = vi.fn();
  render(<MemoryRouter><FilePropertiesModal open fileData={file} onClose={onClose} onSave={vi.fn()} onDelete={vi.fn()} /><Address /></MemoryRouter>);
  return onClose;
};

describe("file Properties: the chat replies a file was used in", () => {
  beforeEach(() => vi.clearAllMocks());

  it("lists them and opens the chat at the reply picked", async () => {
    getDocumentUsage.mockResolvedValue(usage({ reply_count: 1, last_used: reply().answered_at, replies: [reply()] }));
    const onClose = show();
    expect(await screen.findByText(/1 saved reply was given text from this file/)).toBeTruthy();
    expect(screen.getByText(/2 passages · relevance 0\.91/i)).toBeTruthy();
    fireEvent.click(screen.getByText("When is rent due?"));
    expect(onClose).toHaveBeenCalled();
    expect(screen.getByTestId("address").textContent).toBe("/chat?session=session_9&message=41");
  });

  it("opens a project's reply in that project's chat", async () => {
    getDocumentUsage.mockResolvedValue(usage({ reply_count: 1, last_used: reply().answered_at, replies: [reply({ project_id: 5 })] }));
    show();
    fireEvent.click(await screen.findByText("When is rent due?"));
    expect(screen.getByTestId("address").textContent).toBe("/chat/5?session=session_9&message=41");
  });

  it("says when there are none, when the file is not indexed, and when loading failed", async () => {
    getDocumentUsage.mockResolvedValueOnce(usage());
    show();
    expect(await screen.findByText("No saved chat reply has been given text from this file.")).toBeTruthy();
    getDocumentUsage.mockResolvedValueOnce(usage());
    show({ ...FILE, id: 8, index_status: "NOT_INDEXED" });
    expect(await screen.findByText("Chat can search this file once it is indexed.")).toBeTruthy();
    getDocumentUsage.mockRejectedValueOnce(new Error("down"));
    show({ ...FILE, id: 9 });
    expect(await screen.findByText(/could not be loaded/)).toBeTruthy();
  });

  it("says how older replies were matched and which are left out", async () => {
    getDocumentUsage.mockResolvedValue(usage({
      reply_count: 30, last_used: reply().answered_at, matched_by_name: 2, unclear: 1, replies: [reply({ passages: null, relevance: null })] }));
    show();
    expect(await screen.findByText("2 older replies are matched by file name.")).toBeTruthy();
    expect(screen.getByText(/several files share the name, so it is not counted/)).toBeTruthy();
    expect(screen.getByText("Showing the latest 1.")).toBeTruthy();
  });
});
