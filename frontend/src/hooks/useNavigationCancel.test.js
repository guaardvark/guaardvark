import { describe, it, expect, vi, beforeAll, afterAll } from "vitest";

// The patch wraps whatever window.fetch is when it is installed, so a stub that
// never settles stands in for the network and keeps every request in flight.
const seenSignals = [];
const originalFetch = window.fetch;

let patchFetch;
let cancelAllPendingRequests;
let getPendingRequestCount;

beforeAll(async () => {
  window.fetch = vi.fn((_input, init = {}) => {
    seenSignals.push(init.signal);
    return new Promise(() => {});
  });
  ({ patchFetch, cancelAllPendingRequests, getPendingRequestCount } = await import("./useNavigationCancel"));
  patchFetch();
});

afterAll(() => {
  window.fetch = originalFetch;
});

describe("useNavigationCancel", () => {
  it("aborts a stale GET on navigation but never a write", () => {
    vi.useFakeTimers();
    try {
      vi.setSystemTime(new Date("2026-01-01T00:00:00Z"));
      window.fetch("/api/projects");
      window.fetch("/api/projects", { method: "POST", body: "{}" });
      window.fetch("/api/files/document/7", { method: "delete" });
      window.fetch(new Request("http://localhost/api/projects/3", { method: "PUT" }));

      const [getSignal, postSignal, deleteSignal, putSignal] = seenSignals;
      expect(getSignal).toBeDefined();
      expect(getSignal.aborted).toBe(false);
      // Writes go out untouched: no signal added, nothing tracked.
      expect(postSignal).toBeUndefined();
      expect(deleteSignal).toBeUndefined();
      expect(putSignal).toBeUndefined();
      expect(getPendingRequestCount()).toBe(1);

      vi.setSystemTime(new Date("2026-01-01T00:00:01Z"));
      cancelAllPendingRequests();
      expect(getSignal.aborted).toBe(true);
      expect(getPendingRequestCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it("leaves exempt GETs alone", () => {
    const before = getPendingRequestCount();
    window.fetch("/api/health/db");
    expect(getPendingRequestCount()).toBe(before);
  });
});
