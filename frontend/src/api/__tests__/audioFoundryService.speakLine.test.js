import { describe, it, expect, beforeEach, vi } from "vitest";

const get = vi.fn();
const post = vi.fn();
vi.mock("axios", () => ({ default: { get: (...args) => get(...args), post: (...args) => post(...args) } }));

import { speakLineInSavedVoice } from "../audioFoundryService";

beforeEach(() => {
  get.mockReset();
  post.mockReset();
});

describe("speakLineInSavedVoice when the dialog closes while the job starts", () => {
  it("cancels the job the server queued, by its id", async () => {
    const controller = new AbortController();
    post.mockImplementation(async (url) => {
      if (url.endsWith("/generate/voice")) {
        controller.abort();
        return { data: { job_id: "speak-7" } };
      }
      return { data: {} };
    });
    await expect(
      speakLineInSavedVoice({ text: "Good evening.", voiceId: "clone:me.wav", signal: controller.signal, intervalMs: 0 }),
    ).rejects.toMatchObject({ code: "cancelled" });
    expect(post).toHaveBeenCalledWith("/api/audio-foundry/jobs/speak-7/cancel");
    // The start request itself is not abandoned mid-flight.
    expect(post.mock.calls[0]).toHaveLength(2);
    expect(get).not.toHaveBeenCalled();
  });

  it("starts nothing when already closed", async () => {
    const controller = new AbortController();
    controller.abort();
    await expect(
      speakLineInSavedVoice({ text: "Good evening.", voiceId: "clone:me.wav", signal: controller.signal }),
    ).rejects.toMatchObject({ code: "cancelled" });
    expect(post).not.toHaveBeenCalled();
  });
});
