import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen, cleanup } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

// The page lays its cards out on the shared board, which reads the grid from the layout context.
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
vi.mock("../../contexts/UnifiedProgressContext", () => ({
  useUnifiedProgress: () => ({ activeProcesses: new Map(), unifiedJobs: new Map(), socketRef: { current: null } }),
  useImageProcesses: () => [],
}));
vi.mock("../../hooks/useJobsGate", () => ({ default: () => ({ gpuBusy: false, blockReason: null }) }));
vi.mock("../../components/layout/PageLayout", () => ({
  default: ({ children, actions }) => (
    <div>
      {actions}
      {children}
    </div>
  ),
}));
vi.mock("../../components/filmcrew/CharacterPicker", () => ({ default: () => null }));
vi.mock("../../components/images/BatchHistoryCard", () => ({ default: () => null }));
vi.mock("../../components/common/GpuGateBanner", () => ({ default: () => null }));

import BatchImageGeneratorPage from "../BatchImageGeneratorPage";

// Nothing installed: the recommended model is listed but not on disk.
const MODELS = {
  success: true,
  data: {
    models: [
      {
        id: "zimage-turbo",
        label: "Z-Image Turbo",
        name: "Z-Image Turbo",
        is_downloaded: false,
        availability: "downloadable",
        size_gb: 16,
        recommended: true,
      },
    ],
    unavailable_models: [],
    adapters: [],
  },
};

beforeEach(() => {
  global.fetch = vi.fn(async (url) => ({
    ok: true,
    status: 200,
    headers: { get: () => "application/json" },
    json: async () => (String(url).endsWith("/batch-image/models") ? MODELS : {}),
    // The page reads the model list through apiClient.handleResponse, which reads text().
    text: async () => JSON.stringify(String(url).endsWith("/batch-image/models") ? MODELS : {}),
  }));
});

const renderPage = async () => {
  render(
    <MemoryRouter initialEntries={["/batch-images"]}>
      <BatchImageGeneratorPage embedded />
    </MemoryRouter>,
  );
  await act(async () => {});
};

describe("Image Gen model install", () => {
  it("offers Install when no image model is installed", async () => {
    await renderPage();
    expect(screen.getByText("No image model is installed yet.")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Install" }).length).toBeGreaterThan(0);
    // Auto may still render through ComfyUI, so Start stays available.
    expect(screen.getByRole("button", { name: "Start Generation" })).not.toBeDisabled();
  });

  it("never asks the backend to download a model", async () => {
    await renderPage();
    fireEvent.change(screen.getByPlaceholderText(/Paste your complete prompt here/), {
      target: { value: "a red fox in snow" },
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Start Generation" }));
    });

    const call = global.fetch.mock.calls.find(([url]) => String(url).endsWith("/batch-image/generate/prompts"));
    expect(call).toBeDefined();
    const body = JSON.parse(call[1].body);
    expect(body.prompts).toEqual(["a red fox in snow"]);
    expect(body).not.toHaveProperty("allow_model_download");
  });

  it("says what to change before an install that could not run here", async () => {
    const [model] = MODELS.data.models;
    const saved = { ...model };
    Object.assign(model, { id: "realistic-vision", label: "Realistic Vision", name: "Realistic Vision", size_gb: 4, ram_gb: 6, fits_ram: false, wsl_memory_gb: 10 });
    try {
      await renderPage();
      expect(screen.getByText(/Ubuntu has too little RAM. Realistic Vision needs the least. Write memory=10GB/)).toBeInTheDocument();
      expect(screen.queryByText("No image model is installed yet.")).not.toBeInTheDocument();

      cleanup();
      vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue("Mozilla/5.0 Chrome/150.0 Electron/45.5.0");
      await renderPage();
      expect(screen.getByText(/press Alt, open the Guaardvark menu, choose Memory for Guaardvark/)).toBeInTheDocument();
      expect(screen.queryByText(/wslconfig/)).not.toBeInTheDocument();
    } finally {
      vi.restoreAllMocks();
      ["ram_gb", "fits_ram", "wsl_memory_gb"].forEach((key) => delete model[key]);
      Object.assign(model, saved);
    }
  });
});
