import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

const listActiveJobs = vi.fn();
const cancelJob = vi.fn();

vi.mock("../../../contexts/UnifiedProgressContext", () => ({
  useUnifiedProgress: () => ({ activeProcesses: new Map(), unifiedJobs: new Map() }),
}));
vi.mock("../../../api/jobsService", () => ({
  listActiveJobs: (...args) => listActiveJobs(...args),
  cancelJob: (...args) => cancelJob(...args),
}));

const { default: TaskQueueIndicator } = await import("../TaskQueueIndicator");

const batch = {
  id: "image_batch:B1", kind: "image_batch", native_id: "B1", status: "running", progress: 40,
  label: "Images: Neon Harbor", cancellable: true, metadata: {},
};
const waitingClip = {
  id: "video_gen:V1", kind: "video_gen", native_id: "V1", status: "pending", progress: 0,
  label: "VideoGen [queued]: Harbor pan", cancellable: true, metadata: { display_name: "Harbor pan" },
};
const indexing = {
  id: "unified:p1", kind: "unified", native_id: "p1", status: "running", progress: 10,
  label: "Indexing notes.pdf", cancellable: false, metadata: { process_type: "indexing", process_id: "p1" },
};

const openList = async () => {
  render(<TaskQueueIndicator />);
  await waitFor(() => expect(listActiveJobs).toHaveBeenCalled());
  fireEvent.click(screen.getByTestId("footer-jobs-button"));
  return screen.findByRole("list");
};

describe("TaskQueueIndicator", () => {
  beforeEach(() => {
    listActiveJobs.mockReset().mockResolvedValue({ jobs: [batch, waitingClip, indexing] });
    cancelJob.mockReset().mockResolvedValue({ cancelled: true });
  });

  it("lists every job once, by name and state", async () => {
    const list = await openList();
    expect(listActiveJobs).toHaveBeenCalledWith(expect.objectContaining({ distinct: true }));
    expect(within(list).getAllByRole("listitem")).toHaveLength(3);
    expect(within(list).getByText("Neon Harbor")).toBeInTheDocument();
    expect(within(list).getByText(/40%/)).toBeInTheDocument();
    expect(within(list).getByText("Harbor pan")).toBeInTheDocument();
    expect(within(list).getByText(/Waiting/)).toBeInTheDocument();
  });

  it("cancels with the X, once, and says it is stopping", async () => {
    await openList();
    fireEvent.click(screen.getByRole("button", { name: "Cancel Neon Harbor" }));
    expect(cancelJob).toHaveBeenCalledTimes(1);
    expect(cancelJob).toHaveBeenCalledWith("image_batch:B1");
    expect(await screen.findByText(/Stopping/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel Neon Harbor" })).not.toBeInTheDocument();
  });

  it("cancels from the right-click menu, drawn above the list", async () => {
    await openList();
    fireEvent.contextMenu(screen.getByTestId("footer-job-video_gen:V1"), { clientX: 10, clientY: 10 });
    const item = await screen.findByRole("menuitem", { name: "Cancel job" });
    expect(Number(getComputedStyle(item.closest(".MuiMenu-root")).zIndex)).toBeGreaterThan(10000);
    fireEvent.click(item);
    expect(cancelJob).toHaveBeenCalledWith("video_gen:V1");
  });

  it("offers no X where a cancel would not stop the work", async () => {
    await openList();
    expect(screen.queryByRole("button", { name: /Cancel Indexing/ })).not.toBeInTheDocument();
    fireEvent.contextMenu(screen.getByTestId("footer-job-unified:p1"), { clientX: 10, clientY: 10 });
    expect(await screen.findByRole("menuitem")).toHaveAttribute("aria-disabled", "true");
  });

  it("says so when a cancel is refused, and gives the X back", async () => {
    cancelJob.mockResolvedValue({ cancelled: false });
    await openList();
    fireEvent.click(screen.getByRole("button", { name: "Cancel Neon Harbor" }));
    expect(await screen.findByText("Cancel refused")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel Neon Harbor" })).toBeInTheDocument();
  });
});
