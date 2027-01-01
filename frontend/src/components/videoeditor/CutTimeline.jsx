// The timeline of the Video Editor: the clips of the cut one after the other,
// with its song under them. Videos are dragged in from the Library card or the
// computer, a take's ready clips from its own row, and land at the line that is shown; a song goes under the clips. A
// clip is dragged to another place, its edges are dragged to trim it, and
// Split, Delete, Undo and the clip's menu do the rest. There are no gaps: what
// follows a clip moves up. Every change goes to the cut (useEditorTools), so
// the Cut card, the preview and a saved project show the same.
// A press on the ruler or the song moves the playhead; Ctrl and the wheel zoom.
import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Alert, Box, Button, IconButton, LinearProgress, Slider, Tooltip, Typography } from "@mui/material";
import { useTheme } from "@mui/material/styles";
import AddIcon from "@mui/icons-material/Add";
import CallSplitIcon from "@mui/icons-material/CallSplit";
import CloseIcon from "@mui/icons-material/Close";
import MusicNoteIcon from "@mui/icons-material/MusicNote";
import RemoveIcon from "@mui/icons-material/Remove";
import UndoIcon from "@mui/icons-material/Undo";
import VolumeOffIcon from "@mui/icons-material/VolumeOff";
import VolumeUpIcon from "@mui/icons-material/VolumeUp";
import EntityContextMenu from "../common/EntityContextMenu";
import useContextMenu from "../../hooks/useContextMenu";
import { Wave, tickLabel, tickStep, usePeaks, zoomAfterWheel } from "../longtake/TakeTimeline";
import { libraryFileUrl } from "../../api/cutService";
import { PlayButton, PlayTime } from "./PlayerControls";
import { usePlayerNow } from "./useCutPlayer";
import { carriesTakeClip, droppedTakeClip } from "../longtake/takeClipDrag";
import { carriesLibraryItem, carriesOnlySound, droppedLibraryItems } from "./LibraryCard";
import { partOf, splitAt, totalOf, trimEdge } from "./cutClips";
import { useUiTranslation } from "../../i18n";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";
const RULER_H = 20;
const SONG_H = 36;
const CLIP_MIN_H = 56;
const CLIP_MAX_H = 190;
// How far the clips part where something would land.
const PART_PX = 24;
// Empty row kept after the last clip, so there is always somewhere to drop.
const TAIL_PX = 120;
// Room before the first clip, so the line that shows a landing there is as clear as between two clips.
const LEAD_PX = 14;
// A second is drawn at most this wide until the person zooms in.
const ROOMY_PX_PER_S = 90;
const PX_PER_S = [4, 800];
// A canvas, which draws the song, stops past about 32,000 device pixels.
const MAX_ROW_PX = 16000;
// A press that moves less than this is a click.
const CLICK_PX = 4;
const EDGE_PX = 9;
const SCROLL_NEAR_PX = 48;

const isTyping = (target) => Boolean(target?.closest?.("input, textarea, select, [contenteditable='true'], [role=dialog]"));
const thumbOf = (id) => `url("${API_BASE}/files/thumbnail?document_id=${id}")`;

/** The gap moment `t` is nearest to: 0 before the first clip, the count after the last. */
export const gapAt = (places, t) => places.filter(({ start, length }) => start + length / 2 <= t).length;

/** A slider that is heard at once and counts as one change when it is let go. */
const Level = ({ label, value, onChange, testid }) => {
  const [held, setHeld] = useState(null);
  return (
    <Slider size="small" aria-label={label} data-testid={testid} value={held ?? value} min={0} max={1} step={0.05} sx={{ width: 80 }}
      onChange={(_e, next) => setHeld(next)} onChangeCommitted={(_e, next) => { setHeld(null); onChange(next); }} />
  );
};

