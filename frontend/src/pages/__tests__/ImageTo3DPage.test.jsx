import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../contexts/LayoutContext", () => {
  const layout = {
    gridSettings: {
      CONTAINER_PADDING_PX: 4,
      CARD_MARGIN_PX: 8,
      COLS_COUNT: 175,
      ROW_HEIGHT_PX: 10,
      cardGridW: 35,
      cardGridH: 49,
      cardMinGridW: 30,
    },
  };
  return { useDashboardWidth: () => 1750, useLayout: () => layout };
});

vi.mock("../../api/imageTo3dService", () => ({
  deleteModel: vi.fn(),
  getCapabilities: vi.fn(async () => ({ data: { installed: true, available: true, comfyui_up: true } })),
  getJob: vi.fn(),
  listModels: vi.fn(async () => ({ data: { models: [] } })),
  startMoves: vi.fn(),
  startRun: vi.fn(),
  uploadPhoto: vi.fn(),
}));

vi.mock("../../components/dashboard/recentMedia", () => ({
  loadRecentMedia: vi.fn(async () => []),
  thumbnailUrl: vi.fn(() => ""),
}));

vi.mock("../../components/viewer/GlbViewer", () => ({
  default: ({ url, move }) => <div data-testid="viewer" data-url={url} data-move={move} />,
}));

import { getCapabilities, getJob, listModels, startMoves } from "../../api/imageTo3dService";
import ImageTo3DPage from "../ImageTo3DPage";
import PageLayout from "../../components/layout/PageLayout";

describe("ImageTo3DPage on the card board", () => {
  beforeEach(() => {
    global.ResizeObserver = class {
      observe() {}
      disconnect() {}
    };
    global.fetch = vi.fn(async () => ({ ok: false, status: 404, statusText: "NOT FOUND", json: async () => ({}) }));
  });
  afterEach(() => {
    delete global.ResizeObserver;
  });

  const renderPage = () =>
    render(
      <MemoryRouter>
        <PageLayout title="Studio">
          <ImageTo3DPage />
        </PageLayout>
      </MemoryRouter>,
    );

  it("shows the picture, viewer and models as three cards with drag handles", async () => {
    renderPage();
    for (const title of ["Picture", "3D model", "My 3D models"]) {
      const bar = (await screen.findByText(title)).closest(".card-header-buttons");
      expect(bar).not.toBeNull();
    }
    expect(document.querySelectorAll(".card-header-buttons")).toHaveLength(3);
  });

  it("puts the Layout button and Make 3D model in the page header", async () => {
    renderPage();
    expect(await screen.findByRole("button", { name: /Layout/ })).toBeInTheDocument();
    const make = await screen.findByRole("button", { name: "Make 3D model" });
    // No picture chosen yet, so Make stays off; and it is not repeated inside a card.
    expect(make).toBeDisabled();
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Make 3D model" })).toHaveLength(1));
    expect(make.closest(".card-header-buttons")).toBeNull();
    expect(make.closest(".react-grid-item")).toBeNull();
  });

  const FIGURE = { stem: "m1", created_at: "2026-01-01T00:00:00", triangles: 10, seconds: 1, seed: 1, urls: { glb: "/m1.glb" } };
  const MOVING = {
    ...FIGURE,
    urls: { ...FIGURE.urls, glb_moves: "/m1_moves.glb" },
    moves: [{ name: "Walk", seconds: 1.3 }, { name: "CoverLeft", seconds: 2 }],
  };
  const caps = (installed) => ({
    data: {
      installed: true, available: true, comfyui_up: true,
      moves: { installed, install: { id: "figure-skeleton", name: "Moves", download_gb: 1.05 } },
    },
  });

  it("adds moves to the figure shown and plays the first one", async () => {
    window.localStorage.clear();
    getCapabilities.mockResolvedValue(caps(true));
    listModels.mockResolvedValueOnce({ data: { models: [FIGURE] } }).mockResolvedValue({ data: { models: [MOVING] } });
    startMoves.mockResolvedValue({ data: { job_id: "tooljob_1", status: "queued" } });
    getJob.mockResolvedValue({ data: { job_id: "tooljob_1", status: "done", result: { success: true, metadata: { stem: "m1" } } } });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Add moves" }));
    await waitFor(() => expect(screen.getByTestId("viewer")).toHaveAttribute("data-move", "Walk"));
    expect(startMoves).toHaveBeenCalledWith("m1");
    expect(screen.getByTestId("viewer")).toHaveAttribute("data-url", "/m1_moves.glb");
    expect(screen.queryByRole("button", { name: /add moves/i })).toBeNull();
    fireEvent.mouseDown(screen.getByRole("combobox"));
    fireEvent.click(await screen.findByRole("option", { name: "Back to the wall, look left" }));
    expect(screen.getByTestId("viewer")).toHaveAttribute("data-move", "CoverLeft");
  });

  it("says why a model cannot be given moves", async () => {
    window.localStorage.clear();
    getCapabilities.mockResolvedValue(caps(true));
    listModels.mockResolvedValue({ data: { models: [FIGURE] } });
    startMoves.mockResolvedValue({ data: { job_id: "tooljob_2", status: "queued" } });
    getJob.mockResolvedValue({ data: { job_id: "tooljob_2", status: "failed", result: { success: false, error: "The left arm is joined." } } });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Add moves" }));
    expect(await screen.findByText("The left arm is joined.")).toBeInTheDocument();
  });

  it("installs the skeleton model on the press, in the same job", async () => {
    window.localStorage.clear();
    startMoves.mockReset();
    getCapabilities.mockResolvedValue(caps(false));
    listModels.mockResolvedValueOnce({ data: { models: [FIGURE] } }).mockResolvedValue({ data: { models: [MOVING] } });
    startMoves.mockResolvedValue({ data: { job_id: "tooljob_3", status: "queued" } });
    let end;
    getJob
      .mockResolvedValueOnce({ data: { job_id: "tooljob_3", status: "running", stage: "installing", progress: 40 } })
      .mockReturnValue(new Promise((resolve) => { end = resolve; }));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Install and add moves (1.05 GB)" }));
    expect(await screen.findByText(/Installing the skeleton model/)).toBeInTheDocument();
    expect(startMoves).toHaveBeenCalledTimes(1);
    // Kept, so a page left or reloaded meanwhile picks the job up again.
    expect(JSON.stringify({ ...window.localStorage })).toContain("tooljob_3");
    end({ data: { job_id: "tooljob_3", status: "done", result: { success: true, metadata: { stem: "m1" } } } });
    await waitFor(() => expect(screen.getByTestId("viewer")).toHaveAttribute("data-move", "Walk"));
  });
});
