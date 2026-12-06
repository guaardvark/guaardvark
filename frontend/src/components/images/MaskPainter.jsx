// frontend/src/components/images/MaskPainter.jsx
// Brush over the part of a photo an edit may change. The strokes are kept on a
// transparent canvas laid over the photo; Done hands that canvas back as a PNG,
// and its opacity is the mask (backend/api/image_edit_api.py, /masks).

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Slider,
  Stack,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from "@mui/material";
import { guardedMediaSrc } from "../../utils/assetGuard";

// The canvas the strokes are drawn on; the backend stretches it to the photo.
const CANVAS_LONG_SIDE = 1024;
const STROKE_COLOR = "#ff3b30";
const UNDO_STEPS = 20;

const MaskPainter = ({ open, photo, strokes, saving, onDone, onClose, t }) => {
  const canvasRef = useRef(null);
  const drawingRef = useRef(null);
  const undoRef = useRef([]);
  const [tool, setTool] = useState("brush");
  const [size, setSize] = useState(60);
  const [painted, setPainted] = useState(false);
  const [canUndo, setCanUndo] = useState(false);

  const ratio = photo?.width && photo?.height ? photo.width / photo.height : 1;
  const canvasWidth = Math.round(ratio >= 1 ? CANVAS_LONG_SIDE : CANVAS_LONG_SIDE * ratio);
  const canvasHeight = Math.round(ratio >= 1 ? CANVAS_LONG_SIDE / ratio : CANVAS_LONG_SIDE);

  const hasPaint = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return false;
    const data = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
    for (let i = 3; i < data.length; i += 4) if (data[i] > 0) return true;
    return false;
  }, []);

  // The canvas mounts with the dialog; strokes painted earlier are put back.
  const attach = useCallback((canvas) => {
    canvasRef.current = canvas;
    if (!canvas) return;
    undoRef.current = [];
    setCanUndo(false);
    setPainted(false);
    if (!strokes) return;
    const earlier = new Image();
    earlier.onload = () => {
      if (canvasRef.current !== canvas) return;
      canvas.getContext("2d").drawImage(earlier, 0, 0, canvas.width, canvas.height);
      setPainted(true);
    };
    earlier.src = strokes;
  }, [strokes]);

  useEffect(() => {
    if (open) setTool("brush");
  }, [open]);

  const point = (e) => {
    const canvas = canvasRef.current;
    const box = canvas.getBoundingClientRect();
    return {
      x: ((e.clientX - box.left) / box.width) * canvas.width,
      y: ((e.clientY - box.top) / box.height) * canvas.height,
    };
  };

  const stroke = (from, to) => {
    const ctx = canvasRef.current.getContext("2d");
    ctx.globalCompositeOperation = tool === "eraser" ? "destination-out" : "source-over";
    ctx.strokeStyle = STROKE_COLOR;
    ctx.lineWidth = size;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.beginPath();
    ctx.moveTo(from.x, from.y);
    ctx.lineTo(to.x, to.y);
    ctx.stroke();
  };

  const remember = () => {
    const canvas = canvasRef.current;
    undoRef.current.push(canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height));
    if (undoRef.current.length > UNDO_STEPS) undoRef.current.shift();
    setCanUndo(true);
  };

  const onPointerDown = (e) => {
    if (e.button !== undefined && e.button !== 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture?.(e.pointerId);
    remember();
    const at = point(e);
    drawingRef.current = at;
    // A click with no drag still leaves a dot.
    stroke(at, { x: at.x + 0.01, y: at.y });
  };

  const onPointerMove = (e) => {
    if (!drawingRef.current) return;
    const at = point(e);
    stroke(drawingRef.current, at);
    drawingRef.current = at;
  };

  const onPointerUp = () => {
    if (!drawingRef.current) return;
    drawingRef.current = null;
    setPainted(hasPaint());
  };

  const undo = () => {
    const last = undoRef.current.pop();
    if (!last) return;
    canvasRef.current.getContext("2d").putImageData(last, 0, 0);
    setCanUndo(undoRef.current.length > 0);
    setPainted(hasPaint());
  };

  const clear = () => {
    remember();
    const canvas = canvasRef.current;
    canvas.getContext("2d").clearRect(0, 0, canvas.width, canvas.height);
    setPainted(false);
  };

  const done = () => {
    const canvas = canvasRef.current;
    canvas.toBlob((blob) => blob && onDone(blob, canvas.toDataURL("image/png")), "image/png");
  };

  if (!photo) return null;
  return (
    <Dialog open={open} onClose={saving ? undefined : onClose} maxWidth="lg" fullWidth>
      <DialogTitle>{t("imageEdit.area.title")}</DialogTitle>
      <DialogContent sx={{ display: "flex", flexDirection: "column", gap: 1.5 }}>
        <Typography variant="body2" sx={{ color: "text.secondary" }}>{t("imageEdit.area.help")}</Typography>
        <Stack direction="row" spacing={2} useFlexGap sx={{ alignItems: "center", flexWrap: "wrap" }}>
          <ToggleButtonGroup exclusive size="small" value={tool} onChange={(_e, value) => value && setTool(value)}>
            <ToggleButton value="brush" sx={{ textTransform: "none" }}>{t("imageEdit.area.brush")}</ToggleButton>
            <ToggleButton value="eraser" sx={{ textTransform: "none" }}>{t("imageEdit.area.eraser")}</ToggleButton>
          </ToggleButtonGroup>
          <Stack direction="row" spacing={1.5} sx={{ alignItems: "center", minWidth: 240 }}>
            <Typography variant="body2">{t("imageEdit.area.size")}</Typography>
            <Slider size="small" value={size} min={8} max={240} step={4}
              onChange={(_e, value) => setSize(Number(value))} aria-label={t("imageEdit.area.size")} />
          </Stack>
          <Button size="small" onClick={undo} disabled={!canUndo}>{t("imageEdit.area.undo")}</Button>
          <Button size="small" onClick={clear} disabled={!painted}>{t("imageEdit.area.clear")}</Button>
        </Stack>
        <Box sx={{ display: "flex", justifyContent: "center" }}>
          <Box sx={{ position: "relative", aspectRatio: `${canvasWidth} / ${canvasHeight}`,
            width: `min(100%, calc(68vh * ${canvasWidth / canvasHeight}))` }}>
            <Box component="img" src={guardedMediaSrc(photo.url)} alt="" draggable={false}
              sx={{ width: "100%", height: "100%", display: "block", borderRadius: 1, userSelect: "none" }} />
            <Box
              component="canvas"
              ref={attach}
              width={canvasWidth}
              height={canvasHeight}
              onPointerDown={onPointerDown}
              onPointerMove={onPointerMove}
              onPointerUp={onPointerUp}
              onPointerCancel={onPointerUp}
              aria-label={t("imageEdit.area.canvas")}
              sx={{ position: "absolute", inset: 0, width: "100%", height: "100%", opacity: 0.55,
                cursor: "crosshair", touchAction: "none", borderRadius: 1 }}
            />
          </Box>
        </Box>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>{t("imageEdit.area.cancel")}</Button>
        <Button variant="contained" onClick={done} disabled={!painted || saving}>{t("imageEdit.area.done")}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default MaskPainter;
