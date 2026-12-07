import { describe, it, expect, beforeEach, vi } from "vitest";

const get = vi.fn();
const post = vi.fn();
vi.mock("axios", () => ({ default: { get: (...args) => get(...args), post: (...args) => post(...args) } }));

import { getSingSetting, setSingSetting, singInSavedVoice } from "./singInVoiceService";

const sing = (extra = {}) => singInSavedVoice({ documentId: 12, voiceId: "clone:mine.wav", intervalMs: 0, ...extra });

beforeEach(() => {
  get.mockReset();
  post.mockReset();
});

describe("singInVoiceService", () => {
  it("reads and writes the switch", async () => {
    get.mockResolvedValue({ data: { enabled: false } });
    post.mockResolvedValue({ data: { enabled: true } });
    expect(await getSingSetting()).toEqual({ enabled: false });
    expect(await setSingSetting(1)).toEqual({ enabled: true });
    expect(get).toHaveBeenCalledWith("/api/audio-foundry/sing/setting");
    expect(post).toHaveBeenCalledWith("/api/audio-foundry/sing/setting", { enabled: true });
  });

  it("starts a job, reports its progress and resolves with its result", async () => {
    post.mockResolvedValue({ data: { job_id: "j1" } });
    get
      .mockResolvedValueOnce({ data: { status: "running", progress: { current: 0, total: 0, stage: "" } } })
      .mockResolvedValueOnce({ data: { status: "running", progress: { current: 12, total: 100, stage: "convert" } } })
      .mockResolvedValueOnce({ data: { status: "done", progress: { current: 100, total: 100, stage: "done" }, result: { document_id: 77 } } });
    const seen = [];
    const result = await sing({ keepMelody: false, onProgress: (p) => seen.push(p) });
    expect(result).toEqual({ document_id: 77 });
    expect(post.mock.calls[0][0]).toBe("/api/audio-foundry/sing");
    expect(post.mock.calls[0][1]).toEqual({ document_id: 12, voice_id: "clone:mine.wav", keep_melody: false });
    expect(get).toHaveBeenCalledWith("/api/audio-foundry/jobs/j1");
    expect(seen).toEqual([
      { status: "running", stage: "", percent: null },
      { status: "running", stage: "convert", percent: 12 },
      { status: "done", stage: "done", percent: 100 },
    ]);
  });

  it("rejects with what the backend refused, naming a model to install", async () => {
    post.mockRejectedValue({ response: { status: 400, data: { error: "Hybrid Demucs is not installed.", needs_install: "hdemucs-high" } } });
    await expect(sing()).rejects.toMatchObject({ message: "Hybrid Demucs is not installed.", needsInstall: "hdemucs-high" });
    post.mockRejectedValue({ response: { status: 403, data: { error: "switched off", feature_disabled: true } } });
    await expect(sing()).rejects.toMatchObject({ message: "switched off", needsInstall: null });
    post.mockRejectedValue(new Error("Network Error"));
    await expect(sing()).rejects.toMatchObject({ code: "failed" });
  });

  it("rejects with the job's own error, and codes a lost or cancelled job", async () => {
    post.mockResolvedValue({ data: { job_id: "j1" } });
    get.mockResolvedValueOnce({ data: { status: "error", error: "RuntimeError: CUDA out of memory" } });
    await expect(sing()).rejects.toMatchObject({ message: "RuntimeError: CUDA out of memory" });
    get.mockRejectedValueOnce({ response: { status: 404 } });
    await expect(sing()).rejects.toMatchObject({ code: "job_lost" });
    get.mockResolvedValueOnce({ data: { status: "cancelled" } });
    await expect(sing()).rejects.toMatchObject({ code: "cancelled" });
  });

  it("cancels the job when the caller aborts", async () => {
    const controller = new AbortController();
    post.mockImplementation(async (url) => {
      if (url.endsWith("/sing")) {
        controller.abort();
        return { data: { job_id: "j1" } };
      }
      return { data: {} };
    });
    await expect(sing({ signal: controller.signal })).rejects.toMatchObject({ code: "cancelled" });
    expect(post).toHaveBeenLastCalledWith("/api/audio-foundry/jobs/j1/cancel");
    expect(get).not.toHaveBeenCalled();
  });

  it("stops watching without cancelling when the caller leaves", async () => {
    const leave = new AbortController();
    post.mockImplementation(async () => {
      leave.abort();
      return { data: { job_id: "j1" } };
    });
    await expect(sing({ leaveSignal: leave.signal })).rejects.toMatchObject({ code: "left" });
    expect(post).toHaveBeenCalledTimes(1);
    expect(get).not.toHaveBeenCalled();
  });
});
