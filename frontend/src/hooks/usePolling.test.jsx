import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, act } from "@testing-library/react";
import usePolling from "./usePolling";

const setHidden = (value) => {
  Object.defineProperty(document, "hidden", { configurable: true, get: () => value });
  document.dispatchEvent(new Event("visibilitychange"));
};

describe("usePolling", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    setHidden(false);
  });
  afterEach(() => {
    vi.useRealTimers();
    setHidden(false);
  });

  it("calls at once, then interval after each call has finished", async () => {
    const fn = vi.fn().mockResolvedValue(undefined);
    renderHook(() => usePolling(fn, { intervalMs: 2000 }));
    await act(async () => {});
    expect(fn).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(1999); });
    expect(fn).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("never overlaps a slow call", async () => {
    let finish;
    const fn = vi.fn(() => new Promise((resolve) => { finish = resolve; }));
    renderHook(() => usePolling(fn, { intervalMs: 500 }));
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(fn).toHaveBeenCalledTimes(1);
    await act(async () => { finish(); });
    await act(async () => { await vi.advanceTimersByTimeAsync(500); });
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("stops while the tab is hidden and asks again when it is shown", async () => {
    const fn = vi.fn().mockResolvedValue(undefined);
    renderHook(() => usePolling(fn, { intervalMs: 1000 }));
    await act(async () => {});
    act(() => setHidden(true));
    await act(async () => { await vi.advanceTimersByTimeAsync(10000); });
    expect(fn).toHaveBeenCalledTimes(1);
    await act(async () => { setHidden(false); });
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("does nothing when disabled and stops on unmount", async () => {
    const fn = vi.fn().mockResolvedValue(undefined);
    const { rerender, unmount } = renderHook(({ on }) => usePolling(fn, { intervalMs: 1000, enabled: on }), {
      initialProps: { on: false },
    });
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(fn).not.toHaveBeenCalled();
    rerender({ on: true });
    await act(async () => {});
    expect(fn).toHaveBeenCalledTimes(1);
    unmount();
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(fn).toHaveBeenCalledTimes(1);
  });
});
