import { describe, it, expect, vi, afterEach } from "vitest";
import { sendChatMessage } from "../chatService";

describe("sendChatMessage when the turn is stopped", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("does not send the message again", async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn(async () => {
      controller.abort();
      throw new DOMException("The operation was aborted.", "AbortError");
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      sendChatMessage("session-abort", "how is the index built?", null, null, null, controller.signal),
    ).rejects.toMatchObject({ name: "AbortError" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toMatch(/chat\/unified/);
  });

  it("reports a failed turn instead of asking a second, weaker route", async () => {
    const fetchMock = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(sendChatMessage("session-failed", "hello there", null, null, null, null)).rejects.toThrow();
    expect(fetchMock.mock.calls.map(([url]) => String(url))).toEqual([
      expect.stringMatching(/chat\/unified/),
    ]);
  });
});
