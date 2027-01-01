// The board every card page is drawn on: a free-placement grid where cards are
// dragged by their bar, resized from any edge and minimize to their bar. The
// grid runs on past the right edge of the window (`reach` window widths more),
// so a card can be slid partly or wholly off to the right and the board scrolls
// sideways to it; nothing pulls it back. On a
// board of loose items (Notes) they overlap and stack by last touch; a page of
// cards passes `overlap={false}` and its cards move clear of the one just placed. The page owns which cards exist, what they show and
// where the layout is saved; the board owns how they behave.

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import PropTypes from "prop-types";
import { Box, useTheme } from "@mui/material";
import FreeGrid from "./FreeGrid";
import { CARD_BAR_PX, barRows, gridLayout, resolveOverlaps } from "./boardGeometry";

/** Window widths the grid extends past the right edge by default. */
export const DEFAULT_REACH = 1;

// On the board while a card is being dragged or resized.
const GESTURE_CLASS = "card-board-gesture";

/** Never starts a drag, whatever the card puts in its bar. */
export const DRAG_CANCEL = "button, input, textarea, select, option, .non-draggable";

/**
 * Spacing for a workspace whose cards tile edge to edge (Code Editor, Video
 * Editor) instead of floating apart: near-zero gaps, and a bar slot that holds
 * the whole card frame's title bar.
 */
export const TILED = { marginScale: 1 / 20, paddingScale: 1 / 10, barPx: CARD_BAR_PX + 8 };

/**
 * @param {React.RefObject} containerRef  from useBoardWidth (not used with fitWidth)
 * @param {number} width  board width in px; with fitWidth, the width until the board has measured itself
 * @param {boolean} fitWidth  measure the board's own container and follow it
 * @param {object} spacing  {marginScale, paddingScale, barPx} over the grid's defaults, e.g. TILED;
 *   `marginY` (px) sets the gap between rows apart from the one between columns
 * @param {number} maxRows  cards cannot be dragged or resized below this row
 * @param {boolean} overlap  cards may cover each other. When false a stored layout is shown with its
 *   overlaps resolved, and a card dropped or resized onto others stays there while they move clear;
 *   onDragStop and onResizeStop are then given the layout after that.
 * @param {object} grid   LayoutContext gridSettings
 * @param {Array} layout  stored layout of the cards to show, in stacking order (later draws over earlier)
 * @param {Record<string, boolean>} minimized  cards showing only their bar
 * @param {object} stacking  from useCardStacking
 * @param {boolean} locked   no dragging or resizing (a derived view)
 * @param {string} dragHandle  selector of the bar a card is dragged by
 * @param {string} dragCancel  selector of what never starts a drag
 * @param {function} onDragStart  (cardId)
 * @param {function} onDragStop   (reportedLayout)
 * @param {function} onResizeStop (reportedLayout)
 * @param {function} cardProps  (cardId) => extra props for the card's cell
 * @param {function} renderCard (layoutItem, isMinimized) => node
 * @param {*} gridKey  changes to remount the grid, so a preset's positions apply
 * @param {number} reach  window widths of grid past the right edge, at the same column width; 0 keeps cards inside
 */