/** One clip of the row. Drawn again only when something of its own changed; `act` is a ref to what the row does with it. */
const TimelineClip = React.memo(({ uid, id, name, number, left, width, height, seconds, on, shift, held, pulled, still, gone, known, act }) => {
  const { t } = useUiTranslation();
  const label = t("videoEditor.timeline.clip", { number, name, seconds });
  return (
    <Box role="listitem" aria-label={label} title={gone ? undefined : label} data-testid="cut-timeline-clip" data-uid={uid} data-selected={on || undefined}
      onPointerDown={(e) => act.current.pickUp(e, uid)}
      onContextMenu={(e) => act.current.openMenu(e, uid)}
      style={{ left, width, height, transform: shift ? `translateX(${shift}px)` : undefined, backgroundImage: gone ? undefined : thumbOf(id), transition: held || still ? "none" : "transform 120ms" }}
      sx={{ position: "absolute", top: 0, boxSizing: "border-box", overflow: "hidden", borderRadius: 1, cursor: held ? "grabbing" : "grab", touchAction: "none",
        bgcolor: "grey.800", backgroundSize: "auto 100%", backgroundRepeat: "repeat-x", border: 2, borderColor: on ? "primary.main" : "background.paper",
        opacity: held ? 0.75 : 1, zIndex: held ? 5 : pulled ? 4 : on ? 2 : 1 }}>
      <ClipFace uid={uid} name={name} seconds={width > 52 ? seconds : null} on={on} gone={gone} closable={width > 44} edges={known && width > EDGE_PX * 2} act={act} />
    </Box>
  );
});
TimelineClip.displayName = "TimelineClip";

/** What is on a clip: its name, its length, its X and its two edges. */
const ClipFace = React.memo(({ uid, name, seconds, on, gone, closable, edges, act }) => {
  const { t } = useUiTranslation();
  return (
    <>
      <Box sx={{ position: "absolute", left: 0, right: 0, top: 0, display: "flex", alignItems: "center", px: 0.75, minHeight: 22, color: "#fff", background: "linear-gradient(rgba(0,0,0,0.75), rgba(0,0,0,0.35))" }}>
        <Typography variant="caption" noWrap sx={{ flex: 1, minWidth: 0, fontSize: "0.7rem" }}>{name}</Typography>
        {closable && (
          <IconButton size="small" title={t("videoEditor.timeline.remove")} aria-label={t("videoEditor.timeline.removeNamed", { name })} onPointerDown={(e) => e.stopPropagation()} onClick={() => act.current.remove(uid)} sx={{ p: 0.25, color: "inherit" }}>
            <CloseIcon sx={{ fontSize: 14 }} />
          </IconButton>
        )}
      </Box>
      {gone && <Typography variant="caption" sx={{ position: "absolute", left: 8, right: 8, top: 26, color: "warning.light", lineHeight: 1.2 }}>{t("videoEditor.timeline.missing")}</Typography>}
      {seconds != null && (
        <Typography variant="caption" data-testid="cut-timeline-length" sx={{ position: "absolute", right: EDGE_PX + 3, bottom: 3, px: 0.5, borderRadius: 0.5, color: "#fff", bgcolor: "rgba(0,0,0,0.65)", fontSize: "0.65rem", fontVariantNumeric: "tabular-nums" }}>
          {`${seconds} s`}
        </Typography>
      )}
      {edges && ["start", "end"].map((side) => (
        <Box key={side} data-testid={`cut-timeline-${side}`} role="separator" aria-orientation="vertical"
          aria-label={t(side === "start" ? "videoEditor.timeline.trimStart" : "videoEditor.timeline.trimEnd", { name })}
          onPointerDown={(e) => act.current.pullEdge(e, uid, side)}
          sx={{ position: "absolute", top: 0, bottom: 0, [side === "start" ? "left" : "right"]: 0, width: EDGE_PX, cursor: "ew-resize", touchAction: "none",
            bgcolor: on ? "primary.main" : "rgba(255,255,255,0.25)", "&:hover": { bgcolor: "primary.main" } }} />
      ))}
    </>
  );
});
ClipFace.displayName = "ClipFace";

