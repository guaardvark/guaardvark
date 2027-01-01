// The Cut card of the Video Editor: what is on the timeline (CutTimeline), an
// optional song and a style become one video. Nothing here needs a song or a
// plan: the clips play one after the other, with the song under them unless
// "Cut every" asks for cuts on its bars. "Check the
// cut" asks the arranger for the plan in sentences; "Make the video" renders
// it to an MP4 with a Shotcut project beside it, and adds the video to the
// library. The cut remembers the video made from it (`cut.made`), so it is
// still on the card after a reload, and the render it is waiting for
// (`cut.making`), so a video that finished while the page was away is still
// added. With a song on the cut, the Art Director can arrange the clips
// instead (CutDirector); "Make the video" then renders its arrangement.
// A right-click on a listed clip opens its menu. One that is a clip of the
// open take (`links`) can be made again from there, by itself, and the new
// clip takes its place in the cut.
// The texts on the preview (CutPreview, a card of its own) are drawn into the video after it is
// cut: `made.clean` is the video without them, so moving a text draws the
// texts again and cuts nothing. The project line saves the cut under a name.
import React, { useEffect, useRef, useState } from "react";
import axios from "axios";
import { useNavigate } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  FormControl,
  IconButton,
  InputLabel,
  LinearProgress,
  MenuItem,
  Select,
  Slider,
  Stack,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
} from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import ArrowUpwardIcon from "@mui/icons-material/ArrowUpward";
import ArrowDownwardIcon from "@mui/icons-material/ArrowDownward";
import MusicNoteIcon from "@mui/icons-material/MusicNote";
import ContentCutIcon from "@mui/icons-material/ContentCut";
import UndoIcon from "@mui/icons-material/Undo";
import CutDirector, { directedFor, useCutDirector } from "./CutDirector";
import { ensureVideoEditorService, getEditorTools, installEditorTool, missingToolOf, openInShotcut } from "../../api/videoEditorService";
import { offerNetworkAccess } from "../../api/networkAccess";
import ClipTrim, { trimSeconds } from "./ClipTrim";
import MediaThumb from "./MediaThumb";
import OpenProjectDialog from "./OpenProjectDialog";
import ProjectBar from "./ProjectBar";
import { textsKey } from "./cutProject";
import { clipKeys, insertAt } from "./cutClips";
import { drawCutTexts } from "../../api/videoOverlayService";
import ShareExportButton from "../share/ShareExportButton";
import { uploadDroppedMedia } from "./useExternalDrop";
import { carriesLibraryItem, droppedLibraryItems, startLibraryDrag } from "./LibraryCard";
import { cancelCutJob, CutNotInstalled, cutError, cutFileUrl, cutToLibrary, followCutJob, installCutEngine, isCutServiceDown, libraryFileUrl, openCutInShotcut, submitCutJob } from "../../api/cutService";
import EntityContextMenu from "../common/EntityContextMenu";
import useContextMenu from "../../hooks/useContextMenu";
import { clipLabelKey, nextText } from "../longtake/clips";
import { carriesTakeClip, droppedTakeClip } from "../longtake/takeClipDrag";
import { useUiTranslation } from "../../i18n";

// Bars of the song between cuts; 0 keeps the timeline as arranged, with the song under it.
const BARS = [0, 1, 2, 4];

/** What the arranger is asked for: the take's joined video, or the listed clips with their song. */
export function cutSource(cut, take) {
  if (cut.source === "take" && take?.id) return { kind: "long_take", id: take.id };
  const source = { kind: "library", ids: cut.clips.map((clip) => clip.id) };
  if (cut.clips.some((clip) => clip.trim)) source.ranges = cut.clips.map((clip) => clip.trim || null);
  if (cut.song) source.song_id = cut.song.id;
  return source;
}

/** How loud the clips and the song are, where that is not as they were recorded; null where it is. */
const levelsOf = (cut) => {
  if (cut.source === "take") return null;
  const under = Boolean(cut.song) && !cut.barsPerCut;
  const clips = cut.clipVolume ?? 1;
  const song = under ? cut.song.volume ?? 1 : 1;
  return under || clips !== 1 ? { under, clips, song } : null;
};

const directedKeyOf = (cut) => {
  const directed = directedFor(cut);
  return directed ? `director:${directed.job}${cut.song?.volume != null ? `:${cut.song.volume}` : ""}` : null;
};

/** The part of the cut that decides the plan; a plan made from another one is stale. */
export const cutKey = (cut, take) => {
  const levels = levelsOf(cut);
  return JSON.stringify([cutSource(cut, take), cut.style, cut.frame, cut.song ? cut.barsPerCut : null, ...(levels ? [levels] : [])]);
};

/** The video made from the cut as it stands, or null: see `made` in the card. */
export const madeFor = (cut, take) =>
  (cut.made && cut.made.key === (directedKeyOf(cut) || cutKey(cut, take)) ? cut.made : null);

/** The cut's song set to `doc`. A first song goes under the clips as they are; one that replaces another keeps how that was used. */
export const withSong = (cut, doc) => ({
  song: { id: doc.id, filename: doc.filename, ...(cut.song?.volume != null ? { volume: cut.song.volume } : {}) },
  ...(cut.song ? {} : { barsPerCut: 0 }),
});

const toolName = (tool) => (tool === "melt" ? "melt" : "Shotcut");

const isTyping = (target) => Boolean(target?.closest?.("input, textarea, select, [contenteditable='true']"));

