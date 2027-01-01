// A fix that failed its scratch-copy checks says why and is not offered for approval.
import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

const fix = (id, checks) => ({
  id, run_id: 26, file_path: `backend/routes/file_${id}.py`, severity: "medium", status: "proposed",
  fix_description: `about ${id}`, proposed_diff: "-a\n+b\n", created_at: new Date().toISOString(),
  freshness: { state: "current" }, checks,
});
const service = vi.hoisted(() => ({
  listPendingFixes: vi.fn(), countWaitingFixes: vi.fn(async () => ({ data: {} })), approveFix: vi.fn(async () => ({})),
}));
vi.mock("../../../api/selfImprovementService", () => ({ selfImprovementService: service, onFixesChanged: () => () => {} }));
vi.mock("../../common/CodeHighlighter", () => ({ default: ({ children }) => <pre>{children}</pre> }));

import FixesModal from "../FixesModal";

const BROKEN = { state: "failed", reason: "it breaks the code it is in (line 40: invalid syntax)" };

describe("FixesModal", () => {
  beforeEach(() => vi.clearAllMocks());

  it("offers no Approve for a fix that failed its checks, and says why", async () => {
    service.listPendingFixes.mockResolvedValue({ data: [fix(1, BROKEN)] });
    render(<FixesModal open onClose={() => {}} />);
    fireEvent.click(await screen.findByText("…/routes/file_1.py"));
    expect(await screen.findByText(/line 40: invalid syntax/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.getByRole("button", { name: "Reject" })).toBeTruthy();
  });

  it("leaves failed fixes out of Approve all", async () => {
    const good = { state: "passed", reason: "" };
    service.listPendingFixes.mockResolvedValue({ data: [fix(1, BROKEN), fix(2, good), fix(3, { state: "unchecked", reason: "" })] });
    render(<FixesModal open onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Approve all (2)" }));
    await waitFor(() => expect(service.approveFix.mock.calls.map(([id]) => id)).toEqual([2, 3]));
  });
});
