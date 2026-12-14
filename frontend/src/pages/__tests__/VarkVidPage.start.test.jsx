import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api/varkvidService", () => ({
  addTrack: vi.fn(),
  getJob: vi.fn(() => new Promise(() => {})),
  getProgress: vi.fn(),
  getRun: vi.fn(),
  getStatus: vi.fn(),
  listRuns: vi.fn(async () => ({ data: { runs: [] } })),
  openInShotcut: vi.fn(),
  reviewPlan: vi.fn(),
  startPlan: vi.fn(),
  startRender: vi.fn(),
  stopRender: vi.fn(),
  styleSampleUrl: (look) => `/api/varkvid/styles/${look}/sample`,
}));
vi.mock("../../components/layout/PageLayout", () => ({ default: ({ children }) => <div>{children}</div> }));
vi.mock("../../components/layout/PageStatus", () => ({
  default: () => null,
  PagePrimaryAction: ({ children }) => <div>{children}</div>,
  StatusChip: () => null,
}));
vi.mock("../../components/board", () => ({
  CardWorkspace: ({ cards }) => <div>{cards.map((card) => <section key={card.id}>{card.body}</section>)}</div>,
}));
vi.mock("../../components/varkvid/VideosCard", () => ({ default: () => null }));
vi.mock("../../components/varkvid/ShotCard", () => ({ default: () => null }));
vi.mock("../../components/jobs/ScheduleRequestButton", () => ({ default: () => null }));

import { getStatus, startPlan } from "../../api/varkvidService";
import VarkVidPage from "../VarkVidPage";

const STATUS = { model: true, melt: true, engines: { kokoro: true }, voices: { kokoro: [] }, tracks: [], lengths: [60] };

describe("VarkVid page: starting a plan", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    window.localStorage.setItem("varkvid.brief.v1", JSON.stringify({ brief: "How a local index answers a question" }));
    getStatus.mockResolvedValue({ data: STATUS });
  });

  it("starts one plan job however fast the button is clicked", async () => {
    let answer;
    startPlan.mockImplementation(() => new Promise((resolve) => { answer = resolve; }));
    render(<MemoryRouter><VarkVidPage /></MemoryRouter>);
    const plan = await screen.findByRole("button", { name: "Write a plan" });
    await act(async () => {});

    fireEvent.click(plan);
    fireEvent.click(plan);
    expect(startPlan).toHaveBeenCalledTimes(1);
    expect(plan).toBeDisabled();

    await act(async () => answer({ data: { job_id: "job-1" } }));
    expect(startPlan).toHaveBeenCalledTimes(1);
  });

  it("can start again after the request fails", async () => {
    startPlan.mockRejectedValueOnce(new Error("The planner is busy"));
    render(<MemoryRouter><VarkVidPage /></MemoryRouter>);
    const plan = await screen.findByRole("button", { name: "Write a plan" });
    await act(async () => {});

    await act(async () => fireEvent.click(plan));
    expect(await screen.findByText("The planner is busy")).toBeInTheDocument();
    expect(plan).toBeEnabled();
  });
});
