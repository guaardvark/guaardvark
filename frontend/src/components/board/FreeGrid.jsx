// react-grid-layout set up the one way this app uses it: items stay exactly
// where they are put, may cover each other, and are drawn at pixel positions.
// The card boards, the folder windows and the folder icons all render through
// this, so the library's options are named in one place.

import React, { useMemo } from "react";
import PropTypes from "prop-types";
import { GridLayout, getCompactor } from "react-grid-layout";
import { absoluteStrategy } from "react-grid-layout/core";
import "react-grid-layout/css/styles.css";
import "react-resizable/css/styles.css";

const RESIZE_HANDLES = ["s", "w", "e", "n", "sw", "nw", "se", "ne"];

// No compaction, overlap allowed, collisions not prevented.
const FREE = getCompactor(null, true, false);

// The library's own handle is a tab stop with an English label; eight of them
// on every card would bury the page's controls for anyone using the keyboard.
const renderHandle = (axis, ref) => (
  <span ref={ref} className={`react-resizable-handle react-resizable-handle-${axis}`} />
);

// Until the press ends, the browser may drag only what was pressed. A window
// pulled wider from its left edge slides its content under the pointer; if that
// is a draggable row, the browser would carry the row off and the grid would
// get no more mouse events, not even the release.
let pressed = null;
const refuseNativeDrag = (e) => {
  if (e.target.contains(pressed)) return;
  e.preventDefault();
  e.stopPropagation();
};
const PRESS_ENDS = ["mouseup", "touchend", "touchcancel", "mousedown"];
const releaseNativeDrag = () => {
  pressed = null;
  window.removeEventListener("dragstart", refuseNativeDrag, true);
  PRESS_ENDS.forEach((end) => window.removeEventListener(end, releaseNativeDrag, true));
};
const holdNativeDrag = (event) => {
  pressed = event.target;
  window.addEventListener("dragstart", refuseNativeDrag, true);
  PRESS_ENDS.forEach((end) => window.addEventListener(end, releaseNativeDrag, true));
};

/**
 * @param {Array} layout  items as {i, x, y, w, h, minW, minH, maxW, maxH}, one per child key
 * @param {number} width  grid width in px
 * @param {number[]} margin  [between columns, between rows] in px
 * @param {number[]} containerPadding  [sides, top and bottom] in px
 * @param {number} maxRows  items cannot be dragged or resized below this row
 * @param {boolean} draggable  an item's own isDraggable wins
 * @param {boolean} resizable  an item's own isResizable wins
 * @param {string} dragHandle  selector of what an item is dragged by
 * @param {string} dragCancel  selector of what never starts a drag
 * @param {number} dragThreshold  px the pointer moves before a drag starts, for items that are also clicked
 * @param {React.Ref} gridRef  the grid's own element
 * Other props (className, style, onDragStart, onDragStop, onResizeStart,
 * onResizeStop, onLayoutChange) go to the grid as they are.
 */
const FreeGrid = ({
  layout,
  width,
  cols,
  rowHeight,
  margin,
  containerPadding,
  maxRows,
  draggable = true,
  resizable = true,
  dragHandle,
  dragCancel,
  dragThreshold = 0,
  gridRef,
  onDragStart,
  onResizeStart,
  children,
  ...rest
}) => {
  const [marginX, marginY] = margin;
  const [paddingX, paddingY] = containerPadding;
  const gridConfig = useMemo(
    () => ({
      cols,
      rowHeight,
      maxRows: maxRows || Infinity,
      margin: [marginX, marginY],
      containerPadding: [paddingX, paddingY],
    }),
    [cols, rowHeight, maxRows, marginX, marginY, paddingX, paddingY],
  );
  // By default a press picks the item up at once: a card is raised, and a
  // minimize on the same press is told apart from a drag, as the press lands.
  const dragConfig = useMemo(
    () => ({ enabled: draggable, handle: dragHandle, cancel: dragCancel, threshold: dragThreshold }),
    [draggable, dragHandle, dragCancel, dragThreshold],
  );
  const resizeConfig = useMemo(
    () => ({ enabled: resizable, handles: RESIZE_HANDLES, handleComponent: renderHandle }),
    [resizable],
  );
  return (
    <GridLayout
      {...rest}
      onDragStart={(items, before, after, placeholder, event, node) => {
        holdNativeDrag(event);
        onDragStart?.(items, before, after, placeholder, event, node);
      }}
      onResizeStart={(items, before, after, placeholder, event, node) => {
        holdNativeDrag(event);
        onResizeStart?.(items, before, after, placeholder, event, node);
      }}
      innerRef={gridRef}
      layout={layout}
      width={width}
      gridConfig={gridConfig}
      dragConfig={dragConfig}
      resizeConfig={resizeConfig}
      positionStrategy={absoluteStrategy}
      compactor={FREE}
    >
      {children}
    </GridLayout>
  );
};

FreeGrid.propTypes = {
  layout: PropTypes.array.isRequired,
  width: PropTypes.number.isRequired,
  cols: PropTypes.number.isRequired,
  rowHeight: PropTypes.number.isRequired,
  margin: PropTypes.arrayOf(PropTypes.number).isRequired,
  containerPadding: PropTypes.arrayOf(PropTypes.number).isRequired,
  maxRows: PropTypes.number,
  draggable: PropTypes.bool,
  resizable: PropTypes.bool,
  dragHandle: PropTypes.string,
  dragCancel: PropTypes.string,
  dragThreshold: PropTypes.number,
  gridRef: PropTypes.oneOfType([PropTypes.object, PropTypes.func]),
  onDragStart: PropTypes.func,
  onResizeStart: PropTypes.func,
  children: PropTypes.node,
};

export default FreeGrid;
