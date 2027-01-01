// What is on the timeline, played before it is rendered (useCutPlayer), with
// the cut's texts on it. "Text" is dragged onto the picture, or clicked to put
// one in the middle; a text on it is dragged to its place, and its words,
// size, color, turn and times are set below. The texts are drawn into the video when it is made (api/videoOverlayService.js
// drawCutTexts), in the font they are shown in here.
import React, { useEffect, useRef, useState } from "react";
import { Box, Button, IconButton, Slider, Stack, TextField, Tooltip, Typography } from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import TitleIcon from "@mui/icons-material/Title";
import PauseIcon from "@mui/icons-material/Pause";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import OverlayLayer, { onPicture } from "./OverlayLayer";
import { TEXT_SPACE } from "./cutProject";
import { overlayFontUrl } from "../../api/videoOverlayService";
import { useUiTranslation } from "../../i18n";

const DRAG_TYPE = "application/x-guaardvark-text";
const FONT = "GuaardvarkOverlay";
const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";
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

/** A moment of the video, as 0:07.4. */
export const momentText = (s) => {
  const tenths = Math.round(Math.max(0, s) * 10);
  return `${Math.floor(tenths / 600)}:${String(Math.floor(tenths / 10) % 60).padStart(2, "0")}.${tenths % 10}`;
};

/**
 * @param {object} player        useCutPlayer's, which owns the two videos shown here
 * @param {string|null} songUrl  the song under the clips
 * @param {object} fits          { [clip key]: whether it fills the frame; one that does not is shown whole }
 * @param {object} pictureOf     { [clip key]: library id }, for the blurred copy behind a clip shown whole
 * @param {number} aspect        the finished video's shape, width over height
 * @param {function} [onShape]   told the shape of the video shown, where `aspect` is not known from elsewhere
 * @param {string} [caption]     the finished video's size in words
 * @param {boolean} [hidden]     kept in the page, out of sight, while the finished video is shown
 * @param {function} [onWatch]   shows the finished video instead, where there is one
 * @param {string} [note]        what differs between this and the finished video
 */
