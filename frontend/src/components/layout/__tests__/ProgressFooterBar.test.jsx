import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ThemeProvider, createTheme } from "@mui/material/styles";

const progress = { activeProcesses: new Map(), unifiedJobs: new Map(), connectionState: "connected" };
const listActiveJobs = vi.fn();
const status = { activeModel: null, chatContextUse: null };

vi.mock("../../../contexts/UnifiedProgressContext", () => ({
  useUnifiedProgress: () => progress,
}));
vi.mock("../../../api/jobsService", () => ({
  listActiveJobs: (...args) => listActiveJobs(...args),
}));
const stopPlugin = vi.fn();
vi.mock("../../../api/pluginsService", () => ({
  stopPlugin: (...args) => stopPlugin(...args),
}));
vi.mock("../TaskQueueIndicator", () => ({ default: () => null }));
vi.mock("../../../contexts/StatusContext", () => ({
  useStatus: () => ({ activeModel: status.activeModel, isLoadingModel: false, modelError: null }),
}));
vi.mock("../../../stores/useAppStore", () => ({
  useAppStore: (select) => select({ sidebarExpanded: false, navChrome: "software", chatContextUse: status.chatContextUse }),
}));

const { default: ProgressFooterBar } = await import("../ProgressFooterBar");
const { useModelDownloadsStore, resetModelDownloads } = await import("../../../stores/useModelDownloadsStore");

const renderBar = () =>
  render(
    <ThemeProvider theme={createTheme()}>
      <ProgressFooterBar />
    </ThemeProvider>,
  );

const waitingImage = {
  job_id: "ImageBatch_1",
  processType: "image_generation",
  status: "processing",
  progress: 0,
  message: "Queued behind Video Gen — needs ~11.7 GB, 2.6 GB free",
  timestamp: 200,
  additional_data: { batch_id: "ImageBatch_1", gpu_wait_reason: "Queued behind Video Gen — needs ~11.7 GB, 2.6 GB free" },
};
const videoBatch = {
  id: "video_gen:VideoBatch_1",
  kind: "video_gen",
  native_id: "VideoBatch_1",
  status: "running",
  progress: 5,
  _receivedAt: Date.now() + 60000,
  metadata: { batch_id: "VideoBatch_1", stage: "generate", current_item: "item-a", total_videos: 1 },
};
const denoising = {
  job_id: "item-a",
  processType: "video_render",
  status: "processing",
  progress: 40,
  message: "denoising 12/30",
  timestamp: 300,
  additional_data: { batch_id: "VideoBatch_1" },
};

