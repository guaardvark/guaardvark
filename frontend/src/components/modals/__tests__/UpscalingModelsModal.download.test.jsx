import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import axios from "axios";
import UpscalingModelsModal from "../UpscalingModelsModal";
import * as upscalingService from "../../../api/upscalingService";
import { POLL_MS, resetModelDownloads, useModelDownloadsStore } from "../../../stores/useModelDownloadsStore";

vi.mock("axios");
vi.mock("../../../api/upscalingService", () => ({
  getModels: vi.fn(),
  downloadModel: vi.fn(),
}));

const STATUS_URL = "/api/upscaling/models/download-status";

const models = {
  downloaded: [],
  available: [{ name: "RealESRGAN_x2plus", scale: 2, size_mb: 64 }],
};

let status;
const running = {
  is_downloading: true,
  current_model: "RealESRGAN_x2plus",
  status: "downloading",
  progress: 30,
  speed_mbps: 12,
  downloaded_mb: 19.2,
  total_mb: 64,
};

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  resetModelDownloads();
  sessionStorage.clear();
  status = { is_downloading: false, status: "idle", current_model: null };
  axios.get.mockReset();
  axios.get.mockImplementation(async (url) => {
    if (url === STATUS_URL) return { data: { success: true, data: status } };
    throw new Error(`no answer for ${url}`);
  });
  upscalingService.getModels.mockReset();
  upscalingService.getModels.mockResolvedValue({ success: true, data: models });
  upscalingService.downloadModel.mockReset();
});

afterEach(() => {
  resetModelDownloads();
  vi.useRealTimers();
});

const renderModal = (props = {}) =>
  render(<UpscalingModelsModal open onClose={vi.fn()} showMessage={vi.fn()} {...props} />);

describe("UpscalingModelsModal while a model downloads", () => {
  it("starts the install in the background and can be closed at once", async () => {
    upscalingService.downloadModel.mockResolvedValue({ success: true, data: { status: "started" } });
    const onClose = vi.fn();
    renderModal({ onClose });
    fireEvent.click(await screen.findByRole("button", { name: /Install/i }));
    await act(async () => {});

    expect(upscalingService.downloadModel).toHaveBeenCalledWith("RealESRGAN_x2plus");
    const st = useModelDownloadsStore.getState().statuses.upscale;
    expect(st.is_downloading).toBe(true);
    expect(st.current_model).toBe("RealESRGAN_x2plus");
    expect(screen.getByText(/Closing this window doesn't stop the download/)).toBeInTheDocument();

    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    const close = screen.getByRole("button", { name: "Close" });
    expect(close).toBeEnabled();
    fireEvent.click(close);
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("picks the progress back up when reopened", async () => {
    status = running;
    const view = renderModal();
    expect(await screen.findByText("30% — 12 MB/s")).toBeInTheDocument();
    expect(screen.getByText("19 / 64 MB")).toBeInTheDocument();
    view.rerender(<UpscalingModelsModal open={false} onClose={vi.fn()} showMessage={vi.fn()} />);

    status = { ...running, progress: 55, downloaded_mb: 35.2 };
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS);
    });
    view.rerender(<UpscalingModelsModal open onClose={vi.fn()} showMessage={vi.fn()} />);
    expect(await screen.findByText("55% — 12 MB/s")).toBeInTheDocument();
  });

  it("is followed to the end by the store after the dialog is gone", async () => {
    status = running;
    const notify = vi.fn();
    useModelDownloadsStore.getState().setNotifier(notify);
    const view = renderModal();
    expect(await screen.findByText("30% — 12 MB/s")).toBeInTheDocument();
    view.unmount();

    status = { ...running, is_downloading: false, status: "completed", progress: 100 };
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS);
    });
    expect(notify).toHaveBeenCalledWith("RealESRGAN_x2plus is installed.", "success");
    expect(useModelDownloadsStore.getState().versions.upscale).toBe(1);
  });
});
