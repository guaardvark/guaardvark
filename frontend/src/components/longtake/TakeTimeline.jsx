// The clips of a clip-by-clip take laid out in time, with the song's waveform
// under them for lining things up. A clip is dragged to another place in the
// row; its right edge is dragged to make it longer or shorter (the clips after
// it start later or sooner): a clip that sings takes more or less of the song,
// any other is made again at that length. A video brought in plays as it is.
// Every change goes to the page, which asks before it remakes clips.
// Ctrl and the wheel (or a trackpad pinch) stretch the row around the pointer
// for finer work; the row scrolls sideways when it is wider than the page.
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Box, Button, Tooltip, Typography } from "@mui/material";
import { useTheme } from "@mui/material/styles";
import MovieIcon from "@mui/icons-material/Movie";
import MusicNoteIcon from "@mui/icons-material/MusicNote";
import { useUiTranslation } from "../../i18n";
import { longTakeFileUrl } from "../../api/longTakeService";
import { orderAfterDrop } from "./keyframeOrder";
import { songTime } from "./clips";

// Narrowest a second is drawn, so a short clip can still be grabbed; a long take scrolls.
const MIN_PX_PER_S = 8;
const TRACK_H = 46;
const WAVE_H = 34;
const GRID_S = 0.25;
const ZOOM_MAX = 24;
// Widest the row is drawn: a canvas (the waveform) stops drawing past about 32,000 device pixels.
const MAX_TRACK_PX = 16000;
const TICK_GAP_PX = 56;
const TICK_STEPS = [0.25, 0.5, 1, 2, 5, 10, 30, 60, 120];

// The zoom after a wheel turn of `pixels` (up is in), between the whole take and `most`.
// A pinch arrives as many small turns, so each counts for more than a notch of a wheel does.
export const zoomAfterWheel = (zoom, pixels, most = ZOOM_MAX) => {
  const rate = Math.abs(pixels) < 50 ? 0.01 : 0.0025;
  return Math.min(Math.max(1, most), Math.max(1, zoom * Math.exp(-pixels * rate)));
};

// Seconds between marks on the ruler, so they stay readable at any zoom.
export const tickStep = (pxPerS) => TICK_STEPS.find((step) => step * pxPerS >= TICK_GAP_PX) || 300;

// A mark on the ruler: m:ss, with the part of a second when the marks are closer than one.
const tickLabel = (seconds) => {
  const whole = Math.floor(seconds);
  const part = Math.round((seconds - whole) * 100) / 100;
  return `${songTime(whole)}${part ? String(part).slice(1) : ""}`;
};

// The lengths a clip's edge can be dragged to: { low, high, step } in seconds, or null when it has none.
// A clip that sings takes the song's limits; any other the model's (take.clip_length).
export const edgeLimits = (take, seg, singing) => {
  if (!seg || seg.own) return null;
  if (singing) {
    const [low, high] = Array.isArray(take?.song?.span) ? take.song.span : [1, 24.75];
    return { low, high, step: GRID_S };
  }
  const own = take?.clip_length;
  if (!own || !(own.max_s > own.min_s)) return null;
  return { low: own.min_s, high: own.max_s, step: own.step_s > 0 ? own.step_s : GRID_S };
};
// Enough buckets that the waveform still has shape when the row is zoomed in.
const PEAKS = 6000;

// Where each clip starts and how long it shows, in take time. The take view
// gives both when its clips differ in length; an even take is one clip length each.
export const clipTimes = (take, lengths = null) => {
  const segments = take?.plan?.segments || [];
  const even = Number(take?.layout?.segment_s) || 5;
  let at = 0;
  return segments.map((seg, i) => {
    const length = lengths?.[i] ?? (Number(seg.length_s) > 0 ? Number(seg.length_s) : even);
    const row = { start: at, length };
    at += length;
    return row;
  });
};

