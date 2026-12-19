import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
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
  startRun: vi.fn(),
  uploadPhoto: vi.fn(),
}));

vi.mock("../../components/dashboard/recentMedia", () => ({
  loadRecentMedia: vi.fn(async () => []),
  thumbnailUrl: vi.fn(() => ""),
}));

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
});