const CardBoard = ({
  containerRef,
  width,
  grid,
  layout,
  minimized,
  stacking,
  locked = false,
  dragHandle,
  dragCancel = DRAG_CANCEL,
  onDragStart,
  onDragStop,
  onResizeStop,
  cardProps,
  renderCard,
  gridKey,
  fitWidth = false,
  spacing,
  maxRows,
  overlap = true,
  reach = DEFAULT_REACH,
}) => {
  const theme = useTheme();
  const { COLS_COUNT, ROW_HEIGHT_PX, CARD_MARGIN_PX, CONTAINER_PADDING_PX } = grid;

  const margin = CARD_MARGIN_PX * (spacing?.marginScale ?? 1);
  const marginY = spacing?.marginY ?? margin;
  const padding = CONTAINER_PADDING_PX * (spacing?.paddingScale ?? 1);

  // fitWidth: follow the container, whenever it is mounted and however it is resized.
  const [node, setNode] = useState(null);
  const [measured, setMeasured] = useState(0);
  const attach = useCallback((el) => setNode(el), []);
  useEffect(() => {
    if (!fitWidth || !node) return undefined;
    const measure = () => {
      if (node.clientWidth > 0) setMeasured(node.clientWidth);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [fitWidth, node]);
  const boardWidth = fitWidth && measured > 0 ? measured : width;
  // The grid past the window: more columns at the same column width, so cards
  // on screen keep their size and place. The board scrolls sideways to them.
  const colPx = (boardWidth - margin * (COLS_COUNT - 1) - 2 * padding) / COLS_COUNT;
  const cols = COLS_COUNT + Math.max(0, Math.round(COLS_COUNT * reach));
  const gridWidth = cols === COLS_COUNT ? boardWidth : colPx * cols + margin * (cols - 1) + 2 * padding;

  // While a card is dragged or resized the pointer crosses other cards; without
  // this the browser reads the press-and-move as selecting their text.
  const boxRef = useRef(null);
  const setBox = useCallback(
    (el) => {
      boxRef.current = el;
      if (fitWidth) attach(el);
      else if (typeof containerRef === "function") containerRef(el);
      else if (containerRef) containerRef.current = el;
    },
    [fitWidth, attach, containerRef],
  );
  const endGesture = useCallback(() => {
    boxRef.current?.classList.remove(GESTURE_CLASS);
    window.removeEventListener("mouseup", endGesture);
  }, []);
  const beginGesture = useCallback(() => {
    window.getSelection()?.removeAllRanges();
    boxRef.current?.classList.add(GESTURE_CLASS);
    // The grid's own stop callback is not reached if the press ends off the page's grid.
    window.addEventListener("mouseup", endGesture);
  }, [endGesture]);
  useEffect(() => endGesture, [endGesture]);

  // While a card is dragged near an edge the grid scrolls whatever scrolls
  // there, which would slide every other card away as one is put down by the
  // right edge. It picks those scrollers as the press lands and has no setting
  // for it, so the board is not one until the next frame; nothing is painted in
  // between. The padding keeps the height a visible scrollbar takes.
  const holdSideScroll = useCallback(() => {
    const el = boxRef.current;
    if (!el || el.style.overflowX) return;
    const bar = el.offsetHeight - el.clientHeight;
    el.style.overflowX = "hidden";
    if (bar > 0) el.style.paddingBottom = `${bar}px`;
    requestAnimationFrame(() => {
      el.style.overflowX = "";
      el.style.paddingBottom = "";
    });
  }, []);

  // An edge-to-edge board can still show a strip of page round each card
  // (the theme's choice); it pads inside the cell, so the grid is unchanged
  // apart from a minimized card's slot, which also holds the strip.
  const cardInset = spacing === TILED ? theme.board?.cardInset ?? 0 : 0;
  const rows = barRows(ROW_HEIGHT_PX, marginY, (spacing?.barPx ?? CARD_BAR_PX) + 2 * cardInset);
  const shown = useMemo(() => {
    const drawn = gridLayout(layout, minimized, rows);
    return overlap ? drawn : resolveOverlaps(drawn, cols);
  }, [layout, minimized, rows, overlap, cols]);

  // What the grid reports after a gesture, with the cards under the one just
  // placed moved clear of it. The grid itself lets a card pass over others.
  const placed = (reported, item) => (overlap ? reported : resolveOverlaps(reported, cols, item?.i));

  // The grid resets its items' inline styles; put the stacking order back.
  useEffect(() => {
    stacking.lift?.(shown.filter((item) => minimized?.[item.i]).map((item) => item.i));
    stacking.reapply();
  });

  return (
    <Box
      ref={setBox}
      onMouseDownCapture={holdSideScroll}
      onTouchStartCapture={holdSideScroll}
      sx={{
        width: "100%",
        // A card slid past the window's right edge is reached by scrolling the board.
        overflowX: cols > COLS_COUNT ? "auto" : undefined,
        overflowY: "hidden",
        // Card z-indexes are ordered among themselves only; page chrome and
        // floating tips stay above every card however often cards are raised.
        isolation: "isolate",
        [`&.${GESTURE_CLASS}, &.${GESTURE_CLASS} *`]: { userSelect: "none !important" },
        // The grid's stylesheet makes pictures ignore the mouse. Cards here are
        // dragged by their header, so a picture inside one can be clicked.
        "& .react-grid-item img": { pointerEvents: "auto" },
        "& .react-grid-item": {
          transition: "transform 0.2s ease-out !important",
          // What a card raises inside itself stays inside it.
          isolation: "isolate",
          ...(cardInset > 0 && { padding: `${cardInset}px`, boxSizing: "border-box" }),
          "&.react-draggable-dragging": {
            transition: "none !important",
            opacity: 0.9,
            // Outline the card, not its grid cell, so a minimized bar does not
            // drag a full-card frame.
            "& > div": {
              outline: `2px solid ${theme.palette.primary.main}`,
              borderRadius: "4px",
            },
          },
        },
      }}
    >
      <FreeGrid
        key={gridKey}
        className="layout"
        layout={shown}
        style={{ transition: "all 0.2s ease-out" }}
        cols={cols}
        rowHeight={ROW_HEIGHT_PX}
        width={gridWidth}
        containerPadding={[padding, padding]}
        margin={[margin, marginY]}
        maxRows={maxRows}
        draggable={!locked}
        resizable={!locked}
        dragHandle={dragHandle}
        dragCancel={dragCancel}
        onDragStart={(_layout, item) => {
          beginGesture();
          stacking.raise(item.i);
          onDragStart?.(item.i);
        }}
        onDragStop={(reported, _before, item) => {
          endGesture();
          onDragStop?.(placed(reported, item));
        }}
        onResizeStart={(_layout, item) => {
          beginGesture();
          stacking.raise(item.i);
        }}
        onResizeStop={(reported, _before, item) => {
          endGesture();
          onResizeStop?.(placed(reported, item));
        }}
      >
        {shown.map((item) => {
          const cardId = item.i;
          const isMinimized = Boolean(minimized?.[cardId]);
          return (
            <div
              key={cardId}
              data-card-id={cardId}
              style={{
                transition: "transform 0.2s ease-out, box-shadow 0.2s ease-out, rotate 0.15s ease-out, scale 0.15s ease-out",
                height: isMinimized ? "auto" : "100%",
                maxHeight: "100%",
                overflow: "hidden",
              }}
              {...(cardProps ? cardProps(cardId) : null)}
              // Capture phase, and not onMouseDown/onMouseUp: the grid's drag
              // wrapper replaces those two on this element, and a control
              // inside the card may stop the event before it bubbles here.
              onPointerDownCapture={() => stacking.raise(cardId)}
              onFocusCapture={() => stacking.raise(cardId)}
              onPointerUpCapture={stacking.reapply}
            >
              {renderCard(item, isMinimized)}
            </div>
          );
        })}
      </FreeGrid>
    </Box>
  );
};

CardBoard.propTypes = {
  containerRef: PropTypes.oneOfType([PropTypes.object, PropTypes.func]),
  width: PropTypes.number.isRequired,
  grid: PropTypes.object.isRequired,
  layout: PropTypes.array.isRequired,
  minimized: PropTypes.object,
  stacking: PropTypes.object.isRequired,
  locked: PropTypes.bool,
  dragHandle: PropTypes.string.isRequired,
  dragCancel: PropTypes.string,
  onDragStart: PropTypes.func,
  onDragStop: PropTypes.func,
  onResizeStop: PropTypes.func,
  cardProps: PropTypes.func,
  renderCard: PropTypes.func.isRequired,
  gridKey: PropTypes.oneOfType([PropTypes.string, PropTypes.number]),
  fitWidth: PropTypes.bool,
  spacing: PropTypes.object,
  maxRows: PropTypes.number,
  overlap: PropTypes.bool,
  reach: PropTypes.number,
};

export default CardBoard;
