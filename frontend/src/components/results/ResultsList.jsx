// The scrolling part of a Results card: the list scrolls inside the card while
// the sections and controls above it stay put. The list reloads itself as jobs
// finish, so it keeps the row a person is looking at in place when rows are
// added above it, and draws more as the end of the list comes into view.

import React, { useCallback, useEffect, useLayoutEffect, useRef } from "react";
import { Box, Button } from "@mui/material";

/** Put this attribute, with a stable id, on every row's outer element. */
export const RESULTS_KEY_ATTR = "data-results-key";

/**
 * For a section above the list that can grow (an open batch): it takes at most
 * half the card, so the list keeps the rest and the card itself never scrolls.
 * Put the heading first, then the rest in a box with `aboveListBodySx`.
 */
export const aboveListSectionSx = {
  display: "flex",
  flexDirection: "column",
  flex: "0 1 auto",
  minHeight: 0,
  maxHeight: "50%",
  overflow: "hidden",
};
/** The part of a capped section under its heading; it scrolls on its own. */
export const aboveListBodySx = { flex: "0 1 auto", minHeight: 0, overflowY: "auto", overflowX: "hidden" };

// How far ahead of the end the next page is asked for.
const LOAD_AHEAD = "0px 0px 400px 0px";

/** The first row whose bottom is below the top of the scroll area, and how far down it starts. */
function visibleAnchor(scroller) {
  if (scroller.scrollTop <= 0) return null;
  const top = scroller.getBoundingClientRect().top;
  for (const row of scroller.querySelectorAll(`[${RESULTS_KEY_ATTR}]`)) {
    const rect = row.getBoundingClientRect();
    if (rect.bottom > top) return { key: row.getAttribute(RESULTS_KEY_ATTR), offset: rect.top - top };
  }
  return null;
}

function findRow(scroller, key) {
  for (const row of scroller.querySelectorAll(`[${RESULTS_KEY_ATTR}]`)) {
    if (row.getAttribute(RESULTS_KEY_ATTR) === key) return row;
  }
  return null;
}

/**
 * @param {object} props
 * @param {React.ReactNode} props.children  the rows; each row's outer element carries RESULTS_KEY_ATTR
 * @param {boolean} [props.hasMore]         more rows wait behind the end of the list
 * @param {() => void} [props.onLoadMore]   shows the next page
 * @param {number} [props.itemCount]        rows drawn now; a new page re-arms the end watch
 * @param {string} [props.moreLabel]        the button text where the browser cannot watch the end
 * @param {object} [props.sx]
 */
export default function ResultsList({ children, hasMore = false, onLoadMore, itemCount = 0, moreLabel, sx, ...rest }) {
  const scrollerRef = useRef(null);
  const endRef = useRef(null);
  const anchorRef = useRef(null);
  const onLoadMoreRef = useRef(onLoadMore);
  onLoadMoreRef.current = onLoadMore;
  const canWatchEnd = typeof IntersectionObserver !== "undefined";

  const recordAnchor = useCallback(() => {
    if (scrollerRef.current) anchorRef.current = visibleAnchor(scrollerRef.current);
  }, []);

  // After every update: if the row that was at the top of the view moved (rows
  // were added or removed above it), scroll by the same distance so it stays.
  // At the very top nothing is held, so new rows show as they arrive.
  useLayoutEffect(() => {
    const scroller = scrollerRef.current;
    const anchor = anchorRef.current;
    if (scroller && anchor) {
      const row = findRow(scroller, anchor.key);
      if (row) {
        const moved = row.getBoundingClientRect().top - scroller.getBoundingClientRect().top - anchor.offset;
        if (moved) scroller.scrollTop += moved;
      }
    }
    recordAnchor();
  });

  // Re-made for each page, so an end that is still in view asks again.
  useEffect(() => {
    const end = endRef.current;
    if (!hasMore || !canWatchEnd || !end) return undefined;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) onLoadMoreRef.current?.();
      },
      { root: scrollerRef.current, rootMargin: LOAD_AHEAD },
    );
    observer.observe(end);
    return () => observer.disconnect();
  }, [hasMore, canWatchEnd, itemCount]);

  return (
    <Box
      ref={scrollerRef}
      onScroll={recordAnchor}
      data-testid="results-list"
      {...rest}
      sx={{
        flex: 1,
        minHeight: 0,
        overflowY: "auto",
        overflowX: "hidden",
        // The browser's own anchoring would add to the correction above.
        overflowAnchor: "none",
        position: "relative",
        ...sx,
      }}
    >
      {children}
      {hasMore && canWatchEnd && <div ref={endRef} aria-hidden="true" style={{ height: 1 }} />}
      {hasMore && !canWatchEnd && (
        <Box sx={{ textAlign: "center", mt: 1.5 }}>
          <Button size="small" onClick={() => onLoadMore?.()}>
            {moreLabel}
          </Button>
        </Box>
      )}
    </Box>
  );
}
