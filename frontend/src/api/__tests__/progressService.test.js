import { describe, it, expect, vi, afterEach } from "vitest";
import { getProgressJobs } from "../progressService";

describe("getProgressJobs", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("rejects when the job list cannot be read, instead of answering healthy", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    await expect(getProgressJobs()).rejects.toThrow("Failed to fetch");
  });
});