// The peaks of an audio file, loudest sample per bucket, 0..1. Empty where the browser cannot decode.
const usePeaks = (url) => {
  const [peaks, setPeaks] = useState(null);
  useEffect(() => {
    setPeaks(null);
    const Ctx = typeof window !== "undefined" && (window.AudioContext || window.webkitAudioContext);
    if (!url || !Ctx || typeof fetch !== "function") return undefined;
    let gone = false;
    let ctx = null;
    (async () => {
      try {
        const data = await (await fetch(url, { credentials: "include" })).arrayBuffer();
        ctx = new Ctx();
        const audio = await ctx.decodeAudioData(data);
        const samples = audio.getChannelData(0);
        const step = Math.max(1, Math.floor(samples.length / PEAKS));
        const out = new Float32Array(Math.ceil(samples.length / step));
        let top = 0;
        for (let b = 0; b < out.length; b += 1) {
          let peak = 0;
          for (let n = b * step, end = Math.min(samples.length, n + step); n < end; n += 16) {
            const v = Math.abs(samples[n]);
            if (v > peak) peak = v;
          }
          out[b] = peak;
          if (peak > top) top = peak;
        }
        if (top > 0) for (let b = 0; b < out.length; b += 1) out[b] /= top;
        if (!gone) setPeaks({ values: out, seconds: audio.duration });
      } catch {
        if (!gone) setPeaks(null);
      } finally {
        if (ctx && ctx.close) ctx.close().catch(() => {});
      }
    })();
    return () => { gone = true; };
  }, [url]);
  return peaks;
};

const Wave = ({ peaks, offset, total, color, drawn }) => {
  const ref = useRef(null);
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || !peaks || !(total > 0)) return;
    const width = Math.max(1, Math.floor(canvas.parentElement.getBoundingClientRect().width));
    const dpr = Math.min(window.devicePixelRatio || 1, 32000 / width);
    canvas.width = width * dpr;
    canvas.height = WAVE_H * dpr;
    canvas.style.width = `${width}px`;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, width, WAVE_H);
    ctx.fillStyle = color;
    const { values, seconds } = peaks;
    for (let x = 0; x < width; x += 1) {
      // Take time under this pixel, then the song's time there.
      const t = (x / width) * total + offset;
      if (t < 0 || t >= seconds) continue;
      const v = values[Math.min(values.length - 1, Math.floor((t / seconds) * values.length))] || 0;
      const h = Math.max(1, v * (WAVE_H - 2));
      ctx.fillRect(x, (WAVE_H - h) / 2, 1, h);
    }
  }, [peaks, offset, total, color, drawn]);
  return <canvas ref={ref} data-testid="timeline-wave" style={{ display: "block", height: WAVE_H }} />;
};

