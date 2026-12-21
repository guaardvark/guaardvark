// Wheel zoom for the keyframe strip. A wheel turn over the strip makes the
// keyframes bigger or smaller (trackpad pinch arrives as ctrl+wheel and zooms
// faster per tick), and the keyframe under the pointer stays under it by
// moving the strip's scrollLeft. Shift+wheel and sideways trackpad swipes are
// left alone so they still scroll the strip. A turn the zoom cannot follow (it
// is at its smallest or largest, or the keyframes already fill the strip's
// height and the turn would make them bigger) is left to the browser too, so it
// scrolls the strip or the page instead of doing nothing. The zoom is kept
// between visits. Until the person zooms, the strip follows `fit(root)`, the
// zoom at which the take's keyframes fill the strip, so a short take does not
// sit small in an empty row.
//
// The listener is native and not passive: React's onWheel is passive, so its
// preventDefault would not stop the page or the browser zoom from reacting.

import { useEffect, useLayoutEffect, useRef, useState } from "react";

export const ZOOM_MIN = 0.5;
export const ZOOM_MAX = 3;
export const ZOOM_STORAGE_KEY = "longTake.stripZoom";
// Elements carrying this attribute are the keyframes the zoom anchors on.
export const ZOOM_ANCHOR_ATTR = "data-strip-card";

const clampZoom = (value) => Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, value));

// The zoom the person chose on an earlier visit, or null when they never zoomed.
function readZoom() {
  try {
    const stored = localStorage.getItem(ZOOM_STORAGE_KEY);
    const value = Number(stored);
    return stored != null && Number.isFinite(value) && value > 0 ? clampZoom(value) : null;
  } catch {
    return null;
  }
}

// The keyframe under clientX (or the nearest one) and where on it the pointer is.
function anchorAt(root, clientX) {
  let best = null;
  root.querySelectorAll(`[${ZOOM_ANCHOR_ATTR}]`).forEach((el) => {
    const rect = el.getBoundingClientRect();
    const distance = clientX < rect.left ? rect.left - clientX : clientX > rect.right ? clientX - rect.right : 0;
    if (!best || distance < best.distance) best = { el, rect, distance };
  });
  if (!best || !best.rect.width) return null;
  const fraction = Math.min(1, Math.max(0, (clientX - best.rect.left) / best.rect.width));
  return { el: best.el, fraction, clientX };
}

// Lines and pages (Firefox with some mice) as pixels, so every wheel zooms alike.
const pixels = (event, root) => event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? root.clientHeight || 400 : 1);

/** Returns [zoom, setZoom] and wires the wheel to the element in rootRef.
 * `fit(root)` gives the zoom that fills the strip; `fitKey` changes when what
 * it depends on (the keyframe count, the picture shape) changes. */
export default function useStripZoom(rootRef, fit, fitKey = "") {
  const chosen = useRef(readZoom());
  const [zoom, setZoom] = useState(() => chosen.current ?? 1);
  const zoomRef = useRef(zoom);
  const anchor = useRef(null);
  const fitRef = useRef(fit);
  fitRef.current = fit;

  useEffect(() => {
    zoomRef.current = zoom;
    if (chosen.current == null) return;
    try {
      localStorage.setItem(ZOOM_STORAGE_KEY, String(zoom));
    } catch {
      // Private windows may refuse storage; the zoom still works for this visit.
    }
  }, [zoom]);

  // Follow the strip's size until the person picks a zoom of their own.
  useLayoutEffect(() => {
    const root = rootRef.current;
    if (!root || chosen.current != null || !fitRef.current) return undefined;
    const follow = () => {
      if (chosen.current != null) return;
      const value = Number(fitRef.current(root));
      if (!Number.isFinite(value) || value <= 0) return;
      const next = clampZoom(value);
      if (Math.abs(next - zoomRef.current) < 0.005) return;
      zoomRef.current = next;
      setZoom(next);
    };
    follow();
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(follow);
    observer.observe(root);
    return () => observer.disconnect();
  }, [rootRef, fitKey]);

  useEffect(() => {
    const root = rootRef.current;
    if (!root) return undefined;
    const onWheel = (event) => {
      if (event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY) || !event.deltaY) return;
      const factor = Math.exp(-pixels(event, root) * (event.ctrlKey ? 0.01 : 0.0015));
      const next = clampZoom(zoomRef.current * factor);
      const overflows = root.scrollHeight > root.clientHeight + 1;
      // A pinch over the strip never zooms the whole browser page, even when the strip cannot follow it.
      if (event.ctrlKey) event.preventDefault();
      if (next === zoomRef.current || (next > zoomRef.current && overflows)) return;
      event.preventDefault();
      anchor.current = anchorAt(root, event.clientX);
      chosen.current = next;
      zoomRef.current = next;
      setZoom(next);
    };
    root.addEventListener("wheel", onWheel, { passive: false });
    return () => root.removeEventListener("wheel", onWheel);
  }, [rootRef]);

  // After the cards have their new size, scroll so the anchored point is back under the pointer.
  useLayoutEffect(() => {
    const held = anchor.current;
    anchor.current = null;
    const root = rootRef.current;
    if (!held || !root || !held.el.isConnected) return;
    const rect = held.el.getBoundingClientRect();
    root.scrollLeft += rect.left + held.fraction * rect.width - held.clientX;
  }, [zoom, rootRef]);

  const set = (value) => {
    const next = clampZoom(value);
    chosen.current = next;
    zoomRef.current = next;
    setZoom(next);
  };
  return [zoom, set];
}
