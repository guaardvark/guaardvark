import { describe, it, expect, beforeEach, vi } from "vitest";

const get = vi.fn();
const post = vi.fn();
vi.mock("axios", () => ({ default: { get: (...args) => get(...args), post: (...args) => post(...args) } }));

import { coverRecording } from "./coverRecordingService";

const cover = (extra = {}) => coverRecording({
  documentId: 12, stylePrompt: "death metal", lyrics: "[Verse]\nla", strength: 0.3, intervalMs: 0, ...extra,
});

beforeEach(() => {
  get.mockReset();
  post.mockReset();
});

describe("coverRecordingService", () => {
  it("asks ACE-Step 1.5 for a cover of the library recording", async () => {
    post.mockResolvedValue({ data: { job_id: "j1" } });
    get.mockResolvedValueOnce({ data: { status: "done", result: { document_id: 77 } } });
    expect(await cover()).toEqual({ document_id: 77 });
    expect(post).toHaveBeenCalledWith("/api/audio-foundry/generate/music", {
      model: "ace-step-1.5",
      cover_document_id: 12,
      cover_strength: 0.3,
      style_prompt: "death metal",
      lyrics: "[Verse]\nla",
      async: true,
    });
    expect(get).toHaveBeenCalledWith("/api/audio-foundry/jobs/j1");
  });

  it("returns a cover answered at once without polling", async () => {
    post.mockResolvedValue({ data: { document_id: 5, duration_s: 4.2 } });
    expect(await cover()).toEqual({ document_id: 5, duration_s: 4.2 });
    expect(get).not.toHaveBeenCalled();
  });

  it("passes on what a refused start said, and the model to install", async () => {
    post.mockRejectedValue({ response: { data: { error: "ACE-Step 1.5 is not installed", needs_install: "ace-step-1.5" } } });
    await expect(cover()).rejects.toMatchObject({ message: "ACE-Step 1.5 is not installed", needsInstall: "ace-step-1.5" });
  });

  it("words a failed job through its code when it said nothing", async () => {
    post.mockResolvedValue({ data: { job_id: "j1" } });
    get.mockResolvedValueOnce({ data: { status: "error" } });
    await expect(cover()).rejects.toMatchObject({ code: "failed" });
  });
});