/** Which part of a clip the arrangement kept: a thin strip, filled where it is used from. */
const KeptStrip = ({ ranges }) => {
  const length = Math.max(0, ...(ranges || []).map((range) => range[1]));
  if (!length) return null;
  return (
    <Box data-testid="cut-kept" sx={{ position: "relative", height: 3, ml: 3, mr: 0.5, borderRadius: 1, bgcolor: "action.hover", overflow: "hidden" }}>
      {ranges.map(([from, to]) => (
        <Box key={`${from}-${to}`} sx={{ position: "absolute", top: 0, bottom: 0, left: `${(from / length) * 100}%`, width: `${((to - from) / length) * 100}%`, bgcolor: "success.main", opacity: 0.8 }} />
      ))}
    </Box>
  );
};

const CutCard = ({ cut, setCut, styles, stylesError, take, onAddTakeClips, takeClipsBusy, takeClips = null, links = {}, onMakeClip, onTakeNewest, onLibraryChanged, project = null, onUndo, canUndo, onDropTakeClip, asked = null, onWork, actionsOf = null }) => {
  const { t } = useUiTranslation();
  const navigate = useNavigate();
  // { key, arrange, render, stage, error }: the jobs made for the cut with that key.
  const [work, setWork] = useState({});
  const [busy, setBusy] = useState(null); // "check" | "render" | "starting" | "installing"
  // { downloads, then }: the cut service's packages are missing; `then` is what was asked for.
  const [needsInstall, setNeedsInstall] = useState(null);
  // melt renders the Art Director's arrangement and Shotcut opens a project.
  // `tools` is what the machine has ({ melt, shotcut }: true, false, or null
  // while unknown); `needsTool` ({ tool, message, then }) is a press that was
  // held for one of them, with what it carries on with after the install.
  const [tools, setTools] = useState({ melt: null, shotcut: null });
  const [needsTool, setNeedsTool] = useState(null);
  const [toolBusy, setToolBusy] = useState(null); // "melt" | "shotcut" while it installs
  const [dropping, setDropping] = useState(false);
  const [note, setNote] = useState(null);
  const [trimming, setTrimming] = useState(null); // the uid of the clip whose trim is open
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true; // React mounts a component twice in development
    return () => { alive.current = false; };
  }, []);
  // The list can be edited while a video is being made; what is written afterwards starts from the newest.
  const cutNow = useRef(cut);
  cutNow.current = cut;
  // The render job this card is following.
  const following = useRef(null);
  const director = useCutDirector({ cut, setCut, cutNow });
  const directed = director.directed;

  // A press held for a program carries on right after its install, before the
  // card has drawn again, so the handlers read what is installed from here.
  const toolsNow = useRef(tools);
  const markTools = (patch) => {
    toolsNow.current = { ...toolsNow.current, ...patch };
    setTools(toolsNow.current);
  };
  const readTools = async () => {
    try {
      const found = await getEditorTools();
      if (alive.current) markTools({ melt: Boolean(found.melt?.found), shotcut: Boolean(found.shotcut?.found) });
    } catch {
      // Unknown stays unknown: the request itself still says what is missing.
    }
  };
  useEffect(() => { readTools(); }, []);
  /** Hold a press for a program that is not installed; false when `e` is another refusal. */
  const heldForTool = (e, then) => {
    const tool = missingToolOf(e);
    if (!tool) return false;
    markTools({ [tool]: false });
    setNeedsTool({ tool, message: e.videoEditorMessage || cutError(e), then });
    return true;
  };
  const installTool = async (tool, then) => {
    setToolBusy(tool);
    setNote(null);
    try {
      await installEditorTool(tool);
      if (!alive.current) return;
      markTools({ [tool]: true });
      setNeedsTool(null);
      setToolBusy(null);
      then?.();
    } catch (e) {
      if (!alive.current) return;
      setToolBusy(null);
      // Network Access off: its own prompt offers to turn it on and install again.
      if (!offerNetworkAccess(e, () => installTool(tool, then))) {
        setNeedsTool({ tool, message: e.videoEditorMessage || cutError(e), then, failed: true });
      }
    }
  };

  // Ctrl+Z steps the cut back while the card, the timeline or its preview is the last thing that was pressed on.
  const root = useRef(null);
  const undoNow = useRef(onUndo);
  undoNow.current = onUndo;
  useEffect(() => {
    let mine = false;
    const pressed = (e) => { mine = Boolean(root.current?.contains(e.target) || e.target?.closest?.("[data-cut-area]")); };
    const keyed = (e) => {
      if (!mine || !(e.ctrlKey || e.metaKey) || e.shiftKey || e.key.toLowerCase() !== "z" || isTyping(e.target)) return;
      e.preventDefault();
      undoNow.current?.();
    };
    document.addEventListener("pointerdown", pressed, true);
    window.addEventListener("keydown", keyed);
    return () => {
      document.removeEventListener("pointerdown", pressed, true);
      window.removeEventListener("keydown", keyed);
    };
  }, []);

  // A video belongs to the arrangement it was made from, or to the listed cut.
  const key = directedKeyOf(cut) || cutKey(cut, take);
  const current = work.key === key ? work : {};
  const plan = current.arrange?.result;
  const rendered = current.render?.status === "done" ? current.render : null;
  // { key, job, doc: { id, filename }, project, clean, texts }: the video made from the cut with that key;
  // with texts, `clean` is the library's copy without them and `texts` what was drawn.
  const made = madeFor(cut, take);
  const texts = cut.texts || [];
  const textStale = Boolean(made) && (made.texts || "") !== textsKey(texts);
  const clean = made ? made.clean || made.doc : null;
  const [drawing, setDrawing] = useState(false);
  const [opening, setOpening] = useState(false);
  const style = (styles || []).find((entry) => entry.id === cut.style);
  const fromTake = cut.source === "take";
  const takeJoined = Boolean(take?.final_url);
  const takeHasClips = take?.method === "clips" && (take?.clips?.ready || 0) > 0;
  // An arrangement that placed nothing (its warnings say why) has no video to make.
  const canCut = directed
    ? (directed.result.arrangement?.clips || []).length > 0
    : Boolean(style) && (fromTake ? takeJoined : cut.clips.length > 0);

  const change = (patch) => setCut({ ...cut, ...patch });
  const move = (index, by) => {
    const clips = [...cut.clips];
    const [clip] = clips.splice(index, 1);
    clips.splice(index + by, 0, clip);
    change({ clips });
  };

  // The take's clip a listed file is, as it stands: { position, seg, current, waiting }; null for any other video.
  const segments = take?.plan?.segments || [];
  const takeClipOf = (clip) => {
    const link = takeClips && links[clip.id];
    const position = link ? segments.findIndex((seg) => seg.id === link.clip) : -1;
    return position < 0 ? null
      : { position, seg: segments[position], current: link.current, waiting: Boolean(cut.remaking?.[clip.id]) };
  };
  const clipSays = (of) => {
    const number = of.position + 1;
    if (of.waiting) return t("videoEditor.tools.cut.clipRemaking", { number });
    if (of.seg.state !== "ready") {
      return nextText(t, number, of.seg.next, Boolean(of.seg.url)) || `${t("longTake.clips.clipNumber", { number })}: ${t(clipLabelKey(of.seg.state))}`;
    }
    return of.current ? null : t("videoEditor.tools.cut.clipOlder", { number });
  };
  const menu = useContextMenu();
  const clipActions = (uid) => {
    const index = cut.clips.findIndex((clip) => clip.uid === uid);
    const clip = cut.clips[index];
    if (!clip) return [];
    const of = takeClipOf(clip);
    const make = (run) => () => onMakeClip(clip.id, of.seg.id, of.seg.url, run);
    const held = Boolean(takeClips?.locked);
    return [
      of && !of.current && of.seg.state === "ready" && {
        label: t("videoEditor.tools.cut.useNewer"), onClick: () => onTakeNewest(clip.id, of.seg.id, Number(of.seg.length_s) || null),
      },
      of && takeClips.canMake(of.position) && { label: t("longTake.clips.makeOne"), disabled: held, onClick: make(() => takeClips.make(of.position)) },
      of && takeClips.canRemake(of.position) && { label: t("longTake.clips.redoClip"), disabled: held, onClick: make(() => takeClips.remake(of.position)) },
      of && takeClips.canSetLength(of.position) && { label: t("longTake.clips.changeLength"), disabled: held, onClick: () => takeClips.setLength(of.position) },
      { label: t("videoEditor.tools.cut.trim"), inList: true, dividerBefore: Boolean(of), onClick: () => setTrimming(clip.uid) },
      { label: t("videoEditor.tools.cut.moveUp"), disabled: index === 0, onClick: () => move(index, -1) },
      { label: t("videoEditor.tools.cut.moveDown"), disabled: index === cut.clips.length - 1, onClick: () => move(index, 1) },
      {
        label: t("videoEditor.tools.cut.removeClip"), icon: <CloseIcon fontSize="small" />, dividerBefore: true,
        onClick: () => change({ clips: cut.clips.filter((_c, i) => i !== index) }),
      },
    ];
  };
  // The timeline offers the same menu on its clips.
  if (actionsOf) actionsOf.current = clipActions;

  const arrange = async () => {
    const options = { frame: cut.frame || "source" };
    const levels = levelsOf(cut);
    if (cut.song && !fromTake && cut.barsPerCut) options.bars_per_cut = cut.barsPerCut;
    if (levels?.under) Object.assign(options, { song_use: "under", song_volume: levels.song });
    if (levels) options.clip_volume = levels.clips;
    const queued = await submitCutJob(
      { kind: "arrange", source: cutSource(cut, take), style: cut.style, options },
      () => alive.current && setBusy("starting"),
    );
    return followCutJob(queued.id, null, () => alive.current);
  };

  /** The cut's texts drawn on the finished video `doc`. A failure keeps the video, without them, and says why. */
  const withTexts = async (doc, name) => {
    const now = cutNow.current.texts || [];
    const drawn = textsKey(now);
    if (!drawn) return { doc };
    setDrawing(true);
    try {
      const out = await drawCutTexts({ documentId: doc.id, texts: now, name: t("videoEditor.tools.cut.withTextName", { name }) });
      return { doc: { id: out.id, filename: out.filename }, clean: doc, texts: drawn };
    } catch (e) {
      if (alive.current) setNote(t("videoEditor.tools.cut.textNotDrawn", { why: cutError(e) }));
      return { doc };
    } finally {
      if (alive.current) setDrawing(false);
    }
  };

  // Only the texts changed since the video was made: the cut itself stays as it is.
  const redrawTexts = async () => {
    setBusy("render");
    setNote(null);
    const was = made;
    const { clean: _clean, texts: _texts, ...kept } = was;
    const next = await withTexts(clean, madeName());
    if (!alive.current) return;
    setBusy(null);
    if (cutNow.current.made === was) setCut({ ...cutNow.current, made: { ...kept, ...next } });
    onLibraryChanged?.();
  };

  // The Art Director's arrangement, rendered by the editor service and filed in the library by it.
  const renderDirected = async () => {
    setNote(null);
    if (toolsNow.current.melt === false) {
      setNeedsTool({ tool: "melt", message: t("videoEditor.tools.cut.needsMelt"), then: () => runNow.current("render") });
      return;
    }
    setBusy("render");
    setWork({ key });
    try {
      const out = await director.render(madeName());
      if (!alive.current || directedKeyOf(cutNow.current) !== key) return;
      if (!out.doc) {
        setWork({ key, error: t("videoEditor.tools.cut.notInLibrary", { why: out.video || "" }) });
        return;
      }
      const drawn = await withTexts(out.doc, madeName());
      if (!alive.current || directedKeyOf(cutNow.current) !== key) return;
      setCut({ ...cutNow.current, made: { key, mlt: out.mlt, project: Boolean(out.mlt), ...drawn } });
      onLibraryChanged?.();
    } catch (e) {
      if (alive.current && !heldForTool(e, () => runNow.current("render"))) {
        setWork({ key, error: e.videoEditorMessage || cutError(e) });
      }
    } finally {
      if (alive.current) setBusy(null);
    }
  };

  const run = async (kind) => {
    if (kind === "render" && textStale) {
      await redrawTexts();
      return;
    }
    if (directed) {
      if (kind === "render") await renderDirected();
      return;
    }
    setBusy(kind);
    setNote(null);
    let next = { key, arrange: current.arrange };
    let missing = null;
    try {
      if (next.arrange?.status !== "done") {
        next = { key, arrange: await arrange() };
        if (alive.current) setWork(next);
      }
      const ok = next.arrange?.status === "done" && next.arrange.result?.ok;
      if (kind === "render" && ok) {
        if (alive.current) setBusy("render");
        const queued = await submitCutJob({ kind: "full", from: next.arrange.id });
        following.current = queued.id;
        if (alive.current) setCut({ ...cutNow.current, making: { key, job: queued.id, name: madeName() } });
        const done = await followCutJob(queued.id, (job) => alive.current && setWork({ ...next, render: job }), () => alive.current);
        next = { ...next, render: done };
        if (alive.current) setWork(next);
        if (done.status === "done") await keep(done, { key, job: done.id, name: madeName() });
        else if (alive.current) forget(done.id);
      }
    } catch (e) {
      if (!alive.current) return;
      if (e instanceof CutNotInstalled) missing = { downloads: e.downloads, then: kind };
      else setWork({ ...next, error: cutError(e) });
    } finally {
      following.current = null;
      if (alive.current) setBusy(null);
    }
    // The press gets the packages itself and carries on. The notice says what is fetched, and offers Install again if it fails.
    if (missing && alive.current) {
      setNeedsInstall(missing);
      await install(missing.then);
    }
  };

  // "Make the video" on the timeline is this card's own button. One pressed before the card was on the page waits for it.
  const ready = canCut && !busy && !toolBusy && !director.starting && !director.planning;
  useEffect(() => {
    if (!asked || asked.taken.current === asked.at || !ready) return;
    asked.taken.current = asked.at;
    runNow.current("render");
  }, [asked?.at, ready]);
  const stage = current.render?.progress;
  const part = busy === "render" && !drawing && stage?.total ? stage.done / stage.total : null;
  // Told after every drawing that changed it; filled in below, where the outcome is known.
  const workNow = useRef(null);
  const workTold = useRef("");
  useEffect(() => {
    const now = JSON.stringify(workNow.current);
    if (!onWork || now === workTold.current) return;
    workTold.current = now;
    onWork(workNow.current);
  });
  useEffect(() => () => { workTold.current = ""; onWork?.(null); }, [onWork]);
  // What came of a press on the timeline is brought into view here.
  const outcome = useRef(null);
  const awaited = useRef(false);
  useEffect(() => {
    if (busy) { awaited.current = awaited.current || Boolean(asked && asked.taken.current === asked.at); return; }
    if (awaited.current) outcome.current?.scrollIntoView?.({ block: "nearest" });
    awaited.current = false;
  }, [busy]);

  // Quick render: arrange, then make the video from the arrangement that comes back.
  const [quickFrom, setQuickFrom] = useState(null);
  const runNow = useRef(run);
  runNow.current = run;
  const quickRender = () => {
    director.clearError();
    // Known before the arrangement is made, which is the long part.
    if (toolsNow.current.melt === false) {
      setNeedsTool({ tool: "melt", message: t("videoEditor.tools.cut.needsMelt"), then: () => quickNow.current() });
      return;
    }
    setQuickFrom({ job: directed?.job || "" });
    director.arrange();
  };
  const quickNow = useRef(quickRender);
  quickNow.current = quickRender;
  useEffect(() => {
    if (!quickFrom) return;
    if (director.error) setQuickFrom(null);
    else if (directed && directed.job !== quickFrom.job && !director.planning && !director.starting && !busy) {
      setQuickFrom(null);
      runNow.current("render");
    }
  }, [quickFrom, directed, director.error, director.planning, director.starting, busy]);

  const madeName = () => {
    const title = (take?.title || "").trim();
    return title ? t("videoEditor.tools.cut.madeName", { title }) : t("videoEditor.tools.cut.madeNameUntitled");
  };

  // Written only while the cut on the card is still the one waiting for that job: another take's cut may be open by now.
  const settle = (job, patch) => {
    if (alive.current && cutNow.current.making?.job === job) setCut({ ...cutNow.current, making: undefined, ...patch });
  };
  const forget = (job) => settle(job, {});

  // The finished video goes into the library, and the cut remembers it.
  const keep = async (job, making) => {
    try {
      const doc = await cutToLibrary(job.id, making.name);
      const drawn = alive.current ? await withTexts(doc, making.name) : { doc };
      settle(job.id, { made: { key: making.key, job: job.id, project: Boolean(job.result?.project), ...drawn } });
      if (alive.current) onLibraryChanged?.();
    } catch (e) {
      forget(job.id);
      if (alive.current) setNote(t("videoEditor.tools.cut.notInLibrary", { why: cutError(e) }));
    }
  };

  // A render the page left behind (a reload, another page, another take) is picked up again.
  const waitingFor = cut.making?.job;
  useEffect(() => {
    const making = cutNow.current.making;
    if (!making?.job || following.current === making.job) return;
    following.current = making.job;
    (async () => {
      setBusy("render");
      try {
        const done = await followCutJob(making.job, (job) => alive.current && setWork({ key: making.key, render: job }), () => alive.current);
        if (!alive.current) return;
        setWork({ key: making.key, render: done });
        if (done.status === "done") await keep(done, making);
        else forget(making.job);
      } catch (e) {
        // A stopped service still holds the job; a job that is gone has nothing to add.
        if (!isCutServiceDown(e)) forget(making.job);
      } finally {
        following.current = null;
        if (alive.current) setBusy(null);
      }
    })();
  }, [waitingFor]);

  // The player failed on a kept video: when its library entry was deleted, the cut stops saying it has one.
  const madeGone = async () => {
    const was = cutNow.current.made;
    if (!was?.doc?.id) return;
    try {
      await axios.head(libraryFileUrl(was.doc.id));
    } catch (e) {
      if (e?.response?.status === 404 && alive.current && cutNow.current.made?.doc?.id === was.doc.id) {
        setCut({ ...cutNow.current, made: undefined });
      }
    }
  };

  const install = async (then) => {
    setBusy("installing");
    try {
      await installCutEngine();
      if (!alive.current) return;
      setNeedsInstall(null);
      setBusy(null);
      run(then);
    } catch (e) {
      if (alive.current) {
        setBusy(null);
        if (!offerNetworkAccess(e, () => installNow.current(then))) setNote(cutError(e));
      }
    }
  };
  const installNow = useRef(install);
  installNow.current = install;

  const stop = async () => {
    if (!current.render?.id) return;
    try {
      await cancelCutJob(current.render.id);
    } catch (e) {
      if (alive.current) setNote(cutError(e));
    }
  };

  const shotcut = async () => {
    setNote(null);
    if (toolsNow.current.shotcut === false) {
      setNeedsTool({ tool: "shotcut", message: t("videoEditor.tools.cut.needsShotcut"), then: () => shotcutNow.current() });
      return;
    }
    try {
      if (made?.mlt) {
        // The Art Director's project is opened by the editor service, which is stopped until something asks for it.
        await ensureVideoEditorService(() => alive.current && setNote(t("videoEditor.tools.cut.startingEditor")));
        await openInShotcut(made.mlt);
      } else await openCutInShotcut(made?.job || rendered.id);
      if (alive.current) setNote(t("videoEditor.tools.cut.shotcutOpened"));
    } catch (e) {
      if (!alive.current || heldForTool(e, () => shotcutNow.current())) return;
      if (!offerNetworkAccess(e, () => shotcutNow.current())) setNote(e.videoEditorMessage || cutError(e));
    }
  };
  const shotcutNow = useRef(shotcut);
  shotcutNow.current = shotcut;

  // Files from the desktop go into the library first, then onto the cut.
  const onDrop = async (e) => {
    // Something dragged from the Library card goes on the cut as a click on it does.
    const takeClip = droppedTakeClip(e);
    if (takeClip) {
      e.preventDefault();
      e.stopPropagation();
      onDropTakeClip?.(takeClip);
      return;
    }
    const items = droppedLibraryItems(e);
    if (items.length) {
      e.preventDefault();
      e.stopPropagation();
      const videos = items.filter((item) => item.kind === "video");
      const song = items.find((item) => item.kind === "audio");
      if (videos.length || song) {
        setCut({
          ...cut,
          ...(videos.length ? { source: "clips", clips: insertAt(cut.clips, videos) } : {}),
          ...(song ? withSong(cut, song) : {}),
        });
      }
      return;
    }
    const files = Array.from(e.dataTransfer?.files || []);
    if (!files.length) return;
    e.preventDefault();
    e.stopPropagation();
    setDropping(true);
    setNote(null);
    try {
      const docs = await uploadDroppedMedia(files, { http: axios, autoIndex: false });
      const song = docs.find((doc) => doc.kind === "audio");
      const now = cutNow.current;
      setCut({
        ...now,
        source: "clips",
        clips: insertAt(now.clips, docs.filter((doc) => doc.kind === "video")),
        ...(song ? withSong(now, song) : {}),
      });
      onLibraryChanged?.();
    } catch (err) {
      setNote(cutError(err));
    } finally {
      setDropping(false);
    }
  };
  const hasFiles = (e) => Array.from(e.dataTransfer?.types || []).includes("Files") || carriesLibraryItem(e) || carriesTakeClip(e);
  const dropProps = {
    onDrop,
    onDragOver: (e) => { if (hasFiles(e)) { e.preventDefault(); e.stopPropagation(); } },
    onDragEnter: (e) => { if (hasFiles(e)) e.stopPropagation(); },
    onDragLeave: (e) => { if (hasFiles(e)) e.stopPropagation(); },
  };

  if (styles === null) {
    return <Alert severity="info" sx={{ m: 1.5 }}>{t("videoEditor.tools.cut.notInstalled")}</Alert>;
  }

  // What is shown about a missing program: the press that was held for one,
  // else, before any press, that the Art Director's video cannot be rendered.
  const directorOffered = !fromTake && (Boolean(directed) || (cut.clips.length > 0 && Boolean(cut.song)));
  const toolAsk = needsTool
    || (tools.melt === false && directorOffered ? { tool: "melt", message: t("videoEditor.tools.cut.needsMelt") } : null);

  const failed = current.error
    || (current.arrange && current.arrange.status !== "done" && (current.arrange.error || t("videoEditor.tools.cut.checkFailed")))
    || (current.render && ["failed", "interrupted"].includes(current.render.status) && (current.render.error || t("videoEditor.tools.cut.renderFailed")));
  const progress = current.render?.progress;
  const videoUrl = made ? libraryFileUrl(made.doc.id) : rendered && cutFileUrl(rendered, rendered.result?.out);
  const videoName = made ? made.doc.filename : `${rendered?.result?.name || "cut"}.mp4`;

  workNow.current = {
    ready, busy: Boolean(busy), installing: busy === "installing", part, failed: busy ? null : failed || (needsInstall && note) || null,
    done: made && !busy && !textStale ? { url: videoUrl, name: videoName } : null,
  };
  const keys = clipKeys(cut.clips);
  const keptOf = directed?.result?.kept_ranges_by_clip || {};

  return (
    <Box {...dropProps} ref={root} data-testid="cut-card" sx={{ height: "100%", overflow: "auto", p: 1.5 }}>
      <Stack spacing={1.25}>
        {project && (
          <Box>
            <ProjectBar projectName={project.name} isDirty={project.dirty} isSaving={project.saving} suggestedName={(take?.title || "").trim()}
              onNew={project.onNew} onOpen={() => setOpening(true)} onSave={project.onSave} onSaveAs={project.onSaveAs} onRename={project.onRename} />
            <OpenProjectDialog open={opening} onClose={() => setOpening(false)} onOpenProject={project.onOpen} onDeleted={project.onDeleted} currentId={project.id} />
            {project.error && <Alert severity="error" onClose={project.clearError} sx={{ mt: 0.5 }}>{project.error}</Alert>}
          </Box>
        )}
        <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
          <ToggleButtonGroup size="small" exclusive value={fromTake ? "take" : "clips"}
            onChange={(_e, value) => { if (value) change({ source: value }); }}>
            <ToggleButton value="clips" sx={{ textTransform: "none" }}>{t("videoEditor.tools.cut.fromClips")}</ToggleButton>
            <ToggleButton value="take" disabled={!take} sx={{ textTransform: "none" }}>{t("videoEditor.tools.cut.fromTake")}</ToggleButton>
          </ToggleButtonGroup>
          <Box sx={{ flex: 1 }} />
          <Tooltip title={t("videoEditor.tools.cut.undo")}>
            <span>
              <IconButton size="small" disabled={!canUndo} aria-label={t("videoEditor.tools.cut.undo")} onClick={onUndo}>
                <UndoIcon fontSize="small" />
              </IconButton>
            </span>
          </Tooltip>
        </Box>

        {fromTake ? (
          <Typography variant="body2" sx={{ opacity: 0.8 }}>
            {takeJoined
              ? t("videoEditor.tools.cut.takeSource", { title: take.title || "" })
              : t("videoEditor.tools.cut.takeNotJoined")}
          </Typography>
        ) : (
          <Box>
            {cut.clips.length === 0 && (
              <Typography variant="body2" sx={{ opacity: 0.7 }}>{t("videoEditor.tools.cut.empty")}</Typography>
            )}
            {cut.clips.map((clip, index) => {
              const of = takeClipOf(clip);
              const says = of && clipSays(of);
              return (
              <React.Fragment key={clip.uid}>
              <Box data-testid="cut-clip" onContextMenu={(e) => menu.open(e, clip.uid)} sx={{ display: "flex", alignItems: "center", gap: 0.5, py: 0.25 }}>
                <Typography variant="caption" sx={{ width: 20, opacity: 0.6 }}>{index + 1}</Typography>
                <MediaThumb documentId={clip.id} kind="video" size={28} />
                <Typography variant="body2" noWrap title={clip.filename} sx={{ flex: 1, minWidth: 0 }}>{clip.filename}</Typography>
                {clip.trim && (
                  <Typography variant="caption" noWrap sx={{ opacity: 0.7 }}>
                    {clip.trim[1] !== null
                      ? t("videoEditor.tools.cut.trimRange", { from: trimSeconds(clip.trim[0]), to: trimSeconds(clip.trim[1]) })
                      : t("videoEditor.tools.cut.trimRangeToEnd", { from: trimSeconds(clip.trim[0]) })}
                  </Typography>
                )}
                <Tooltip title={t("videoEditor.tools.cut.trim")}>
                  <IconButton size="small" aria-label={t("videoEditor.tools.cut.trim")} aria-expanded={trimming === clip.uid}
                    color={trimming === clip.uid ? "primary" : "default"}
                    onClick={() => setTrimming(trimming === clip.uid ? null : clip.uid)}>
                    <ContentCutIcon fontSize="inherit" />
                  </IconButton>
                </Tooltip>
                <Tooltip title={t("videoEditor.tools.cut.moveUp")}>
                  <span>
                    <IconButton size="small" disabled={index === 0} aria-label={t("videoEditor.tools.cut.moveUp")} onClick={() => move(index, -1)}>
                      <ArrowUpwardIcon fontSize="inherit" />
                    </IconButton>
                  </span>
                </Tooltip>
                <Tooltip title={t("videoEditor.tools.cut.moveDown")}>
                  <span>
                    <IconButton size="small" disabled={index === cut.clips.length - 1} aria-label={t("videoEditor.tools.cut.moveDown")} onClick={() => move(index, 1)}>
                      <ArrowDownwardIcon fontSize="inherit" />
                    </IconButton>
                  </span>
                </Tooltip>
                <Tooltip title={t("videoEditor.tools.cut.removeClip")}>
                  <IconButton size="small" aria-label={t("videoEditor.tools.cut.removeClip")}
                    onClick={() => change({ clips: cut.clips.filter((_c, i) => i !== index) })}>
                    <CloseIcon fontSize="inherit" />
                  </IconButton>
                </Tooltip>
              </Box>
              {keptOf[keys[index]] && <KeptStrip ranges={keptOf[keys[index]]} />}
              {says && (
                <Typography variant="caption" data-testid="cut-clip-state" color={of.waiting ? "text.secondary" : "warning.main"} sx={{ display: "block", pl: 3 }}>
                  {says}
                </Typography>
              )}
              {trimming === clip.uid && (
                <ClipTrim src={libraryFileUrl(clip.id)} trim={clip.trim || null}
                  onChange={(trim) => change({ clips: cut.clips.map((c) => (c.uid === clip.uid ? { ...c, trim: trim || undefined } : c)) })} />
              )}
              </React.Fragment>
              );
            })}
            <EntityContextMenu anchorPosition={menu.anchorPosition} onClose={menu.close}
              actions={menu.payload != null ? clipActions(menu.payload) : []} />
            {takeHasClips && (
              <Button size="small" variant="outlined" disabled={takeClipsBusy} onClick={onAddTakeClips} sx={{ textTransform: "none", mt: 0.75 }}>
                {t("videoEditor.tools.cut.addTakeClips", { count: take.clips.ready })}
              </Button>
            )}
            <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, mt: 1 }}>
              <MusicNoteIcon fontSize="small" sx={{ opacity: 0.6 }} />
              <Typography variant="body2" noWrap title={cut.song?.filename} sx={{ flex: 1, minWidth: 0, opacity: cut.song ? 1 : 0.7 }}>
                {cut.song ? cut.song.filename : t("videoEditor.tools.cut.noSong")}
              </Typography>
              {cut.song && (
                <Tooltip title={t("videoEditor.tools.cut.removeSong")}>
                  <IconButton size="small" aria-label={t("videoEditor.tools.cut.removeSong")} onClick={() => change({ song: null })}>
                    <CloseIcon fontSize="inherit" />
                  </IconButton>
                </Tooltip>
              )}
            </Box>
          </Box>
        )}
        {dropping && <LinearProgress />}
        {directed && cut.song && (
          <Box sx={{ display: "flex", alignItems: "center", gap: 1.5 }}>
            <Typography variant="caption" sx={{ whiteSpace: "nowrap" }}>{t("videoEditor.options.volume", { percent: Math.round((cut.song.volume ?? 1) * 100) })}</Typography>
            <Slider size="small" data-testid="cut-song-volume" aria-label={t("videoEditor.options.volume", { percent: "" })} value={cut.song.volume ?? 1} min={0} max={1} step={0.05}
              onChange={(_e, volume) => change({ song: { ...cut.song, volume } })} />
          </Box>
        )}

        {!fromTake && <CutDirector cut={cut} change={change} director={director} disabled={Boolean(busy) || Boolean(toolBusy)} onQuickRender={quickRender} />}

        {!directed && <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", rowGap: 1 }}>
          <FormControl size="small" sx={{ minWidth: 170, flex: 1 }}>
            <InputLabel id="cut-style-label">{t("videoEditor.tools.cut.style")}</InputLabel>
            <Select labelId="cut-style-label" label={t("videoEditor.tools.cut.style")} value={style ? cut.style : ""}
              onChange={(e) => change({ style: e.target.value, frame: "source" })}>
              {(styles || []).map((entry) => <MenuItem key={entry.id} value={entry.id}>{entry.name}</MenuItem>)}
            </Select>
          </FormControl>
          <FormControl size="small" sx={{ minWidth: 150, flex: 1 }}>
            <InputLabel id="cut-frame-label">{t("videoEditor.tools.cut.frame")}</InputLabel>
            <Select labelId="cut-frame-label" label={t("videoEditor.tools.cut.frame")} value={cut.frame || "source"}
              onChange={(e) => change({ frame: e.target.value })}>
              <MenuItem value="source">{t("videoEditor.tools.cut.frameSource")}</MenuItem>
              {Object.entries(style?.exports || {}).map(([name, size]) => (
                <MenuItem key={name} value={name}>{`${size.w} x ${size.h}, ${size.fps} fps`}</MenuItem>
              ))}
            </Select>
          </FormControl>
          {cut.song && !fromTake && (
            <FormControl size="small" sx={{ minWidth: 130 }}>
              <InputLabel id="cut-bars-label">{t("videoEditor.tools.cut.bars")}</InputLabel>
              <Select labelId="cut-bars-label" label={t("videoEditor.tools.cut.bars")} value={cut.barsPerCut || 0}
                onChange={(e) => change({ barsPerCut: e.target.value })}>
                {BARS.map((n) => <MenuItem key={n} value={n}>{n ? t("videoEditor.tools.cut.barsEach", { count: n }) : t("videoEditor.tools.cut.barsNone")}</MenuItem>)}
              </Select>
            </FormControl>
          )}
        </Stack>}
        {!directed && style?.summary && <Typography variant="caption" sx={{ opacity: 0.7 }}>{style.summary}</Typography>}

        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          {!directed && (
            <Button size="small" variant="outlined" disabled={!canCut || Boolean(busy)} onClick={() => run("check")}>
              {t("videoEditor.tools.cut.check")}
            </Button>
          )}
          <Button size="small" variant="contained" disabled={!canCut || Boolean(busy) || Boolean(toolBusy) || director.starting || director.planning} onClick={() => run("render")}>
            {t("videoEditor.tools.cut.render")}
          </Button>
          {busy === "render" && current.render?.id && (
            <Button size="small" onClick={stop} sx={{ textTransform: "none" }}>{t("videoEditor.tools.cut.stop")}</Button>
          )}
        </Stack>

        {busy && (
          <Box>
            <Typography variant="caption" sx={{ opacity: 0.8 }}>
              {busy === "installing" ? t("videoEditor.tools.cut.installing")
                : busy === "starting" ? t("videoEditor.tools.cut.starting")
                : drawing ? t("videoEditor.tools.cut.drawingText")
                : busy === "check" ? t("videoEditor.tools.cut.checking")
                : progress?.stage ? `${progress.stage}${progress.total ? ` ${progress.done} / ${progress.total}` : ""}`
                : t("videoEditor.tools.cut.rendering")}
            </Typography>
            <LinearProgress
              variant={busy === "render" && !drawing && progress?.total ? "determinate" : "indeterminate"}
              value={progress?.total ? (100 * progress.done) / progress.total : undefined}
            />
          </Box>
        )}

        {needsInstall && (
          <Alert severity="info" action={busy !== "installing" && (
            <Button color="inherit" size="small" onClick={() => install(needsInstall.then)}>{t("videoEditor.tools.cut.install")}</Button>
          )}>
            {t("videoEditor.tools.cut.needsInstall")} {needsInstall.downloads}
          </Alert>
        )}
        {toolAsk && (
          <Alert
            severity={toolAsk.failed ? "warning" : "info"}
            data-testid={`cut-needs-${toolAsk.tool}`}
            onClose={needsTool && !toolBusy ? () => setNeedsTool(null) : undefined}
            action={(
              <Button color="inherit" size="small" disabled={Boolean(toolBusy)} sx={{ textTransform: "none", whiteSpace: "nowrap" }}
                onClick={() => installTool(toolAsk.tool, toolAsk.then)}>
                {toolBusy ? <CircularProgress size={16} color="inherit" /> : t(toolAsk.tool === "melt" ? "videoEditor.tools.cut.installMelt" : "videoEditor.tools.cut.installShotcut")}
              </Button>
            )}
          >
            {toolAsk.message}
            {toolBusy ? ` ${t("videoEditor.tools.cut.installingTool", { name: toolName(toolBusy) })}` : ""}
          </Alert>
        )}
        <Box ref={outcome} sx={{ display: "flex", flexDirection: "column", gap: 1.25, "&:empty": { display: "none" } }}>
        {stylesError && <Alert severity="error">{stylesError}</Alert>}
        {!busy && current.render?.status === "cancelled" && <Alert severity="info">{t("videoEditor.tools.cut.stopped")}</Alert>}
        {failed && <Alert severity="error">{failed}</Alert>}
        {note && <Alert severity="info" onClose={() => setNote(null)}>{note}</Alert>}

        {plan && (
          <Box>
            {(plan.summary || []).map((sentence) => (
              <Typography key={sentence} variant="body2" sx={{ mb: 0.25 }}>{sentence}</Typography>
            ))}
            {(plan.problems || []).map((problem) => (
              <Alert key={`${problem.where}-${problem.message}`} severity={problem.severity === "warning" ? "warning" : "error"} sx={{ mt: 0.5 }}>
                {problem.say || problem.message}
              </Alert>
            ))}
          </Box>
        )}

        {textStale && !busy && <Alert severity="info">{t("videoEditor.tools.cut.textChanged")}</Alert>}
        {videoUrl && (
          <Box data-testid="cut-made">
            <video src={videoUrl} controls onError={made ? madeGone : undefined} style={{ width: "100%", maxHeight: 280, background: "#000", borderRadius: 4 }} />
            {made && (
              <Tooltip title={t("videoEditor.tools.cut.dragToTake")} placement="bottom-start">
                <Typography variant="caption" draggable data-testid="cut-made-drag"
                  onDragStart={(e) => startLibraryDrag(e, made.doc, "video")}
                  sx={{ display: "block", opacity: 0.7, cursor: "grab" }}>
                  {t("videoEditor.tools.cut.inLibrary", { name: made.doc.filename })}
                </Typography>
              </Tooltip>
            )}
            <Stack direction="row" spacing={1} sx={{ mt: 0.75, flexWrap: "wrap", rowGap: 0.75 }}>
              <Button size="small" variant="outlined" component="a" href={videoUrl} download={videoName}>
                {t("videoEditor.tools.cut.download")}
              </Button>
              {(made ? made.project : rendered.result?.project) && (
                <Tooltip title={made?.texts ? t("videoEditor.tools.cut.shotcutNoText") : ""}>
                  <Button size="small" onClick={shotcut} sx={{ textTransform: "none" }}>{t("videoEditor.tools.cut.shotcut")}</Button>
                </Tooltip>
              )}
              {/* The other shapes are made from the library's copy of the video. */}
              {made && <ShareExportButton source={{ documentId: made.doc.id }} short />}
              {made && (
                <Button size="small" sx={{ textTransform: "none" }} onClick={() => navigate(`/video-to-gif?document=${made.doc.id}`)}>
                  {t("videoEditor.tools.cut.makeGif")}
                </Button>
              )}
            </Stack>
          </Box>
        )}
        </Box>
      </Stack>
    </Box>
  );
};

export default CutCard;
