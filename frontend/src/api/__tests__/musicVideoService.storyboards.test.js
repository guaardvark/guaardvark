import { describe, it, expect, beforeEach, vi } from "vitest";

const get = vi.fn();
vi.mock("axios", () => ({ default: { get: (...args) => get(...args), post: vi.fn() } }));

import { pollMusicVideoStoryboards } from "../musicVideoService";

beforeEach(() => get.mockReset());

describe("pollMusicVideoStoryboards", () => {
  it("resolves with the video once its storyboards are done", async () => {
    get
      .mockResolvedValueOnce({ data: { id: 4, storyboard_generating: true } })
      .mockResolvedValueOnce({ data: { id: 4, storyboard_generating: false } });
    await expect(pollMusicVideoStoryboards(4, { intervalMs: 0 })).resolves.toMatchObject({ id: 4 });
  });

  it("stops waiting when its signal is aborted", async () => {
    const controller = new AbortController();
    get.mockImplementation(async () => {
      controller.abort();
      return { data: { id: 4, storyboard_generating: true } };
    });
    await expect(pollMusicVideoStoryboards(4, { intervalMs: 0, signal: controller.signal })).rejects.toMatchObject({ name: "AbortError" });
    expect(get).toHaveBeenCalledTimes(1);
  });
});
