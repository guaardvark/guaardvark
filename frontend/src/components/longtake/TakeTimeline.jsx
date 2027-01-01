// The clips of a clip-by-clip take laid out in time, with the song's waveform
// under them for lining things up. A clip is dragged to another place in the
// row; its right edge is dragged to make it longer or shorter (the clips after
// it start later or sooner): a clip that sings takes more or less of the song,
// any other is made again at that length. A video brought in plays as it is.
// Every change goes to the page, which asks before it remakes clips. A clip that
// is not ready is marked, so what the next render makes and what it keeps show here.
// Ctrl and the wheel (or a trackpad pinch) stretch the row around the pointer
// for finer work; the row scrolls sideways when it is wider than the page.
// Above the row sit the take's directions (directions.jsx): a figure dragged
// onto a clip gives it a heading, a bridge point dragged onto the join between
// two clips says how the take crosses it. Each shows on the row once placed,
// in the warning color when the clip as made did not do it; a click takes it off.
// The ruler and the waveform are where the take is scrubbed: a press or a drag
// there moves the playhead and the page's player with it, and the playhead
// follows the player while it plays. The strip under the clips is dragged to
// make them taller or shorter; the height is kept in this browser.
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Box, Button, Tooltip, Typography } from "@mui/material";
import { useTheme } from "@mui/material/styles";
import ErrorIcon from "@mui/icons-material/Error";
import HourglassTopIcon from "@mui/icons-material/HourglassTop";
import MovieIcon from "@mui/icons-material/Movie";
import MusicNoteIcon from "@mui/icons-material/MusicNote";
import RadioButtonUncheckedIcon from "@mui/icons-material/RadioButtonUnchecked";
import UpdateIcon from "@mui/icons-material/Update";
import { useUiTranslation } from "../../i18n";
import { longTakeFileUrl } from "../../api/longTakeService";
import { orderAfterDrop } from "./keyframeOrder";
import { startTakeClipDrag } from "./takeClipDrag";
import { clipLabelKey, nextText, songTime } from "./clips";
import { BridgeSymbol, HeadingSymbol, bridgeVerdict, headingVerdict } from "./directions";

// Narrowest a second is drawn, so a short clip can still be grabbed; a long take scrolls.
const MIN_PX_PER_S = 8;
const TRACK_H = 46;
const TRACK_H_MAX = 240;
const RULER_H = 18;
const HEIGHT_KEY = "guaardvark.longTake.timelineHeight";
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
export const tickLabel = (seconds) => {
  const whole = Math.floor(seconds);
  const part = Math.round((seconds - whole) * 100) / 100;
  return `${songTime(whole)}${part ? String(part).slice(1) : ""}`;
};

// How a clip that is not ready is marked: by a strip along its top and a sign beside its number.
// A clip with neither is ready and is kept.
const STATE_MARKS = {
  out_of_date: { color: "warning.main", icon: "warning.light", Icon: UpdateIcon },
  making: { color: "info.main", icon: "info.light", Icon: HourglassTopIcon },
  failed: { color: "error.main", icon: "error.light", Icon: ErrorIcon },
  not_made: { color: "grey.500", icon: "grey.400", Icon: RadioButtonUncheckedIcon },
  waiting_picture: { color: "grey.500", icon: "grey.400", Icon: RadioButtonUncheckedIcon },
  waiting_clip: { color: "grey.500", icon: "grey.400", Icon: RadioButtonUncheckedIcon },
};