const CutPreview = ({ player, songUrl, fits, pictureOf, aspect, onShape, texts, onChange, caption, note, empty, hidden = false, onWatch }) => {
  const { t } = useUiTranslation();
  const [selected, setSelected] = useState(null);
  const [frame, setFrame] = useState(null);
  const [font, setFont] = useState(false);
  const [box, setBox] = useState(null);
  const [room, setRoom] = useState(null); // the space the picture can take, in pixels
  const roomRef = useRef(null);
  const { now, shown: front } = player;
  const shape = aspect || 16 / 9;

  useEffect(() => {
    const el = roomRef.current;
    if (!el) return undefined;
    const measure = () => setRoom({ w: el.clientWidth, h: el.clientHeight });
    measure();
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  // As large as fits, in the finished video's shape.
  const width = room ? Math.max(0, Math.floor(Math.min(room.w, room.h * shape))) : 0;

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
  // A text out of its times is hidden, except the one being edited.
  const shown = texts.filter((el) => el.id === selected
    || (now >= (el.startSeconds ?? 0) && (el.endSeconds == null || now < el.endSeconds)));

  const filled = !empty;
  return (
    <Box data-testid="cut-preview" data-cut-area sx={{ height: "100%", display: hidden ? "none" : "flex", flexDirection: "column", p: 1, boxSizing: "border-box", gap: 0.75, overflow: "auto" }}>
      <Box ref={roomRef} sx={{ flex: "1 1 0", minHeight: 140, display: "flex", alignItems: "center", justifyContent: "center", overflow: "hidden" }}>
        <Box ref={setBox} data-testid="cut-preview-frame" data-cut-player onDrop={drop} onPointerDown={() => setSelected(null)}
          onDragOver={(e) => { if (carriesText(e)) { e.preventDefault(); e.stopPropagation(); } }}
          style={{ width, height: Math.round(width / shape) }}
          sx={{ position: "relative", overflow: "hidden", bgcolor: "#000", borderRadius: 1, flexShrink: 0 }}>
          {filled && front.key && fits[front.key] === false && (
            <Box aria-hidden data-testid="cut-preview-blur" sx={{ position: "absolute", inset: "-8%", backgroundSize: "cover", backgroundPosition: "center",
              filter: "blur(18px) brightness(0.55)", backgroundImage: `url("${API_BASE}/files/thumbnail?document_id=${pictureOf[front.key]}")` }} />
          )}
          {[0, 1].map((slot) => (
            <video key={slot} ref={player.attach[slot]} data-testid={`cut-video-${slot}`} preload="auto" playsInline onError={() => player.onError(slot)}
              onLoadedMetadata={(e) => { if (e.target.videoWidth) onShape?.(e.target.videoWidth / e.target.videoHeight); }}
              style={{ position: "absolute", inset: 0, width: "100%", height: "100%", display: "block",
                objectFit: front.slot === slot && front.key && fits[front.key] === false ? "contain" : "cover",
                visibility: filled && front.slot === slot ? "visible" : "hidden" }} />
          ))}
          <audio ref={player.audio} src={songUrl || undefined} preload="auto" />
          {!filled && (
            <Typography variant="body2" sx={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center", textAlign: "center", px: 2, color: "grey.500" }}>
              {empty}
            </Typography>
          )}
          {filled && player.broken && player.broken === front.key && (
            <Typography variant="caption" data-testid="cut-preview-broken" sx={{ position: "absolute", left: 8, right: 8, bottom: 8, color: "#fff", bgcolor: "rgba(0,0,0,0.7)", px: 1, py: 0.5, borderRadius: 1 }}>
              {t("videoEditor.timeline.cannotPreview")}
            </Typography>
          )}
          {filled && frame?.w > 0 && (
            <OverlayLayer textElements={shown} selectedTextId={selected} onSelectText={setSelected} frame={frame}
              fontFamily={font ? FONT : undefined} onMoveText={(id, x, y) => patch(id, { x, y })} onDeleteText={remove} />
          )}
        </Box>
      </Box>
      <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexShrink: 0 }}>
        <Tooltip title={t(player.playing ? "videoEditor.timeline.pause" : "videoEditor.timeline.play")}>
          <span>
            <IconButton size="small" disabled={!filled} aria-label={t(player.playing ? "videoEditor.timeline.pause" : "videoEditor.timeline.play")} onClick={player.toggle}>
              {player.playing ? <PauseIcon /> : <PlayArrowIcon />}
            </IconButton>
          </span>
        </Tooltip>
        <Typography variant="caption" data-testid="cut-preview-time" sx={{ fontVariantNumeric: "tabular-nums" }}>{`${momentText(now)} / ${momentText(player.total)}`}</Typography>
        <Typography variant="caption" noWrap data-testid="cut-preview-size" sx={{ flex: 1, minWidth: 0, opacity: 0.7 }}>{caption}</Typography>
        {onWatch && <Button size="small" onClick={onWatch} sx={{ textTransform: "none", whiteSpace: "nowrap" }}>{t("videoEditor.timeline.watch")}</Button>}
        <Tooltip title={t("videoEditor.tools.cut.addTextHelp")}>
          <span>
            <Button size="small" variant="outlined" startIcon={<TitleIcon fontSize="small" />} draggable={filled} disabled={!filled} data-testid="cut-add-text"
              onDragStart={(e) => { e.dataTransfer.setData(DRAG_TYPE, "1"); e.dataTransfer.effectAllowed = "copy"; }}
              onClick={() => add(TEXT_SPACE.w * 0.36, TEXT_SPACE.h * 0.45)} sx={{ textTransform: "none", cursor: "grab" }}>
              {t("videoEditor.options.text")}
            </Button>
          </span>
        </Tooltip>
      </Box>
      {note && <Typography variant="caption" sx={{ opacity: 0.8 }}>{note}</Typography>}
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
