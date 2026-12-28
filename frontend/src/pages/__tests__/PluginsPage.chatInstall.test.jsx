import React from "react";
import { beforeEach, describe, it, expect, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";

const shared = vi.hoisted(() => ({ vram: null }));

vi.mock("../../api/pluginsService", () => ({
  listPlugins: vi.fn(async () => ({
    success: true,
    data: { plugins: [{ id: "ollama", name: "Ollama", status: "running", enabled: true, vram_estimate_mb: 8000, config: {} }] },
  })),
  pluginGateRefusal: vi.fn(() => null),
  startPlugin: vi.fn(), stopPlugin: vi.fn(), enablePlugin: vi.fn(), disablePlugin: vi.fn(), refreshPlugins: vi.fn(),
  updatePluginConfig: vi.fn(), getPluginLogs: vi.fn(async () => ({ success: true, data: { logs: "" } })),
  startVisionCamera: vi.fn(), stopVisionCamera: vi.fn(), getVisionCameraStatus: vi.fn(async () => ({ active: false })),
  checkComfyUpdate: vi.fn(async () => ({})), startComfyUpdate: vi.fn(),
  getComfyUpdateStatus: vi.fn(async () => ({ state: "idle", log_tail: [] })),
  restoreComfyPrevious: vi.fn(), repairComfyUpdate: vi.fn(), installComfy: vi.fn(),
}));
vi.mock("../../api/gpuService", () => ({ getGpuStatus: vi.fn(async () => ({ success: true, data: { vram: shared.vram }, vram: shared.vram })) }));
vi.mock("../../api/extensionsService", () => ({ getExtensionsCatalog: vi.fn(async () => []) }));
vi.mock("../../api/sharedSocket", () => ({ openSocket: () => ({ on: vi.fn(), off: vi.fn(), emit: vi.fn(), disconnect: vi.fn() }) }));
vi.mock("../../components/common/SnackbarProvider", () => ({ useSnackbar: () => ({ showMessage: vi.fn() }) }));
vi.mock("../../components/settings/OllamaLifecycleSection", () => ({ default: () => null }));
vi.mock("../../components/settings/ComfyUILifecycleSection", () => ({ default: () => null }));
vi.mock("../../components/layout/PageLayout", () => ({ default: ({ children }) => <div>{children}</div> }));
vi.mock("../../components/board", () => ({
  CardWorkspace: ({ cards }) => (
    <div>{cards.map((c) => <section key={c.id} data-testid={`card-${c.id}`} data-x={c.layout.x} data-y={c.layout.y}>{c.body}</section>)}</div>
  ),
}));

import PluginsPage from "../PluginsPage";
import { useAppStore } from "../../stores/useAppStore";

const open = async (profile, vram = null) => {
  shared.vram = vram;
  useAppStore.setState({ profile });
  render(<PluginsPage />);
  await waitFor(() => expect(screen.getByTestId("card-plugin-ollama")).toBeInTheDocument());
};

describe("Plugins page without the studio", () => {
  beforeEach(() => useAppStore.setState({ profile: null }));

  it("has no graphics memory card or estimate on a computer without a card", async () => {
    await open({ studio: false });
    expect(screen.queryByTestId("card-vram")).not.toBeInTheDocument();
    expect(screen.queryByText(/7\.8 GB/)).not.toBeInTheDocument();
    expect(screen.getByTestId("card-plugin-ollama")).toHaveAttribute("data-x", "0");
  });

  it("keeps both on a full install", async () => {
    await open({});
    expect(screen.getByTestId("card-vram")).toBeInTheDocument();
    expect(screen.getByText(/7\.8 GB/)).toBeInTheDocument();
  });
});