// The height the clips were last dragged to in this browser.
const keptHeight = () => {
  try {
    const kept = Number(window.localStorage.getItem(HEIGHT_KEY));
    return kept >= TRACK_H && kept <= TRACK_H_MAX ? kept : TRACK_H;
  } catch {
    return TRACK_H;
  }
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
export const usePeaks = (url) => {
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

export const Wave = ({ peaks, offset, total, color, drawn }) => {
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

// `player` joins the row to the page's player: timeOf() is the take time it shows (null when it shows
// nothing of the take), seek(seconds) moves it there. It is read every frame, so it must not change between renders.
// dropAt: the place in the row something dragged in from outside would land (a picture's index, or the count for the end).
const TakeTimeline = ({ take, locked, onMove, onSpan, onSelect, onMenu, onHeading, onBridge, player, dropAt = null }) => {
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
  // The direction being dragged from the row above: { kind: "heading" | "bridge", name }, and
  // where it would land: a clip for a heading, the clip a join begins for a bridge point.
  const [placing, setPlacing] = useState(null);
  const [landing, setLanding] = useState(null);
  const [trackH, setTrackH] = useState(keptHeight);
  const head = useRef(null);
  // The take time under the pointer while the ruler is dragged, so the playhead does not wait for the player.
  const scrub = useRef(null);
  const totalRef = useRef(0);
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
  totalRef.current = total;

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

  useEffect(() => {
    if (!player) return undefined;
    let frame = 0;
    let gone = false;
    const draw = () => {
      const line = head.current;
      if (line) {
        const seconds = scrub.current ?? player.timeOf();
        if (seconds == null || !(totalRef.current > 0)) line.style.display = "none";
        else {
          line.style.display = "block";
          line.style.left = `${Math.min(1, Math.max(0, seconds / totalRef.current)) * 100}%`;
          line.dataset.at = String(Math.round(seconds * 100) / 100);
        }
      }
      if (!gone && typeof requestAnimationFrame === "function") frame = requestAnimationFrame(draw);
    };
    draw();
    return () => {
      gone = true;
      if (frame && typeof cancelAnimationFrame === "function") cancelAnimationFrame(frame);
    };
  }, [player]);

  if (!segments.length || !(total > 0)) return null;

  const at = (seconds) => `${(seconds / total) * 100}%`;
  const sings = (seg) => Boolean(song) && (typeof seg?.sing === "boolean" ? seg.sing : Array.isArray(seg?.voice));
  const tick = span > 0 ? tickStep((base * zoom) / total) : total > 240 ? 30 : total > 60 ? 10 : 5;
  // A mark at the very end would hang past the row and make it scroll.
  const ticks = Array.from({ length: Math.floor(total / tick) + 1 }, (_, n) => n * tick).filter((s) => s < total);

  const offered = !locked && (onHeading || onBridge) ? take?.directions : null;
  const place = () => {
    const held = placing;
    const at = landing;
    setPlacing(null);
    setLanding(null);
    if (!held || at == null) return;
    if (held.kind === "heading") onHeading(at, held.name);
    else onBridge(at, held.name);
  };
  // A heading lands on the clip under the pointer; a bridge point on the nearer of its two joins.
  const landingAt = (e, i) => {
    if (segments[i].own && placing.kind === "heading") return null;
    if (placing.kind === "heading") return i;
    const box = e.currentTarget.getBoundingClientRect();
    const join = e.clientX < box.left + box.width / 2 ? i : i + 1;
    return join > 0 && join < segments.length ? join : i > 0 ? i : null;
  };

  const drop = () => {
    if (placing) return place();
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

  const startScrub = (e) => {
    if (!player || e.button !== 0 || !inner.current) return;
    e.preventDefault();
    const go = (x) => {
      const box = inner.current ? inner.current.getBoundingClientRect() : null;
      if (!box || !(box.width > 0)) return;
      scrub.current = Math.min(total, Math.max(0, ((x - box.left) / box.width) * total));
      player.seek(scrub.current);
    };
    go(e.clientX);
    const move = (ev) => go(ev.clientX);
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      scrub.current = null;
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  };

  const startHeight = (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const from = e.clientY;
    const was = trackH;
    const heightAt = (y) => Math.min(TRACK_H_MAX, Math.max(TRACK_H, Math.round(was + y - from)));
    let last = was;
    const move = (ev) => { last = heightAt(ev.clientY); setTrackH(last); };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      try { window.localStorage.setItem(HEIGHT_KEY, String(last)); } catch { /* the height still holds for this visit */ }
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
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
      <Typography component="div" data-testid="timeline-title" variant="caption"
        sx={{ position: "sticky", left: 0, width: "fit-content", fontWeight: 600, opacity: 0.75, mb: 0.25 }}>
        {t("longTake.timeline.title")}
      </Typography>
      {offered && (
        <Box data-testid="timeline-directions" role="toolbar" aria-label={t("longTake.directions.palette")}
          sx={{ position: "sticky", left: 0, display: "flex", flexWrap: "wrap", alignItems: "center", gap: 0.5, mb: 0.5 }}>
          <Typography component="span" title={t("longTake.directions.paletteHelp")} sx={{ fontSize: 11, opacity: 0.7, mr: 0.5 }}>
            {t("longTake.directions.palette")}
          </Typography>
          {[["heading", onHeading ? offered.headings : []], ["bridge", onBridge ? offered.bridges : []]].map(([kind, names]) => (names || []).map((name) => (
            <Tooltip key={`${kind}:${name}`} placement="top"
              title={`${t(`longTake.directions.${kind}.${name}`)}. ${t(`longTake.directions.${kind}Drag`)}`}>
              <Box role="button" aria-label={t(`longTake.directions.${kind}.${name}`)} data-testid={`direction-${kind}-${name}`}
                draggable
                onDragStart={(e) => { setPlacing({ kind, name }); e.dataTransfer.effectAllowed = "copy"; e.dataTransfer.setData("text/plain", name); }}
                onDragEnd={() => { setPlacing(null); setLanding(null); }}
                sx={{ display: "inline-flex", alignItems: "center", justifyContent: "center", height: 24, minWidth: 30, px: 0.5,
                  borderRadius: kind === "bridge" ? "12px" : 0.75, border: 1, borderColor: "divider", bgcolor: "background.paper",
                  cursor: "grab", "&:hover": { borderColor: "primary.main" } }}>
                {kind === "heading" ? <HeadingSymbol heading={name} size={16} /> : <BridgeSymbol bridge={name} size={16} />}
              </Box>
            </Tooltip>
          )))}
        </Box>
      )}
      <Box ref={inner} sx={{ position: "relative", width: `${zoom * 100}%`, minWidth: `${Math.ceil(total * MIN_PX_PER_S * zoom)}px` }}>
        <Box data-testid="timeline-ruler" onPointerDown={startScrub}
          sx={{ position: "relative", height: RULER_H, cursor: player ? "pointer" : "default", userSelect: "none", touchAction: player ? "none" : "auto" }}
          title={t(player ? "longTake.timeline.scrubHelp" : "longTake.timeline.zoomHelp")}>
          {ticks.map((s) => (
            <Typography key={s} component="span"
              sx={{ position: "absolute", left: at(s), fontSize: 10, lineHeight: `${RULER_H}px`, opacity: 0.6, pl: "2px", borderLeft: 1, borderColor: "divider" }}>
              {tickLabel(s)}
            </Typography>
          ))}
        </Box>
        <Box role="list" aria-label={t("longTake.timeline.label")}
          data-height={trackH}
          sx={{ position: "relative", height: trackH, borderRadius: 1, bgcolor: "action.hover" }}
          onDragOver={(e) => { if (moving != null || placing) e.preventDefault(); }}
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
            const mark = STATE_MARKS[seg.state];
            const says = mark ? [t(clipLabelKey(seg.state)), nextText(t, i + 1, seg.next, Boolean(seg.url))].filter(Boolean).join(". ") : "";
            const dragged = edge && edge.index === i;
            return (
              <Tooltip key={seg.id || i} title={dragged ? t("longTake.timeline.length", { length: `${Math.round(edge.length * 100) / 100}` }) : says ? `${label} · ${says}` : label}
                open={dragged ? true : undefined} placement="top">
                <Box role="listitem" aria-label={label} data-testid="timeline-clip" data-kind={kind} data-state={seg.state} data-drop-at={i}
                  draggable={!locked && !edge}
                  onDragStart={(e) => {
                    setMoving(i);
                    e.dataTransfer.setData("text/plain", String(i));
                    // A ready clip can also be taken to the editor's timeline, which gets a copy of it.
                    e.dataTransfer.effectAllowed = startTakeClipDrag(e, take?.id, seg) ? "copyMove" : "move";
                  }}
                  onDragEnd={() => { setMoving(null); setSlot(null); }}
                  onDragOver={(e) => {
                    if (placing) {
                      const to = landingAt(e, i);
                      if (to != null) e.preventDefault();
                      setLanding(to);
                      return;
                    }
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
                    outline: placing?.kind === "heading" && landing === i ? `2px solid ${theme.palette.primary.main}` : "none",
                    backgroundColor: "background.paper",
                    backgroundImage: k.url ? `url("${longTakeFileUrl(k.url)}")` : "none",
                    backgroundSize: "auto 100%", backgroundRepeat: "repeat-x",
                    boxShadow: placing?.kind === "bridge" && landing === i ? `-4px 0 0 ${theme.palette.primary.main}`
                      : placing?.kind === "bridge" && landing === i + 1 ? `4px 0 0 ${theme.palette.primary.main}`
                      : slot === i && moving != null ? `-3px 0 0 ${theme.palette.primary.main}`
                      : slot === i + 1 && moving != null ? `3px 0 0 ${theme.palette.primary.main}` : "none" }}>
                  {mark && (
                    <Box data-testid="timeline-state" aria-hidden
                      sx={{ position: "absolute", top: 0, left: 0, right: 0, height: 4, bgcolor: mark.color }} />
                  )}
                  <Box sx={{ position: "absolute", left: 2, top: 2, display: "flex", alignItems: "center", gap: "2px", px: 0.5,
                    borderRadius: 0.75, bgcolor: "rgba(0,0,0,0.65)", color: "#fff", fontSize: 10, fontWeight: "bold", lineHeight: "16px" }}>
                    {i + 1}
                    {mark && <mark.Icon sx={{ fontSize: 12, color: mark.icon }} />}
                    {singing && <MusicNoteIcon sx={{ fontSize: 12, color: "primary.light" }} />}
                    {seg.own && <MovieIcon sx={{ fontSize: 12 }} />}
                    {seg.heading && (
                      <Box component="span" role={onHeading && !locked ? "button" : undefined} data-testid="timeline-heading"
                        data-kept={seg.state === "ready" && seg.heading_kept != null ? String(seg.heading_kept) : undefined}
                        aria-label={t("longTake.directions.headingOn", { number: i + 1, name: t(`longTake.directions.heading.${seg.heading}`) })}
                        title={[t("longTake.directions.headingOn", { number: i + 1, name: t(`longTake.directions.heading.${seg.heading}`) }),
                          headingVerdict(t, seg), onHeading && !locked ? t("longTake.directions.takeOff") : ""].filter(Boolean).join(" ")}
                        onClick={(e) => { if (!onHeading || locked) return; e.stopPropagation(); onHeading(i, null); }}
                        sx={{ display: "inline-flex", cursor: onHeading && !locked ? "pointer" : "inherit",
                          color: seg.state === "ready" && seg.heading_kept === false ? "warning.light" : "inherit" }}>
                        <HeadingSymbol heading={seg.heading} size={13} />
                      </Box>
                    )}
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
        {segments.map((seg, i) => (i > 0 && seg.bridge_point ? (
          <Box key={`bridge:${seg.id || i}`} role={onBridge && !locked ? "button" : "img"} data-testid="timeline-bridge" data-at={i}
            data-kept={seg.bridge_kept != null ? String(seg.bridge_kept) : undefined}
            aria-label={t("longTake.directions.bridgeOn", { before: i, number: i + 1, name: t(`longTake.directions.bridge.${seg.bridge_point}`) })}
            title={[t("longTake.directions.bridgeOn", { before: i, number: i + 1, name: t(`longTake.directions.bridge.${seg.bridge_point}`) }),
              bridgeVerdict(t, seg), onBridge && !locked ? t("longTake.directions.takeOff") : ""].filter(Boolean).join(" ")}
            onClick={() => { if (onBridge && !locked) onBridge(i, null); }}
            onDragOver={(e) => { if (placing?.kind !== "bridge") return; e.preventDefault(); setLanding(i); }}
            onDrop={(e) => { e.preventDefault(); e.stopPropagation(); place(); }}
            // Low on the join, so the edge that sets the clip's length stays free above it.
            sx={{ position: "absolute", top: RULER_H + trackH - 15, left: at(times[i].start), transform: "translateX(-50%)", zIndex: 1,
              width: 22, height: 22, borderRadius: "50%", display: "flex", alignItems: "center", justifyContent: "center",
              bgcolor: "background.paper", border: 2, cursor: onBridge && !locked ? "pointer" : "default",
              borderColor: seg.bridge_kept === false ? "warning.main" : "primary.main",
              color: seg.bridge_kept === false ? "warning.main" : "text.primary" }}>
            <BridgeSymbol bridge={seg.bridge_point} size={14} />
          </Box>
        ) : null))}
        <Box role="separator" aria-orientation="horizontal" data-testid="timeline-height" onPointerDown={startHeight}
          aria-label={t("longTake.timeline.heightHelp")} title={t("longTake.timeline.heightHelp")}
          sx={{ height: 8, cursor: "ns-resize", touchAction: "none", "&:hover > span": { opacity: 0.9 } }}>
          <Box component="span" sx={{ position: "sticky", left: Math.max(0, span / 2 - 20), display: "block", width: 40, height: 3,
            top: 0, transform: "translateY(3px)", borderRadius: 1, bgcolor: "text.secondary", opacity: 0.4 }} />
        </Box>
        {song && (
          <Box onPointerDown={startScrub} data-testid="timeline-wave-row"
            sx={{ touchAction: player ? "none" : "auto", borderRadius: 1, bgcolor: "action.hover", overflow: "hidden", height: WAVE_H, cursor: player ? "pointer" : "default" }}
            role="img" aria-label={t("longTake.timeline.wave", { name: song.name || "" })}>
            <Wave peaks={peaks} offset={Number(song.offset_s) || 0} total={total} color={theme.palette.primary.main} drawn={`${zoom}:${span}`} />
          </Box>
        )}
        {dropAt != null && moving == null && !placing && times.length > 0 && (
          <Box data-testid="timeline-drop-line" aria-hidden
            style={{ left: at(dropAt < times.length ? times[dropAt].start : whole) }}
            sx={{ position: "absolute", top: RULER_H, height: trackH, width: 0, zIndex: 3, pointerEvents: "none",
              borderLeft: "3px solid", borderColor: "primary.main", transform: "translateX(-1.5px)" }} />
        )}
        {player && (
          <Box ref={head} data-testid="timeline-playhead" aria-hidden
            sx={{ display: "none", position: "absolute", top: 0, bottom: 0, width: 0, zIndex: 3, pointerEvents: "none",
              borderLeft: "2px solid", borderColor: "error.main", transform: "translateX(-1px)",
              "&::before": { content: '""', position: "absolute", top: 0, left: -6, width: 10, height: 8,
                bgcolor: "error.main", clipPath: "polygon(0 0, 100% 0, 50% 100%)" } }} />
        )}
      </Box>
    </Box>
  );
};

export default TakeTimeline;