const TakeTimeline = ({ take, locked, onMove, onSpan, onSelect, onMenu }) => {
  const { t } = useUiTranslation();
  const theme = useTheme();
  const keyframes = take?.plan?.keyframes || [];
  const segments = take?.plan?.segments || [];
  const song = take?.song || null;
  const inner = useRef(null);
  // The scrolling box, kept in state so the wheel listener is attached once it exists.
  const [outer, setOuter] = useState(null);
  const [span, setSpan] = useState(0);
  const [zoom, setZoom] = useState(1);
  const zoomRef = useRef(1);
  const mostRef = useRef(ZOOM_MAX);
  const anchor = useRef(null);
  // The clip being dragged to another place, and the gap it is over.
  const [moving, setMoving] = useState(null);
  const [slot, setSlot] = useState(null);
  // The edge being dragged: { index, length } with the length it would have.
  const [edge, setEdge] = useState(null);
  const peaks = usePeaks(song?.url ? longTakeFileUrl(song.url) : null);

  const lengths = useMemo(
    () => (edge ? segments.map((seg, i) => (i === edge.index ? edge.length : null)) : null),
    [edge, segments],
  );
  const times = clipTimes(take, lengths);
  const whole = times.length ? times[times.length - 1].start + times[times.length - 1].length : 0;
  // While an edge is dragged the scale stays the one the drag began at, so the edge follows the pointer.
  const total = edge ? edge.total : whole;
  // The row at zoom 1: the page's width, or wider when the take is long.
  const base = Math.max(span, total * MIN_PX_PER_S);
  const most = base > 0 ? Math.max(1, Math.min(ZOOM_MAX, MAX_TRACK_PX / base)) : ZOOM_MAX;
  mostRef.current = most;

  const zoomTo = (next) => {
    zoomRef.current = next;
    setZoom(next);
  };
  useEffect(() => { zoomTo(1); }, [take?.id]);
  useEffect(() => { if (zoomRef.current > most) zoomTo(most); }, [most]);

  useEffect(() => {
    if (!outer) return undefined;
    const measure = () => setSpan(outer.clientWidth || 0);
    measure();
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(outer);
    return () => observer.disconnect();
  }, [outer]);

  // Native and not passive: React's onWheel is passive, so it could not stop the browser zooming the page.
  useEffect(() => {
    if (!outer) return undefined;
    const onWheel = (event) => {
      if (!event.ctrlKey || !event.deltaY) return;
      event.preventDefault();
      const row = inner.current;
      if (!row) return;
      const pixels = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 400 : 1);
      const next = zoomAfterWheel(zoomRef.current, pixels, mostRef.current);
      if (next === zoomRef.current) return;
      const box = row.getBoundingClientRect();
      anchor.current = { fraction: box.width > 0 ? (event.clientX - box.left) / box.width : 0, clientX: event.clientX };
      zoomTo(next);
    };
    outer.addEventListener("wheel", onWheel, { passive: false });
    return () => outer.removeEventListener("wheel", onWheel);
  }, [outer]);

  // Once the row has its new width, scroll so the moment under the pointer is back under it.
  useLayoutEffect(() => {
    const held = anchor.current;
    anchor.current = null;
    if (!held || !outer || !inner.current) return;
    const box = inner.current.getBoundingClientRect();
    outer.scrollLeft += box.left + held.fraction * box.width - held.clientX;
  }, [zoom, outer]);

  if (!segments.length || !(total > 0)) return null;

  const at = (seconds) => `${(seconds / total) * 100}%`;
  const sings = (seg) => Boolean(song) && (typeof seg?.sing === "boolean" ? seg.sing : Array.isArray(seg?.voice));
  const tick = span > 0 ? tickStep((base * zoom) / total) : total > 240 ? 30 : total > 60 ? 10 : 5;
  // A mark at the very end would hang past the row and make it scroll.
  const ticks = Array.from({ length: Math.floor(total / tick) + 1 }, (_, n) => n * tick).filter((s) => s < total);

  const drop = () => {
    const order = moving != null && slot != null ? orderAfterDrop(keyframes.length, moving, slot) : null;
    setMoving(null);
    setSlot(null);
    if (order) onMove(order.map((p) => keyframes[p].index));
  };

  const startEdge = (e, index) => {
    if (locked) return;
    e.preventDefault();
    e.stopPropagation();
    const width = inner.current ? inner.current.getBoundingClientRect().width : 0;
    if (!(width > 0)) return;
    const from = e.clientX;
    const was = times[index].length;
    const perPx = total / width;
    const { low, high, step } = edgeLimits(take, segments[index], sings(segments[index]));
    const lengthAt = (x) => Math.min(high, Math.max(low, Math.round((was + (x - from) * perPx) / step) * step));
    setEdge({ index, length: was, total });
    const move = (ev) => setEdge({ index, length: lengthAt(ev.clientX), total });
    const up = (ev) => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      const length = lengthAt(ev.clientX);
      setEdge(null);
      if (Math.abs(length - was) >= step / 2) onSpan(index, length);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  return (
    <Box ref={setOuter} data-testid="take-timeline" data-zoom={Math.round(zoom * 100) / 100} sx={{ px: 1.5, pb: 1, overflowX: "auto" }}>
      {zoom > 1 && (
        <Box sx={{ position: "sticky", left: 0, height: 0, zIndex: 2 }}>
          <Button size="small" data-testid="timeline-zoom-reset" onClick={() => { zoomTo(1); if (outer) outer.scrollLeft = 0; }}
            sx={{ position: "absolute", right: 0, top: -3, minWidth: 0, py: 0, px: 0.75, fontSize: 11, lineHeight: "18px",
              textTransform: "none", bgcolor: "background.paper", "&:hover": { bgcolor: "background.paper" } }}>
            {t("longTake.timeline.zoomReset", { zoom: Math.round(zoom * 10) / 10 })}
          </Button>
        </Box>
      )}
      <Box ref={inner} sx={{ position: "relative", width: `${zoom * 100}%`, minWidth: `${Math.ceil(total * MIN_PX_PER_S * zoom)}px` }}>
        <Box sx={{ position: "relative", height: 14 }} title={t("longTake.timeline.zoomHelp")}>
          {ticks.map((s) => (
            <Typography key={s} component="span"
              sx={{ position: "absolute", left: at(s), fontSize: 10, lineHeight: "14px", opacity: 0.6, pl: "2px", borderLeft: 1, borderColor: "divider" }}>
              {tickLabel(s)}
            </Typography>
          ))}
        </Box>
        <Box role="list" aria-label={t("longTake.timeline.label")}
          sx={{ position: "relative", height: TRACK_H, borderRadius: 1, bgcolor: "action.hover" }}
          onDragOver={(e) => { if (moving != null) e.preventDefault(); }}
          onDrop={(e) => { e.preventDefault(); drop(); }}>
          {segments.map((seg, i) => {
            const k = keyframes[i] || {};
            const { start, length } = times[i];
            const singing = sings(seg);
            const limits = edgeLimits(take, seg, singing);
            const kind = seg.own ? "own" : singing ? "sings" : "plain";
            const label = t(`longTake.timeline.${kind}`, {
              number: i + 1, from: songTime(start), to: songTime(start + length), name: seg.own?.name || "",
            });
            const dragged = edge && edge.index === i;
            return (
              <Tooltip key={seg.id || i} title={dragged ? t("longTake.timeline.length", { length: `${Math.round(edge.length * 100) / 100}` }) : label}
                open={dragged ? true : undefined} placement="top">
                <Box role="listitem" aria-label={label} data-testid="timeline-clip" data-kind={kind} data-drop-at={i}
                  draggable={!locked && !edge}
                  onDragStart={(e) => { setMoving(i); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(i)); }}
                  onDragEnd={() => { setMoving(null); setSlot(null); }}
                  onDragOver={(e) => {
                    if (moving == null) return;
                    e.preventDefault();
                    const box = e.currentTarget.getBoundingClientRect();
                    setSlot(e.clientX < box.left + box.width / 2 ? i : i + 1);
                  }}
                  onClick={() => onSelect && onSelect(i)}
                  onContextMenu={(e) => { if (onMenu && k.index != null) onMenu(e, k.index); }}
                  sx={{ position: "absolute", top: 2, bottom: 2, left: at(start), width: `calc(${at(length)} - 2px)`,
                    borderRadius: 0.75, overflow: "hidden", cursor: locked ? "pointer" : "grab", opacity: moving === i ? 0.4 : 1,
                    border: 1, borderColor: singing ? "primary.main" : seg.own ? "secondary.main" : "divider",
                    backgroundColor: "background.paper",
                    backgroundImage: k.url ? `url("${longTakeFileUrl(k.url)}")` : "none",
                    backgroundSize: "auto 100%", backgroundRepeat: "repeat-x",
                    boxShadow: slot === i && moving != null ? `-3px 0 0 ${theme.palette.primary.main}`
                      : slot === i + 1 && moving != null ? `3px 0 0 ${theme.palette.primary.main}` : "none" }}>
                  <Box sx={{ position: "absolute", left: 2, top: 2, display: "flex", alignItems: "center", gap: "2px", px: 0.5,
                    borderRadius: 0.75, bgcolor: "rgba(0,0,0,0.65)", color: "#fff", fontSize: 10, fontWeight: "bold", lineHeight: "16px" }}>
                    {i + 1}
                    {singing && <MusicNoteIcon sx={{ fontSize: 12, color: "primary.light" }} />}
                    {seg.own && <MovieIcon sx={{ fontSize: 12 }} />}
                  </Box>
                  {limits && !locked && (
                    <Box role="separator" aria-orientation="vertical" data-testid="timeline-edge"
                      aria-label={t("longTake.timeline.edge", { number: i + 1 })}
                      title={t(singing ? "longTake.timeline.edgeHelp" : "longTake.timeline.edgeHelpPlain", { min: limits.low, max: limits.high })}
                      draggable={false}
                      onPointerDown={(e) => startEdge(e, i)}
                      onClick={(e) => e.stopPropagation()}
                      sx={{ position: "absolute", top: 0, bottom: 0, right: 0, width: 8, cursor: "ew-resize",
                        bgcolor: "primary.main", opacity: dragged ? 1 : 0.55, "&:hover": { opacity: 1 } }} />
                  )}
                </Box>
              </Tooltip>
            );
          })}
        </Box>
        {song && (
          <Box sx={{ mt: 0.5, borderRadius: 1, bgcolor: "action.hover", overflow: "hidden", height: WAVE_H }}
            role="img" aria-label={t("longTake.timeline.wave", { name: song.name || "" })}>
            <Wave peaks={peaks} offset={Number(song.offset_s) || 0} total={total} color={theme.palette.primary.main} drawn={`${zoom}:${span}`} />
          </Box>
        )}
      </Box>
    </Box>
  );
};

export default TakeTimeline;