const SplitButton = ({ player, canSplit, onSplit }) => {
  const { t } = useUiTranslation();
  const now = usePlayerNow(player);
  const label = t("videoEditor.timeline.split");
  return (
    <Tooltip title={label}>
      <span><IconButton size="small" aria-label={label} disabled={!canSplit(now)} onClick={onSplit}><CallSplitIcon fontSize="small" /></IconButton></span>
    </Tooltip>
  );
};

const CutTimeline = ({
  clips, facts, places, song, clipVolume, player, plays, sizeText, mode, onBackToTimeline, engine, work, onMake, uploading, note, onCloseNote,
  onDropFiles, onDropItems, onDropTakeClip, onWatch, onShowInLibrary, onMove, onTrim, onSplit, onRemove, onRemoveSong, onSongVolume, onClipVolume, onUndo, canUndo, actionsOf,
}) => {
  const { t } = useUiTranslation();
  const theme = useTheme();
  const root = useRef(null);
  const inner = useRef(null);
  const head = useRef(null);
  const [outer, setOuter] = useState(null);
  const [room, setRoom] = useState({ w: 0, h: 0 });
  const [selected, setSelected] = useState(null); // a clip's uid, or "song"
  const [scale, setScale] = useState(null); // pixels per second once the person zoomed; null fits the row
  const [dropping, setDropping] = useState(null); // { gap } or { song: true }: where what is dragged in would land
  const [moving, setMoving] = useState(null); // { uid, x, gap }: the clip being dragged
  const [edge, setEdge] = useState(null); // { uid, side, trim, by }: the edge being dragged
  const menu = useContextMenu();
  const peaks = usePeaks(song ? libraryFileUrl(song.id) : null);

  useEffect(() => {
    if (!outer) return undefined;
    const measure = () => setRoom({ w: outer.clientWidth, h: outer.clientHeight });
    measure();
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(outer);
    return () => observer.disconnect();
  }, [outer]);

  const total = totalOf(places);
  const most = Math.max(PX_PER_S[0], Math.min(PX_PER_S[1], total ? MAX_ROW_PX / total : PX_PER_S[1]));
  const fitted = total ? Math.max(PX_PER_S[0], Math.min(ROOMY_PX_PER_S, (room.w - LEAD_PX - TAIL_PX) / total)) : ROOMY_PX_PER_S;
  // While a clip or an edge is held, the scale stays what it was when it was picked up.
  const frozen = useRef(null);
  const px = frozen.current ?? Math.min(most, scale ?? fitted);
  const pxNow = useRef(px);
  pxNow.current = px;
  const width = Math.max(room.w - LEAD_PX, total * px + TAIL_PX);
  const clipH = Math.max(CLIP_MIN_H, Math.min(CLIP_MAX_H, room.h - RULER_H - (song ? SONG_H + 4 : 0) - 14));

  // Zooming keeps the moment under the pointer (or the playhead) where it is.
  const anchor = useRef(null);
  const zoomTo = (next, clientX = null) => {
    const box = outer?.getBoundingClientRect();
    const x = clientX == null || !box ? Math.min(room.w, Math.max(0, player.time.current * px + LEAD_PX - (outer?.scrollLeft || 0))) : clientX - box.left;
    anchor.current = { t: ((outer?.scrollLeft || 0) + x - LEAD_PX) / px, x };
    setScale(Math.max(PX_PER_S[0], Math.min(most, next)));
  };
  useLayoutEffect(() => {
    if (!anchor.current || !outer) return;
    outer.scrollLeft = anchor.current.t * px + LEAD_PX - anchor.current.x;
    anchor.current = null;
  }, [px, outer]);
  const zoomNow = useRef(zoomTo);
  zoomNow.current = zoomTo;
  useEffect(() => {
    if (!outer) return undefined;
    // React's own wheel listener cannot hold back the browser's zoom.
    const wheel = (e) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      zoomNow.current(pxNow.current * zoomAfterWheel(4, e.deltaY, 16) / 4, e.clientX);
    };
    outer.addEventListener("wheel", wheel, { passive: false });
    return () => outer.removeEventListener("wheel", wheel);
  }, [outer]);

  // The playhead is moved without drawing the row again.
  const { subscribe, state: playerState } = player;
  useEffect(() => subscribe((at) => {
    if (!head.current) return;
    const x = at * pxNow.current;
    head.current.style.transform = `translateX(${x}px)`; // the row itself starts LEAD_PX in
    if (outer && playerState.current.playing && (x < outer.scrollLeft || x > outer.scrollLeft + outer.clientWidth - 24)) outer.scrollLeft = Math.max(0, x - 40);
  }), [subscribe, outer, px, clips.length]);

  const timeAt = (clientX) => Math.max(0, (clientX - inner.current.getBoundingClientRect().left) / pxNow.current);
  /** Scrolls the row while something is held near one of its ends. */
  const scrollNear = (clientX) => {
    const box = outer?.getBoundingClientRect();
    if (!box) return;
    if (clientX < box.left + SCROLL_NEAR_PX) outer.scrollLeft -= 14;
    else if (clientX > box.right - SCROLL_NEAR_PX) outer.scrollLeft += 14;
  };

  /** Follows a press until it is let go: `move(event)`, then `done(event)`; Escape or a lost pointer calls `done(null)`. */
  const follow = (e, move, done) => {
    const end = (event) => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", cancel);
      window.removeEventListener("keydown", escape, true);
      done(event);
    };
    const cancel = () => end(null);
    const escape = (event) => {
      if (event.key !== "Escape") return;
      event.stopPropagation();
      end(null);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", cancel);
    window.addEventListener("keydown", escape, true);
  };

  const scrub = (e) => {
    if (e.button !== 0 || !clips.length || !plays) return;
    e.preventDefault();
    const to = (event) => player.seek(Math.min(total, timeAt(event.clientX)));
    to(e);
    follow(e, to, () => {});
  };

  const pickUp = (e, uid) => {
    const clip = clips.find((one) => one.uid === uid);
    if (e.button !== 0 || !clip) return;
    setSelected(clip.uid);
    const from = e.clientX;
    let held = null;
    follow(e, (event) => {
      if (!held && Math.abs(event.clientX - from) < CLICK_PX) return;
      event.preventDefault();
      frozen.current = pxNow.current;
      scrollNear(event.clientX);
      held = { uid: clip.uid, x: event.clientX - from, gap: gapAt(places, timeAt(event.clientX)) };
      setMoving(held);
    }, (event) => {
      frozen.current = null;
      setMoving(null);
      if (event && held) onMove(clip.uid, held.gap);
    });
  };

  const pullEdge = (e, uid, side) => {
    const clip = clips.find((one) => one.uid === uid);
    if (e.button !== 0 || !clip) return;
    e.stopPropagation();
    e.preventDefault();
    setSelected(clip.uid);
    const from = e.clientX;
    let trim;
    let moved = false;
    follow(e, (event) => {
      if (!moved && Math.abs(event.clientX - from) < 2) return;
      moved = true;
      frozen.current = pxNow.current;
      trim = trimEdge(clip, facts, side, (event.clientX - from) / pxNow.current);
      setEdge({ uid: clip.uid, side, trim });
    }, (event) => {
      frozen.current = null;
      setEdge(null);
      if (event && moved) onTrim(clip.uid, trim);
    });
  };

  const removeSelected = useCallback((uid) => {
    if (uid === "song") { onRemoveSong(); setSelected(null); return; }
    const at = clips.findIndex((clip) => clip.uid === uid);
    if (at < 0) return;
    onRemove(uid);
    // The next clip is selected, so Delete can be pressed again.
    setSelected(clips[at + 1]?.uid || clips[at - 1]?.uid || null);
  }, [clips, onRemove, onRemoveSong]);

  const canSplit = (at) => plays && Boolean(splitAt(clips, facts, at));
  const split = () => { if (canSplit(player.time.current)) onSplit(player.time.current); };
  const act = useRef({});
  act.current = { pickUp, pullEdge, remove: removeSelected, openMenu: (e, uid) => { setSelected(uid); menu.open(e, uid); } };

  // Keys go to the timeline while it is the last thing that was pressed on.
  const keys = useRef(null);
  keys.current = (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if ((e.key === "Delete" || e.key === "Backspace") && selected) { e.preventDefault(); removeSelected(selected); }
    else if (e.key.toLowerCase() === "s" && !e.repeat) { e.preventDefault(); split(); }
    else if (e.key === "Escape") setSelected(null);
  };
  useEffect(() => {
    let mine = false;
    const pressed = (e) => { mine = Boolean(root.current?.contains(e.target)); };
    const keyed = (e) => { if (mine && !isTyping(e.target)) keys.current(e); };
    document.addEventListener("pointerdown", pressed, true);
    window.addEventListener("keydown", keyed);
    return () => {
      document.removeEventListener("pointerdown", pressed, true);
      window.removeEventListener("keydown", keyed);
    };
  }, []);

  // ---- Dragged in from the Library card or the computer ----
  const taken = (e) => carriesLibraryItem(e) || carriesTakeClip(e) || Array.from(e.dataTransfer?.types || []).includes("Files");
  const landing = (e) => {
    if (carriesOnlySound(e)) return { song: true };
    return { gap: inner.current ? gapAt(places, timeAt(e.clientX)) : clips.length };
  };
  const over = (e) => {
    if (!taken(e)) return;
    e.preventDefault();
    e.stopPropagation();
    e.dataTransfer.dropEffect = "copy";
    scrollNear(e.clientX);
    const next = landing(e);
    setDropping((was) => (was && was.gap === next.gap && was.song === next.song ? was : next));
  };
  const drop = (e) => {
    if (!taken(e)) return;
    e.preventDefault();
    e.stopPropagation();
    const { gap } = landing(e);
    setDropping(null);
    const items = droppedLibraryItems(e);
    const made = droppedTakeClip(e);
    if (made) onDropTakeClip(made, gap);
    else if (items.length) onDropItems(items, gap);
    else onDropFiles(Array.from(e.dataTransfer.files || []), gap);
  };
  const left = (e) => {
    if (!taken(e)) return;
    e.stopPropagation();
    if (!root.current?.contains(e.relatedTarget)) setDropping(null);
  };
  useEffect(() => {
    const clear = () => setDropping(null);
    window.addEventListener("dragend", clear, true);
    return () => window.removeEventListener("dragend", clear, true);
  }, []);

  // ---- The row ----
  const edgeAt = edge ? clips.findIndex((clip) => clip.uid === edge.uid) : -1;
  const drawn = clips.map((clip, i) => {
    const { start, length } = places[i];
    if (edgeAt < 0 || i < edgeAt) return { start, length };
    const was = partOf(clips[edgeAt], facts);
    const now = partOf({ ...clips[edgeAt], trim: edge.trim }, facts);
    const by = (now[1] - now[0]) - (was[1] - was[0]);
    if (i > edgeAt) return { start: edge.side === "end" ? start + by : start, length };
    // The start's own edge follows the pointer; the clips after it close up when it is let go.
    return { start: edge.side === "start" ? start + now[0] - was[0] : start, length: length + by };
  });
  const gap = moving ? moving.gap : dropping?.gap;
  const lineAt = gap == null ? null : (gap < places.length ? places[gap].start : total) * px + PART_PX / 2;
  const step = tickStep(px);
  const ticks = [];
  for (let at = 0; at * px < width && ticks.length < 400; at += step) ticks.push(at);

  const making = Boolean(work?.busy);
  const canMake = engine === "there" && !making && (work ? work.ready : clips.length > 0) && uploading == null;
  const ink = theme.palette.text.secondary;
  const empty = clips.length === 0;
  const tool = (label, icon, onClick, disabled, extra = {}) => (
    <Tooltip title={label}>
      <span>
        <IconButton size="small" aria-label={label} disabled={disabled} onClick={onClick} {...extra}>{icon}</IconButton>
      </span>
    </Tooltip>
  );

  return (
    <Box ref={root} data-testid="cut-timeline" data-cut-area data-cut-player onDragEnter={over} onDragOver={over} onDragLeave={left} onDrop={drop}
      sx={{ height: "100%", display: "flex", flexDirection: "column", overflow: "hidden", userSelect: "none" }}>
      <Box sx={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 0.5, px: 1, py: 0.5, flexShrink: 0 }}>
        <PlayButton player={player} disabled={!player.total} />
        <PlayTime player={player} testid="cut-timeline-time" />
        <SplitButton player={player} canSplit={canSplit} onSplit={split} />
        {tool(t("videoEditor.timeline.undo"), <UndoIcon fontSize="small" />, onUndo, !canUndo)}
        {tool(t("videoEditor.timeline.zoomOut"), <RemoveIcon fontSize="small" />, () => zoomTo(px / 1.5), empty || px <= PX_PER_S[0])}
        {tool(t("videoEditor.timeline.zoomIn"), <AddIcon fontSize="small" />, () => zoomTo(px * 1.5), empty || px >= most)}
        {scale != null && !empty && (
          <Button size="small" sx={{ textTransform: "none", minWidth: 0 }} onClick={() => { setScale(null); if (outer) outer.scrollLeft = 0; }}>
            {t("videoEditor.timeline.fit")}
          </Button>
        )}
        {!empty && (
          <Box sx={{ display: "flex", alignItems: "center", gap: 0.75, ml: 0.5 }}>
            {tool(t(clipVolume > 0 ? "videoEditor.timeline.muteClips" : "videoEditor.timeline.unmuteClips"),
              clipVolume > 0 ? <VolumeUpIcon fontSize="small" /> : <VolumeOffIcon fontSize="small" />, () => onClipVolume(clipVolume > 0 ? 0 : 1), false)}
            {song && <Level label={t("videoEditor.timeline.clipVolume")} testid="cut-clip-volume" value={clipVolume} onChange={onClipVolume} />}
          </Box>
        )}
        {song && (
          <Box sx={{ display: "flex", alignItems: "center", gap: 0.75, ml: 0.5 }}>
            <Tooltip title={t("videoEditor.timeline.songVolume")}><MusicNoteIcon fontSize="small" sx={{ opacity: 0.7 }} /></Tooltip>
            <Level label={t("videoEditor.timeline.songVolume")} testid="cut-timeline-song-volume" value={song.volume ?? 1} onChange={onSongVolume} />
          </Box>
        )}
        <Box sx={{ flex: 1 }} />
        <Typography variant="caption" noWrap sx={{ opacity: 0.7 }}>{sizeText}</Typography>
        <Button size="small" variant="contained" data-testid="cut-timeline-make" disabled={!canMake} onClick={onMake} sx={{ textTransform: "none", ml: 0.5 }}>
          {t(work?.installing ? "videoEditor.tools.cut.installing" : making ? "videoEditor.tools.cut.rendering" : "videoEditor.tools.cut.render")}
        </Button>
      </Box>
      {making && <LinearProgress variant={work.part == null ? "indeterminate" : "determinate"} value={work.part == null ? undefined : work.part * 100} sx={{ flexShrink: 0 }} />}
      {work?.failed && <Alert severity="error" sx={{ mx: 1, mb: 0.5, py: 0, flexShrink: 0 }}>{work.failed}</Alert>}
      {work?.done && (
        <Alert severity="success" data-testid="cut-timeline-done" sx={{ mx: 1, mb: 0.5, py: 0, flexShrink: 0 }} action={(
          <Box sx={{ display: "flex", flexWrap: "wrap", "& .MuiButton-root": { textTransform: "none", whiteSpace: "nowrap" } }}>
            <Button color="inherit" size="small" onClick={onWatch}>{t("videoEditor.timeline.watch")}</Button>
            <Button color="inherit" size="small" component="a" href={work.done.url} download={work.done.name}>{t("videoEditor.tools.cut.download")}</Button>
            <Button color="inherit" size="small" onClick={onShowInLibrary}>{t("videoEditor.timeline.showInLibrary")}</Button>
          </Box>
        )}>
          {t("videoEditor.timeline.done", { name: work.done.name })}
        </Alert>
      )}
      {uploading != null && (
        <Box sx={{ px: 1, flexShrink: 0 }} data-testid="cut-timeline-uploading">
          <Typography variant="caption">{t("videoEditor.timeline.bringingIn")}</Typography>
          <LinearProgress variant={uploading > 0 && uploading < 100 ? "determinate" : "indeterminate"} value={uploading} />
        </Box>
      )}
      {note && <Alert severity="info" onClose={onCloseNote} sx={{ mx: 1, mb: 0.5, py: 0, flexShrink: 0 }}>{note}</Alert>}
      {engine === "missing" && <Alert severity="info" sx={{ mx: 1, mb: 0.5, py: 0, flexShrink: 0 }}>{t("videoEditor.tools.cut.notInstalled")}</Alert>}
      {mode && (
        <Alert severity="info" data-testid="cut-timeline-mode" sx={{ mx: 1, mb: 0.5, py: 0, flexShrink: 0 }} action={(
          <Button color="inherit" size="small" sx={{ textTransform: "none", whiteSpace: "nowrap" }} onClick={onBackToTimeline}>{t("videoEditor.timeline.asArranged")}</Button>
        )}>
          {t(`videoEditor.timeline.mode.${mode}`)}
        </Alert>
      )}

      <Box ref={setOuter} sx={{ flex: "1 1 0", minHeight: RULER_H + CLIP_MIN_H + (song ? SONG_H : 0) + 8, overflowX: "auto", overflowY: "hidden", position: "relative" }}>
        <Box ref={inner} sx={{ position: "relative", width, ml: `${LEAD_PX}px`, minHeight: "100%" }} onPointerDown={(e) => { if (e.target === e.currentTarget) setSelected(null); }}>
          <Box data-testid="cut-timeline-ruler" onPointerDown={scrub} sx={{ position: "relative", height: RULER_H, borderBottom: 1, borderColor: "divider", cursor: empty ? "default" : "pointer" }}>
            {ticks.map((at) => (
              <Typography key={at} variant="caption" sx={{ position: "absolute", left: at * px, top: 0, pl: 0.5, height: RULER_H, borderLeft: 1, borderColor: "divider", fontSize: "0.65rem", lineHeight: `${RULER_H}px`, color: "text.secondary", pointerEvents: "none" }}>
                {tickLabel(at)}
              </Typography>
            ))}
          </Box>

          <Box role="list" aria-label={t("videoEditor.timeline.clips")} sx={{ position: "relative", height: clipH, mt: 0.5 }} onPointerDown={(e) => { if (e.target === e.currentTarget) setSelected(null); }}>
            {empty && (
              <Box data-testid="cut-timeline-empty" sx={{ position: "absolute", left: 0, top: 0, bottom: 0, width: Math.max(0, room.w - 2 * LEAD_PX), display: "flex", alignItems: "center", justifyContent: "center",
                border: "2px dashed", borderColor: dropping ? "primary.main" : "divider", bgcolor: dropping ? "action.hover" : undefined, borderRadius: 1, px: 2, boxSizing: "border-box", textAlign: "center" }}>
                <Typography variant="body2" color={dropping ? "primary" : "text.secondary"}>{t("videoEditor.timeline.empty")}</Typography>
              </Box>
            )}
            {clips.map((clip, i) => (
              <TimelineClip key={clip.uid} uid={clip.uid} id={clip.id} name={clip.filename} number={i + 1} left={drawn[i].start * px} width={Math.max(3, drawn[i].length * px)}
                height={clipH} seconds={drawn[i].length.toFixed(1)} on={selected === clip.uid} shift={moving?.uid === clip.uid ? moving.x : gap != null && i >= gap ? PART_PX : 0}
                held={moving?.uid === clip.uid} pulled={edge?.uid === clip.uid} still={Boolean(edge)} gone={Boolean(facts[clip.id]?.error)} known={places[i].known} act={act} />
            ))}
          </Box>

          {(song || dropping?.song) && (
            <Box data-testid="cut-timeline-song" data-selected={selected === "song" || undefined}
              onPointerDown={(e) => { setSelected("song"); scrub(e); }}
              sx={{ position: "relative", height: SONG_H, mt: 0.5, overflow: "hidden", borderRadius: 1, boxSizing: "border-box", border: 1, borderColor: selected === "song" || dropping?.song ? "primary.main" : "divider",
                width: empty ? Math.max(0, room.w - 2 * LEAD_PX) : Math.max(140, total * px), bgcolor: dropping?.song ? "action.hover" : undefined }}>
              {song && !empty && <Wave peaks={peaks} offset={0} total={Math.max(total, 140 / px)} color={theme.palette.primary.main} drawn={`${px}|${total}`} />}
              <Box sx={{ position: "absolute", left: 4, top: 2, maxWidth: "calc(100% - 8px)", display: "flex", alignItems: "center", gap: 0.25, px: 0.5, borderRadius: 0.5, bgcolor: "background.paper", opacity: 0.9 }}>
                <MusicNoteIcon sx={{ fontSize: 14, color: ink }} />
                <Typography variant="caption" noWrap sx={{ fontSize: "0.7rem" }}>{song ? song.filename : t("videoEditor.timeline.songHere")}</Typography>
                {song && (
                  <Tooltip title={t("videoEditor.timeline.removeSong")}>
                    <IconButton size="small" aria-label={t("videoEditor.timeline.removeSong")} onPointerDown={(e) => e.stopPropagation()} onClick={() => removeSelected("song")} sx={{ p: 0.25 }}>
                      <CloseIcon sx={{ fontSize: 14 }} />
                    </IconButton>
                  </Tooltip>
                )}
              </Box>
            </Box>
          )}

          {lineAt != null && !(empty && !moving) && (
            <Box data-testid="cut-timeline-line" data-gap={gap} aria-hidden style={{ left: lineAt - 2 }}
              sx={{ position: "absolute", top: RULER_H, height: clipH + 8, width: 4, borderRadius: 1, bgcolor: "primary.main", boxShadow: (th) => `0 0 10px 2px ${th.palette.primary.main}`, zIndex: 8, pointerEvents: "none" }} />
          )}
          {!empty && plays && (
            <Box ref={head} data-testid="cut-timeline-playhead" aria-hidden sx={{ position: "absolute", left: 0, top: 0, bottom: 0, width: 2, ml: "-1px", bgcolor: "error.main", zIndex: 7, pointerEvents: "none",
              "&::before": { content: '""', position: "absolute", top: 0, left: -4, width: 10, height: 10, borderRadius: "0 0 50% 50%", bgcolor: "error.main" } }} />
          )}
        </Box>
      </Box>
      <EntityContextMenu anchorPosition={menu.anchorPosition} onClose={menu.close} actions={menu.payload != null ? [
        { label: t("videoEditor.timeline.split"), disabled: !canSplit(player.time.current), onClick: split },
        ...(actionsOf?.current ? actionsOf.current(menu.payload).filter((action) => action && !action.inList) : [{ label: t("videoEditor.timeline.remove"), icon: <CloseIcon fontSize="small" />, onClick: () => removeSelected(menu.payload) }]),
      ] : []} />
    </Box>
  );
};

export default CutTimeline;
