import { describe, it, expect, vi, afterEach } from "vitest";
import { sendChatMessage } from "../chatService";

describe("sendChatMessage when the turn is stopped", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("does not send the message again to the basic chat route", async () => {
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
    expect(fetchMock.mock.calls[0][0]).toMatch(/enhanced-chat/);
  });

  it("still falls back when the enhanced route fails on its own", async () => {
    const fetchMock = vi.fn(async (url) => {
      if (String(url).includes("enhanced-chat")) throw new TypeError("Failed to fetch");
      return { ok: false, status: 503, statusText: "Service Unavailable" };
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(sendChatMessage("session-fallback", "hello there", null, null, null, null)).rejects.toThrow();
    expect(fetchMock.mock.calls.map(([url]) => String(url))).toEqual([
      expect.stringMatching(/enhanced-chat/),
      expect.stringMatching(/simple-chat/),
    ]);
  });
});
