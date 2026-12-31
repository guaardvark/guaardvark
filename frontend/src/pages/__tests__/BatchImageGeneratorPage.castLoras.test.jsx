import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
vi.mock("../../components/filmcrew/CharacterPicker", () => ({
  default: ({ onChange }) => <button type="button" onClick={() => onChange([1])}>pick cast</button>,
}));
// The page is tested without the extensions installed on the machine running the test.
vi.mock("../../extensions", () => ({ extensionStoreSlices: () => [], extensionLogo: () => null }));
vi.mock("../../components/images/CastStrengthSlider", () => ({ default: () => null }));
vi.mock("../../components/images/BatchHistoryCard", () => ({ default: () => null }));
vi.mock("../../components/common/GpuGateBanner", () => ({ default: () => null }));

import BatchImageGeneratorPage from "../BatchImageGeneratorPage";

const LORAS = [
  { id: "portrait", name: "Portrait", applies_to: ["zimage"], is_downloaded: true },
  { id: "anime", name: "Anime", applies_to: ["moss-image"], is_downloaded: true },
];
const asked = [];
// What the server says about the cast's base model and the catalog; a test may change them.
let castInstall;
let models;

beforeEach(() => {
  localStorage.clear();
  asked.length = 0;
  castInstall = null;
  models = [];
  global.fetch = vi.fn(async (url) => {
    const u = String(url);
    asked.push(u);
    const data = u.includes("keyframe-lora-families")
      ? { families: [{ id: "zimage", label: "Z-Image" }], reason: null, install: castInstall }
      : u.endsWith("/batch-image/models") ? { models, adapters: LORAS } : {};
    const body = { success: true, data };
    return {
      ok: true, status: 200, headers: { get: () => "application/json" },
      json: async () => body, text: async () => JSON.stringify(body),
    };
  });
});

describe("Image Gen LoRAs beside a cast character", () => {
  it("offers the ones for the character's base and disables the rest", async () => {
    await act(async () => {
      render(<MemoryRouter><BatchImageGeneratorPage /></MemoryRouter>);
    });
    await act(async () => { fireEvent.click(screen.getByText("pick cast")); });
    const chip = (name) => screen.getByText(name).closest(".MuiChip-root");
    await waitFor(() => expect(screen.getByText("Portrait")).toBeInTheDocument());
    expect(chip("Portrait")).not.toHaveClass("Mui-disabled");
    expect(chip("Anime")).toHaveClass("Mui-disabled");
    expect(screen.getByText(/renders on Z-Image/)).toBeInTheDocument();
    expect(asked.some((u) => u.includes("image_model=") && u.includes("subject_ids=1"))).toBe(true);
    fireEvent.click(chip("Portrait"));
    expect(chip("Portrait")).toHaveClass("MuiChip-filled");
  });

  it("gives a LoRA that is on its own strength, and keeps it for the next visit", async () => {
    await act(async () => {
      render(<MemoryRouter><BatchImageGeneratorPage /></MemoryRouter>);
    });
    await act(async () => { fireEvent.click(screen.getByText("pick cast")); });
    await waitFor(() => expect(screen.getByText("Portrait")).toBeInTheDocument());
    expect(screen.queryByLabelText("Strength of Portrait")).toBeNull();
    fireEvent.click(screen.getByText("Portrait").closest(".MuiChip-root"));
    const slider = screen.getByLabelText("Strength of Portrait");
    expect(slider).toHaveValue("0.8");
    fireEvent.change(slider, { target: { value: 0.4 } });
    expect(screen.getByLabelText("Strength of Portrait")).toHaveValue("0.4");
    await waitFor(() => expect(JSON.stringify({ ...localStorage })).toMatch(/loraStrengths[^}]*portrait[^}]*0\.4/));
  });

  it("holds Start and offers Install when the character's base model is not installed", async () => {
    models = [
      { id: "zimage-turbo", label: "Z-Image Turbo", name: "Z-Image Turbo", is_downloaded: true, availability: "ready" },
      { id: "flux-dev", label: "FLUX.1 Dev", name: "FLUX.1 Dev", is_downloaded: false, availability: "downloadable", size_gb: 34 },
    ];
    castInstall = { model: "flux-dev", message: "FLUX.1 Dev is not installed: 4 of its files are missing." };
    await act(async () => {
      render(<MemoryRouter><BatchImageGeneratorPage /></MemoryRouter>);
    });
    // Without a cast the installed pick needs nothing.
    expect(screen.queryByText(/which this character renders on, is not installed/)).toBeNull();
    await act(async () => { fireEvent.click(screen.getByText("pick cast")); });
    await waitFor(() => expect(screen.getAllByText(/FLUX\.1 Dev, which this character renders on, is not installed/).length).toBeGreaterThan(0));
    expect(screen.getAllByRole("button", { name: "Install" }).length).toBeGreaterThan(0);
  });

  it("asks nothing when the character's base model is installed", async () => {
    models = [{ id: "zimage-turbo", label: "Z-Image Turbo", name: "Z-Image Turbo", is_downloaded: true, availability: "ready" }];
    await act(async () => {
      render(<MemoryRouter><BatchImageGeneratorPage /></MemoryRouter>);
    });
    await act(async () => { fireEvent.click(screen.getByText("pick cast")); });
    await waitFor(() => expect(screen.getByText("Portrait")).toBeInTheDocument());
    expect(screen.queryByText(/is not installed/)).toBeNull();
  });
});