describe("ProgressFooterBar", () => {
  beforeEach(() => {
    listActiveJobs.mockReset();
    listActiveJobs.mockResolvedValue({ jobs: [] });
    progress.activeProcesses = new Map();
    progress.unifiedJobs = new Map();
    resetModelDownloads();
  });

  it("shows only the status line with nothing in flight and seeds video batches on connect", async () => {
    renderBar();
    await act(async () => {});
    expect(screen.getByTestId("status-bar")).toHaveTextContent("Ready");
    expect(screen.queryByTestId("footer-jobs")).not.toBeInTheDocument();
    expect(listActiveJobs).toHaveBeenCalledWith({ kinds: ["video_gen"], limit: 50 });
  });

  it("shows how full the open chat's context is beside the model that answered it", async () => {
    status.activeModel = "gemma4:12b";
    status.chatContextUse = { model: "gemma4:12b", prompt_tokens: 4096, num_ctx: 65536 };
    const { unmount } = renderBar();
    await act(async () => {});
    expect(screen.getByTestId("context-use")).toHaveTextContent("4K of 64K context");
    unmount();

    status.chatContextUse = { ...status.chatContextUse, model: "another:model" };
    renderBar();
    await act(async () => {});
    expect(screen.queryByTestId("context-use")).not.toBeInTheDocument();
    status.activeModel = null;
    status.chatContextUse = null;
  });

  it("leads with the running video and shows the waiting image as a chip", async () => {
    progress.activeProcesses = new Map([[waitingImage.job_id, waitingImage], [denoising.job_id, denoising]]);
    progress.unifiedJobs = new Map([[videoBatch.id, videoBatch]]);
    renderBar();
    await act(async () => {});
    expect(screen.getByText("Video Gen: denoising 12/30")).toBeInTheDocument();
    expect(screen.getByText("40%")).toBeInTheDocument();
    expect(screen.getByText("Image: waiting for GPU")).toBeInTheDocument();
    expect(screen.queryByText(/Image Gen: Queued behind/)).not.toBeInTheDocument();
  });

  it("lists every job with its full wait reason on hover", async () => {
    progress.activeProcesses = new Map([[waitingImage.job_id, waitingImage], [denoising.job_id, denoising]]);
    progress.unifiedJobs = new Map([[videoBatch.id, videoBatch]]);
    renderBar();
    await act(async () => {});
    fireEvent.mouseEnter(screen.getByTestId("footer-jobs"));
    expect(await screen.findByText("Image Gen: Queued behind Video Gen — needs ~11.7 GB, 2.6 GB free")).toBeInTheDocument();
    expect(screen.getByText("Image Gen — waiting")).toBeInTheDocument();
  });

  it("offers to stop an idle service a RAM wait names, from the pinned list", async () => {
    stopPlugin.mockReset();
    stopPlugin.mockResolvedValue({ success: true });
    const reason = "Waiting for the system: system RAM too low (not VRAM). Idle services holding RAM: Audio Foundry (2.6 GB).";
    const ramWait = {
      ...waitingImage,
      message: reason,
      additional_data: {
        batch_id: "ImageBatch_1",
        gpu_wait_reason: reason,
        idle_services: [{ id: "audio_foundry", name: "Audio Foundry", rss_mb: 2662 }],
      },
    };
    progress.activeProcesses = new Map([[ramWait.job_id, ramWait]]);
    renderBar();
    await act(async () => {});
    fireEvent.click(screen.getByTestId("footer-jobs"));
    fireEvent.click(await screen.findByRole("button", { name: "Stop Audio Foundry (2.6 GB)" }));
    await waitFor(() => expect(stopPlugin).toHaveBeenCalledWith("audio_foundry"));
    expect(await screen.findByRole("button", { name: "Audio Foundry stopped" })).toBeDisabled();
  });

  it("a pinned list closes with its jobs and stays shut when the next job starts", async () => {
    const bar = () => (
      <ThemeProvider theme={createTheme()}>
        <ProgressFooterBar />
      </ThemeProvider>
    );
    progress.activeProcesses = new Map([[waitingImage.job_id, waitingImage]]);
    const view = render(bar());
    await act(async () => {});
    fireEvent.click(screen.getByTestId("footer-jobs"));
    expect(screen.getByText("Image Gen — waiting")).toBeInTheDocument();

    // The job ends; after the grace period the footer is gone.
    vi.useFakeTimers();
    try {
      progress.activeProcesses = new Map();
      view.rerender(bar());
      await act(async () => {
        vi.advanceTimersByTime(3100);
      });
    } finally {
      vi.useRealTimers();
    }
    expect(screen.queryByTestId("footer-jobs")).not.toBeInTheDocument();

    progress.activeProcesses = new Map([[denoising.job_id, { ...denoising, additional_data: {} }]]);
    view.rerender(bar());
    await act(async () => {});
    expect(screen.getByTestId("footer-jobs")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText(/denoising 12\/30 \(40%\)/)).not.toBeInTheDocument());

    fireEvent.click(screen.getByTestId("footer-jobs"));
    expect(await screen.findByText(/denoising 12\/30 \(40%\)/)).toBeInTheDocument();
  });

  it("shows a queued video batch's wait when it is the only job", async () => {
    progress.unifiedJobs = new Map([[videoBatch.id, {
      ...videoBatch,
      metadata: { ...videoBatch.metadata, stage: "gpu_wait", gpu_wait_reason: "Queued behind Image Gen — needs ~9.0 GB, 3.0 GB free" },
    }]]);
    renderBar();
    await act(async () => {});
    expect(screen.getByText("Video Gen: Queued behind Image Gen — needs ~9.0 GB, 3.0 GB free")).toBeInTheDocument();
  });

  it("shows a model download whose dialog was closed", async () => {
    useModelDownloadsStore.setState({
      statuses: {
        image: { is_downloading: true, current_model: "Tongyi-MAI/Z-Image-Turbo", status: "downloading", progress: 25, downloaded_gb: 7.65, total_gb: 30.6 },
        video: null,
        voice: null,
        audio: null,
      },
      names: { image: "Z-Image Turbo", video: null, voice: null, audio: null },
    });
    renderBar();
    await act(async () => {});
    expect(screen.getByText("Model download: Z-Image Turbo · 7.7 GB of 30.6 GB")).toBeInTheDocument();
    expect(screen.getByText("25%")).toBeInTheDocument();
  });
});
