import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";

vi.mock("../../../api/varkvidService", () => ({
  getJob: vi.fn(),
  getProgress: vi.fn(),
  getRun: vi.fn(),
  renderRun: vi.fn(),
  sheetUrl: (runId) => `/api/varkvid/runs/${runId}/sheet?kind=plan`,
}));

import { getJob, getProgress, getRun, renderRun } from "../../../api/varkvidService";
import VarkVidPlanCard from "../VarkVidPlanCard";

const PLAN = { title: "How the index works", estimated_seconds: 42, shots: [{ template: "statement", heading: "One", narration: "First line." }] };
const failure = (message, status) => Object.assign(new Error(message), { status });

const renderCard = (card = { job_id: "job-1", run_id: "run-1", progress_key: "pk-1" }) =>
  render(
    <MemoryRouter>
      <VarkVidPlanCard card={card} />
    </MemoryRouter>,
  );

describe("VarkVidPlanCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getProgress.mockResolvedValue({ data: null });
  });

  it("shows the contact sheet once the plan job is done", async () => {
    getJob.mockResolvedValue({ data: { status: "done", result: { success: true } } });
    getRun.mockResolvedValue({ data: { plan: PLAN, shapes: {} } });
    renderCard();
    expect(await screen.findByAltText("The plan's 1 shots, numbered in order")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Render" })).toBeEnabled();
  });

  it("offers Retry after a network error and follows the job again", async () => {
    getJob.mockRejectedValueOnce(failure("Network Error"));
    getRun.mockRejectedValueOnce(failure("Network Error"));
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));

    getJob.mockResolvedValue({ data: { status: "done", result: { success: true } } });
    getRun.mockResolvedValue({ data: { plan: PLAN, shapes: {} } });
    expect(await screen.findByRole("button", { name: "Render" })).toBeInTheDocument();
    expect(screen.queryByText("Network Error")).not.toBeInTheDocument();
    expect(getJob).toHaveBeenCalledTimes(2);
  });

  it("does not offer Retry for a run that is gone", async () => {
    getJob.mockRejectedValue(failure("Not found", 404));
    getRun.mockRejectedValue(failure("Not found", 404));
    renderCard();
    expect(await screen.findByText("This VarkVid is no longer on this machine.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("shows the sheet again for the next job after it failed to load once", async () => {
    getJob.mockResolvedValue({ data: { status: "done", result: { success: true } } });
    getRun.mockResolvedValue({ data: { plan: PLAN, shapes: {} } });
    renderCard();
    const sheet = await screen.findByAltText("The plan's 1 shots, numbered in order");
    fireEvent.error(sheet);
    await waitFor(() => expect(screen.queryByAltText("The plan's 1 shots, numbered in order")).not.toBeInTheDocument());

    // The render fails; the card goes back to the plan, and the sheet is tried again.
    renderRun.mockResolvedValue({ data: { job_id: "job-2", progress_key: "pk-2", run_id: "run-1" } });
    getJob.mockResolvedValue({ data: { status: "failed", result: { success: false, error: "melt stopped" } } });
    fireEvent.click(screen.getByRole("button", { name: "Render" }));
    expect(await screen.findByText("melt stopped")).toBeInTheDocument();
    expect(screen.getByAltText("The plan's 1 shots, numbered in order")).toBeInTheDocument();
  });
});
