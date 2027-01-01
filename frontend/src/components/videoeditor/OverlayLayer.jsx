// The texts of a cut, drawn over its preview where they will be in the video.
// A text is dragged to another place, or moved with the arrow keys; Delete
// takes the selected one off. Positions and sizes are in TEXT_SPACE, and
// `frame` is the size the picture is shown at, so a text sits at the same
// part of the picture whatever size the card is.
import React, { memo, useEffect, useRef, useState } from "react";
import { Box } from "@mui/material";
import { TEXT_SPACE } from "./cutProject";

const NUDGE = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };

/** A text's place, held so that some of it stays on the picture. */
export const onPicture = (x, y) => [
  Math.round(Math.min(TEXT_SPACE.w * 0.98, Math.max(0, x))),
  Math.round(Math.min(TEXT_SPACE.h * 0.98, Math.max(0, y))),
];

const OverlayLayer = memo(({ textElements, selectedTextId, onSelectText, onMoveText, onDeleteText, frame, fontFamily }) => {
  const [drag, setDrag] = useState(null); // { id, x, y }: the text being dragged and where it is now
  const from = useRef(null);
  const move = useRef(onMoveText);
  move.current = onMoveText;
  const sx = (frame?.w || TEXT_SPACE.w) / TEXT_SPACE.w;
  const sy = (frame?.h || TEXT_SPACE.h) / TEXT_SPACE.h;
  const dragging = Boolean(drag);

  useEffect(() => {
    if (!dragging) return undefined;
    const at = (e) => {
      const start = from.current;
      return onPicture(start.x + (e.clientX - start.clientX) / start.sx, start.y + (e.clientY - start.clientY) / start.sy);
    };
    const onMove = (e) => {
      const [x, y] = at(e);
      setDrag((prev) => (prev ? { ...prev, x, y } : null));
    };
    // One change for the whole drag, so one Undo takes it back.
    const onUp = (e) => {
      const [x, y] = at(e);
      const { id, x: wasX, y: wasY } = from.current;
      if (x !== wasX || y !== wasY) move.current(id, x, y);
      setDrag(null);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
    };
  }, [dragging]);

  return textElements.map((el) => {
    const { x, y } = drag?.id === el.id ? drag : el;
    return (
      <Box
        key={el.id}
        data-testid={`overlay-text-${el.id}`}
        role="button"
        tabIndex={0}
        aria-label={el.text}
        aria-pressed={selectedTextId === el.id}
        onPointerDown={(e) => {
          if (e.button) return;
          e.stopPropagation();
          onSelectText(el.id);
          from.current = { id: el.id, clientX: e.clientX, clientY: e.clientY, x: Number(el.x) || 0, y: Number(el.y) || 0, sx, sy };
          setDrag({ id: el.id, x: Number(el.x) || 0, y: Number(el.y) || 0 });
        }}
        onFocus={() => { if (selectedTextId !== el.id) onSelectText(el.id); }}
        onKeyDown={(e) => {
          if (e.key === "Delete" || e.key === "Backspace") {
            e.preventDefault();
            e.stopPropagation();
            onDeleteText?.(el.id);
          } else if (NUDGE[e.key]) {
            e.preventDefault();
            e.stopPropagation();
            const step = e.shiftKey ? 50 : 5;
            onMoveText(el.id, ...onPicture((Number(el.x) || 0) + NUDGE[e.key][0] * step, (Number(el.y) || 0) + NUDGE[e.key][1] * step));
          }
        }}
        style={{
          left: `${(Number(x) || 0) * sx}px`,
          top: `${(Number(y) || 0) * sy}px`,
          transform: `rotate(${Number(el.rotation) || 0}deg)`,
          color: el.fontColor || "#ffffff",
          fontSize: `${(Number(el.fontSize) || 48) * sy}px`,
          fontFamily: fontFamily || "sans-serif",
          // The video's outline lies outside the letters: twice its width, under the fill.
          WebkitTextStroke: "0.1em #000",
          paintOrder: "stroke fill",
        }}
        sx={{ position: "absolute", fontWeight: fontFamily ? 400 : 700, lineHeight: "normal", whiteSpace: "pre", cursor: "move",
          userSelect: "none", touchAction: "none", outline: selectedTextId === el.id ? "1px dashed" : "none", outlineColor: "primary.light" }}
      >
        {el.text}
      </Box>
    );
  });
});

OverlayLayer.displayName = "OverlayLayer";

export default OverlayLayer;
