import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api/varkvidService", () => ({
  addTrack: vi.fn(),
  getJob: vi.fn(() => new Promise(() => {})),
  getProgress: vi.fn(),
  getRun: vi.fn(),
  getStatus: vi.fn(),
  listRuns: vi.fn(async () => ({ data: { runs: [] } })),
  openInShotcut: vi.fn(),
  reviewPlan: vi.fn(async () => ({ data: { problems: [] } })),
  startPlan: vi.fn(),
  startRender: vi.fn(async () => ({ data: { job_id: "job-1", progress_key: "key-1" } })),
  stopRender: vi.fn(),
  styleSampleUrl: (look) => `/api/varkvid/styles/${look}/sample`,
}));
vi.mock("../../api/videoEditorService", () => ({ installEditorTool: vi.fn() }));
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

import { getRun, getStatus, startRender } from "../../api/varkvidService";
import { installEditorTool } from "../../api/videoEditorService";
import VarkVidPage from "../VarkVidPage";

const STATUS = { model: true, melt: true, engines: { kokoro: true }, voices: { kokoro: [] }, tracks: [], lengths: [60] };
const RUN = { plan: { shots: [{ say: "One machine, one index." }], asked: {}, seconds: 60 }, shapes: {} };

const openPlan = async () => {
  render(<MemoryRouter initialEntries={["/varkvid?run=r1"]}><VarkVidPage /></MemoryRouter>);
  const approve = await screen.findByRole("button", { name: "Approve and render" });
  await act(async () => {});
  return approve;
};

describe("VarkVid page: Approve and render without melt", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    getRun.mockResolvedValue({ data: RUN });
  });

  it("installs melt from the press, then starts the render", async () => {
    getStatus.mockResolvedValue({ data: { ...STATUS, melt: false } });
    installEditorTool.mockImplementation(async () => {
      getStatus.mockResolvedValue({ data: STATUS });
      return {};
    });
    const approve = await openPlan();
    expect(approve).toBeEnabled();
    expect(screen.getByTestId("varkvid-needs-melt")).toHaveTextContent("Install melt");

    await act(async () => fireEvent.click(approve));
    expect(installEditorTool).toHaveBeenCalledWith("melt");
    await waitFor(() => expect(startRender).toHaveBeenCalledTimes(1));
  });

  it("says so and renders nothing when the install does not bring melt", async () => {
    getStatus.mockResolvedValue({ data: { ...STATUS, melt: false } });
    installEditorTool.mockResolvedValue({});
    const approve = await openPlan();

    await act(async () => fireEvent.click(approve));
    expect(await screen.findByText(/melt was still not found/)).toBeInTheDocument();
    expect(startRender).not.toHaveBeenCalled();
  });

  it("shows why the install failed", async () => {
    getStatus.mockResolvedValue({ data: { ...STATUS, melt: false } });
    installEditorTool.mockRejectedValue(new Error("apt could not reach the package index"));
    const approve = await openPlan();

    await act(async () => fireEvent.click(approve));
    expect(await screen.findByText("apt could not reach the package index")).toBeInTheDocument();
    expect(startRender).not.toHaveBeenCalled();
    expect(approve).toBeEnabled();
  });
});
