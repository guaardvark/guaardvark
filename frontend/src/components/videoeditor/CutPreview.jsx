// The cut's picture with its texts on it. "Text" is dragged onto the picture,
// or clicked to put one in the middle; a text on it is dragged to its place,
// and its words, size, color, turn and times are set below. The texts are
// drawn into the video when it is made (api/videoOverlayService.js
// drawCutTexts), in the font they are shown in here.
import React, { useEffect, useRef, useState } from "react";
import { Box, Button, IconButton, Slider, Stack, TextField, Tooltip, Typography } from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import TitleIcon from "@mui/icons-material/Title";
import OverlayLayer, { onPicture } from "./OverlayLayer";
import { TEXT_SPACE } from "./cutProject";
import { overlayFontUrl } from "../../api/videoOverlayService";
import { useUiTranslation } from "../../i18n";

const DRAG_TYPE = "application/x-guaardvark-text";
const FONT = "GuaardvarkOverlay";
const MAX_HEIGHT = 300;
const NAMED = { white: "#ffffff", black: "#000000", yellow: "#ffff00", red: "#ff0000", green: "#008000", blue: "#0000ff", orange: "#ffa500" };
const hex = (color) => (/^#[0-9a-f]{6}$/i.test(color || "") ? color : NAMED[color] || "#ffffff");

// The font the video's texts are drawn with, loaded once; the page's own bold sans where it cannot be had.
let fontAsked = null;
const loadFont = () => {
  if (!fontAsked) {
    fontAsked = typeof FontFace === "undefined" || !document.fonts ? Promise.resolve(false)
      : new FontFace(FONT, `url(${overlayFontUrl})`).load().then((face) => { document.fonts.add(face); return true; }).catch(() => false);
  }
  return fontAsked;
};

const seconds = (value) => (value === "" || !Number.isFinite(Number(value)) ? null : Math.max(0, Number(value)));

/**
 * @param {string|null} src      the picture shown: the video made from the cut, else its first clip
 * @param {number} [from]        where that clip starts, in seconds
 * @param {boolean} timed        whether `src` runs in the cut's own time, so a text shows only between its times
 * @param {number} [aspect]      the cut's shape (width over height) when it is another than the picture's
 */
const CutPreview = ({ src, from = 0, timed, aspect, texts, onChange }) => {
  const { t } = useUiTranslation();
  const [selected, setSelected] = useState(null);
  const [frame, setFrame] = useState(null);
  const [natural, setNatural] = useState(null);
  const [now, setNow] = useState(0);
  const [font, setFont] = useState(false);
  const [box, setBox] = useState(null);
  const video = useRef(null);
  const shape = aspect || natural || 16 / 9;

  useEffect(() => {
    let live = true;
    loadFont().then((ok) => { if (live) setFont(ok); });
    return () => { live = false; };
  }, []);
  useEffect(() => {
    if (!box) return undefined;
    const measure = () => setFrame({ w: box.clientWidth, h: box.clientHeight });
    measure();
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => observer.disconnect();
  }, [box]);

  const text = texts.find((el) => el.id === selected) || null;
  const patch = (id, next) => onChange(texts.map((el) => (el.id === id ? { ...el, ...next } : el)));
  const remove = (id) => {
    setSelected(null);
    onChange(texts.filter((el) => el.id !== id));
  };
  const add = (x, y) => {
    const id = `t${Date.now().toString(36)}`;
    const [left, top] = onPicture(x, y);
    onChange([...texts, { id, text: t("videoEditor.tools.cut.newText"), x: left, y: top, fontSize: 80, fontColor: "#ffffff", rotation: 0 }]);
    setSelected(id);
  };
  const carriesText = (e) => Array.from(e.dataTransfer?.types || []).includes(DRAG_TYPE);
  const drop = (e) => {
    if (!carriesText(e) || !box) return;
    e.preventDefault();
    e.stopPropagation();
    const rect = box.getBoundingClientRect();
    add(((e.clientX - rect.left) / rect.width) * TEXT_SPACE.w, ((e.clientY - rect.top) / rect.height) * TEXT_SPACE.h);
  };
  // A text out of its times is hidden while the video runs in the cut's own time, except the one being edited.
  const shown = texts.filter((el) => el.id === selected || !timed
    || (now >= (el.startSeconds ?? 0) && (el.endSeconds == null || now < el.endSeconds)));

  return (
    <Box data-testid="cut-preview">
      <Box sx={{ display: "flex", alignItems: "center", gap: 1, mb: 0.5 }}>
        <Typography variant="subtitle2" sx={{ flex: 1 }}>{t("videoEditor.cards.preview")}</Typography>
        <Tooltip title={t("videoEditor.tools.cut.addTextHelp")}>
          <Button size="small" variant="outlined" startIcon={<TitleIcon fontSize="small" />} draggable data-testid="cut-add-text"
            onDragStart={(e) => { e.dataTransfer.setData(DRAG_TYPE, "1"); e.dataTransfer.effectAllowed = "copy"; }}
            onClick={() => add(TEXT_SPACE.w * 0.36, TEXT_SPACE.h * 0.45)} sx={{ textTransform: "none", cursor: "grab" }}>
            {t("videoEditor.options.text")}
          </Button>
        </Tooltip>
      </Box>
      <Box ref={setBox} data-testid="cut-preview-frame" onDrop={drop} onPointerDown={() => setSelected(null)}
        onDragOver={(e) => { if (carriesText(e)) { e.preventDefault(); e.stopPropagation(); } }}
        style={{ width: `min(100%, ${Math.round(MAX_HEIGHT * shape)}px)`, aspectRatio: String(shape) }}
        sx={{ position: "relative", mx: "auto", overflow: "hidden", bgcolor: "#000", borderRadius: 1 }}>
        {src && (
          <video key={src} ref={video} src={src} preload="metadata" playsInline
            onLoadedMetadata={(e) => {
              const el = e.currentTarget;
              if (el.videoWidth && el.videoHeight) setNatural(el.videoWidth / el.videoHeight);
              el.currentTime = from || Math.min(0.05, el.duration || 0);
            }}
            onTimeUpdate={(e) => setNow(e.currentTarget.currentTime)}
            style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }} />
        )}
        {frame?.w > 0 && (
          <OverlayLayer textElements={shown} selectedTextId={selected} onSelectText={setSelected} frame={frame}
            fontFamily={font ? FONT : undefined} onMoveText={(id, x, y) => patch(id, { x, y })} onDeleteText={remove} />
        )}
      </Box>
      {src && timed && (
        <Slider size="small" aria-label={t("videoEditor.tools.cut.previewAt")} value={Math.min(now, video.current?.duration || now)} min={0} step={0.05}
          max={video.current?.duration || 1} onChange={(_e, at) => { if (video.current) video.current.currentTime = at; setNow(at); }} sx={{ display: "block", py: 1 }} />
      )}
      {text && (
        <Stack spacing={1} data-testid="cut-text-options" sx={{ mt: 1, p: 1, border: 1, borderColor: "divider", borderRadius: 1 }}>
          <Box sx={{ display: "flex", alignItems: "flex-start", gap: 0.5 }}>
            <TextField size="small" fullWidth multiline maxRows={4} label={t("videoEditor.options.text")} value={text.text}
              onChange={(e) => patch(text.id, { text: e.target.value })} slotProps={{ htmlInput: { maxLength: 500 } }} />
            <Tooltip title={t("videoEditor.tools.cut.removeText")}>
              <IconButton size="small" aria-label={t("videoEditor.tools.cut.removeText")} onClick={() => remove(text.id)}><CloseIcon fontSize="small" /></IconButton>
            </Tooltip>
          </Box>
          <Box sx={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 1.5 }}>
            <Box>
              <Typography variant="caption">{t("videoEditor.options.fontSize", { size: Math.round(text.fontSize || 48) })}</Typography>
              <Slider size="small" aria-label={t("videoEditor.options.fontSize", { size: "" })} value={Number(text.fontSize) || 48} min={12} max={300} onChange={(_e, fontSize) => patch(text.id, { fontSize })} />
            </Box>
            <Box>
              <Typography variant="caption">{t("videoEditor.options.rotation", { rotation: Math.round(text.rotation || 0) })}</Typography>
              <Slider size="small" aria-label={t("videoEditor.options.rotation", { rotation: "" })} value={Number(text.rotation) || 0} min={-180} max={180} onChange={(_e, rotation) => patch(text.id, { rotation })} />
            </Box>
          </Box>
          <Stack direction="row" spacing={1}>
            <TextField size="small" type="color" label={t("videoEditor.options.color")} value={hex(text.fontColor)} sx={{ width: 84 }}
              onChange={(e) => patch(text.id, { fontColor: e.target.value })} />
            <TextField size="small" type="number" label={t("videoEditor.tools.cut.textFrom")} value={text.startSeconds ?? ""} sx={{ flex: 1 }}
              onChange={(e) => patch(text.id, { startSeconds: seconds(e.target.value) })} slotProps={{ htmlInput: { min: 0, step: 0.1 }, inputLabel: { shrink: true } }} placeholder="0" />
            <TextField size="small" type="number" label={t("videoEditor.tools.cut.textTo")} value={text.endSeconds ?? ""} sx={{ flex: 1 }}
              onChange={(e) => patch(text.id, { endSeconds: seconds(e.target.value) })} slotProps={{ htmlInput: { min: 0, step: 0.1 }, inputLabel: { shrink: true } }} placeholder={t("videoEditor.tools.cut.textToEnd")} />
          </Stack>
        </Stack>
      )}
    </Box>
  );
};

export default CutPreview;
