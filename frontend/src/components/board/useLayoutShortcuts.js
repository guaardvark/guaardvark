// Keyboard shortcuts for a card page's layouts: Alt+Shift+1 to 9 switch to the
// page's first nine layouts, in the order its Layout menu lists them. Plain
// Alt+number is taken by the browser (tab switching on Linux and Windows).

import { useEffect, useRef } from "react";

const IS_MAC = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform || "");

/** How the shortcut for the layout at `index` (0-based) is written, or null past the ninth. */
export function layoutShortcutLabel(index) {
  if (index < 0 || index > 8) return null;
  return IS_MAC ? `⌥⇧${index + 1}` : `Alt+Shift+${index + 1}`;
}

/** The layout number (1-9) a key press asks for, or 0. Typing in a field never counts. */
export function layoutShortcutNumber(event) {
  if (!event.altKey || !event.shiftKey || event.ctrlKey || event.metaKey) return 0;
  // The physical key: with Shift (and Option on a Mac) held, `key` is a symbol.
  const match = /^Digit([1-9])$/.exec(event.code || "");
  if (!match) return 0;
  const target = event.target;
  if (target?.closest?.('input, textarea, select, [contenteditable=""], [contenteditable="true"]')) return 0;
  return Number(match[1]);
}

/**
 * Switch layouts from the keyboard while the page is shown.
 * @param {Array<function>} apply  the page's layouts as functions that put each in place, in menu order
 */
export function useLayoutShortcuts(apply) {
  const applyRef = useRef(apply);
  applyRef.current = apply;
  useEffect(() => {
    const onKey = (event) => {
      const n = layoutShortcutNumber(event);
      const run = n && applyRef.current[n - 1];
      if (!run) return;
      event.preventDefault();
      run();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
