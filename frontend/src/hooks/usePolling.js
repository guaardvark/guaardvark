import { useEffect, useRef } from "react";

/**
 * Call `fn` now and then again `intervalMs` after each call has finished.
 *
 * Unlike setInterval, a slow answer is never overlapped by the next request,
 * and a tab nobody is looking at stops asking until it is shown again (then
 * it asks at once). `fn` may be async; its errors are the caller's to handle.
 *
 * @param {() => (void|Promise<void>)} fn
 * @param {{ intervalMs: number, enabled?: boolean, pauseWhenHidden?: boolean }} options
 */
export default function usePolling(fn, { intervalMs, enabled = true, pauseWhenHidden = true }) {
  const fnRef = useRef(fn);
  useEffect(() => {
    fnRef.current = fn;
  }, [fn]);

  useEffect(() => {
    if (!enabled) return undefined;
    let stopped = false;
    let running = false;
    let timer = null;
    const hidden = () => pauseWhenHidden && typeof document !== "undefined" && document.hidden;

    const tick = async () => {
      timer = null;
      if (stopped || running || hidden()) return;
      running = true;
      try {
        await fnRef.current();
      } catch {
        // The caller reports its own errors; polling carries on.
      } finally {
        running = false;
      }
      if (!stopped && !hidden()) timer = setTimeout(tick, intervalMs);
    };

    const onVisibility = () => {
      if (!document.hidden && !stopped && !running && timer === null) tick();
    };

    tick();
    if (pauseWhenHidden) document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stopped = true;
      if (timer !== null) clearTimeout(timer);
      if (pauseWhenHidden) document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [enabled, intervalMs, pauseWhenHidden]);
}
