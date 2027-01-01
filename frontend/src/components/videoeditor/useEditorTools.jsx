// The editing cards a page of takes carries beside its own: Timeline, Preview,
// Library, Cut and Captions. The hook holds what they share (the library's
// lists, the cut being put together and its player) and answers each card's
// body, so the page only places them. The timeline is where clips are
// arranged; the Cut card, the preview and the saved project are views of the
// same cut. The cut is kept per take in the page-state store.
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import axios from "axios";
import LibraryCard, { useLibraryPages } from "./LibraryCard";
import CutCard, { madeFor, withSong } from "./CutCard";
import CutPreview from "./CutPreview";
import CutTimeline from "./CutTimeline";
import FinishedVideo from "./FinishedVideo";
import useCutPlayer, { useVideoLength } from "./useCutPlayer";
import { uploadDroppedMedia } from "./useExternalDrop";
import { directedFor } from "./CutDirector";
import { fillsFrame, frameOf, insertAt, moveTo, placesOf, splitAt, totalOf, withUids } from "./cutClips";
import { sortDropped } from "../longtake/clips";
import TextOverlayCard from "./TextOverlayCard";
import { cutError, libraryFileUrl, listCutStyles } from "../../api/cutService";
import { listLibraryPage, mediaFacts } from "../../api/videoOverlayService";
import { getLongTake, longTakeClipsAmong, longTakeFileUrl, longTakeLibraryClips } from "../../api/longTakeService";
import { loadBoardState, saveBoardState } from "../board/boardState";
import { createProject, openProject, renameProject, saveProject } from "../../api/videoEditorService";
import { cutFromProject, cutHasWork, projectFromCut, projectMark, textsKey } from "./cutProject";
import { formatUiError } from "../../utils/uiError";
import { useUiTranslation } from "../../i18n";

// Plain hard cuts at the footage's own size: a cut that looks like its clips.
const PLAIN_STYLE = "straight-cut";
const NEW_CUT = { source: "clips", clips: [], song: null, texts: [], style: PLAIN_STYLE, frame: "source", barsPerCut: 0 };
const UNDO_STEPS = 20;
// Changes to a text within this long of each other are one edit: a word typed, a slider moved.
const TEXT_EDIT_MS = 1200;

/** What the person edits on a cut, without the records of the video made from it, of the clips being made again and of the project it is saved as. */
export const cutEdits = ({ made: _made, making: _making, remaking: _remaking, project: _project, ...edits }) => JSON.stringify(edits);

/**
 * The cut with library file `oldId` replaced by `doc`, a new version of the same clip. The clip's notes go
 * with it, and its trim as far as the new clip is long enough for it (`lengthS`, seconds).
 */
export const swapCutClip = (cut, oldId, doc, lengthS = null) => {
  const trimmed = (trim) => {
    if (!trim || !(lengthS > 0)) return trim;
    if (trim[0] >= lengthS) return undefined;
    return trim[1] !== null && trim[1] >= lengthS ? (trim[0] > 0 ? [trim[0], null] : undefined) : trim;
  };
  const { [oldId]: note, ...notes } = cut.notes || {};
  return {
    ...cut,
    // The new version may be on the cut already; a file is listed once.
    clips: cut.clips.some((clip) => clip.id === doc.id)
      ? cut.clips.filter((clip) => clip.id !== oldId)
      : cut.clips.map((clip) => (clip.id === oldId ? { ...(clip.uid ? { uid: clip.uid } : {}), id: doc.id, filename: doc.filename, trim: trimmed(clip.trim) } : clip)),
    ...(cut.notes ? { notes: note ? { ...notes, [doc.id]: note } : notes } : {}),
  };
};

/** Where a take's cut is kept: board keys are lower-case letters, digits and hyphens. */
export const cutStateKey = (takeId) =>
  `board/cut-${String(takeId || "new").toLowerCase().replace(/[^a-z0-9]+/g, "-")}`.slice(0, 46);

/**
 * @param {object|null} take         the open take
 * @param {function} [onPickImage]   (doc) => a library picture was chosen for the take
 * @param {object|null} [takeClips]  what a clip of the take can be asked for, by its place in the row:
 *   { locked, canMake, canRemake, canSetLength, make, remake, setLength }; make and remake answer the take, or null when refused
 * @param {function} [onOpenTake]    (id) => show that take; a project saved beside a take opens beside it
 */
export default function useEditorTools({ take, onPickImage, takeClips = null, onOpenTake }) {
  const { t } = useUiTranslation();
  const library = useLibraryPages();
  // undefined while asked, null when this install has no cut engine.
  const [styles, setStyles] = useState(undefined);
  const [stylesError, setStylesError] = useState(null);
  // Captions offers the library's videos whatever the Library card is searching for.
  const [captionVideos, setCaptionVideos] = useState(null);
  const [cut, setCutState] = useState(NEW_CUT);
  const [note, setNote] = useState(null);
  const [takeClipsBusy, setTakeClipsBusy] = useState(false);
  const takeId = take?.id || null;
  const stateKey = cutStateKey(takeId);
  const loadedKey = useRef(null);
  const loading = useRef(Promise.resolve()); // settles once this take's saved cut has been read
  const cutRef = useRef(cut);
  cutRef.current = cut;
  // The cuts before each of the last edits, oldest first; a take's history ends when another take opens.
  const history = useRef([]);
  const [canUndo, setCanUndo] = useState(false);
  const textEditedAt = useRef(0);
  // A project being opened beside another take: put on that take's cut once it is read.
  const arriving = useRef(null); // { key, cut }
  const placeArrived = useRef(null);

  useEffect(() => {
    let cancelled = false;
    listCutStyles()
      .then((found) => { if (!cancelled) setStyles(found); })
      .catch((e) => {
        if (cancelled) return;
        setStyles([]);
        setStylesError(cutError(e));
      });
    return () => { cancelled = true; };
  }, []);

  const loadCaptionVideos = useCallback(() => {
    listLibraryPage("video", { limit: 500 })
      .then((page) => setCaptionVideos(page.items))
      .catch((err) => console.warn("videos for captions not read:", err));
  }, []);
  useEffect(() => { loadCaptionVideos(); }, [loadCaptionVideos]);
  const libraryRefresh = library.refresh;
  const refreshLibrary = useCallback(() => {
    libraryRefresh();
    loadCaptionVideos();
  }, [libraryRefresh, loadCaptionVideos]);

  useEffect(() => {
    let cancelled = false;
    loadedKey.current = null;
    history.current = [];
    setCanUndo(false);
    loading.current = loadBoardState(stateKey)
      .then((saved) => (saved?.cut ? { ...NEW_CUT, ...saved.cut, clips: withUids(saved.cut.clips) } : NEW_CUT))
      .catch(() => NEW_CUT)
      .then((found) => {
        if (cancelled) return;
        cutRef.current = found;
        setCutState(found);
      })
      .finally(() => {
        if (cancelled) return;
        loadedKey.current = stateKey;
        placeArrived.current?.();
      });
    return () => { cancelled = true; };
  }, [stateKey]);

  const write = useCallback((next) => {
    cutRef.current = next;
    setCutState(next);
    // Nothing is written until this take's saved cut has been read.
    if (loadedKey.current === stateKey) {
      saveBoardState(stateKey, { cut: next }).catch((err) => console.warn("cut not saved:", err));
    }
  }, [stateKey]);

  const setCut = useCallback((next) => {
    const before = cutRef.current;
    // An edit can be undone; noting the video made from the cut is not an edit.
    const sameEdit = next.texts !== before.texts && cutEdits({ ...next, texts: null }) === cutEdits({ ...before, texts: null })
      && next.texts?.length === before.texts?.length && Date.now() - textEditedAt.current < TEXT_EDIT_MS;
    textEditedAt.current = next.texts !== before.texts ? Date.now() : 0;
    if (!sameEdit && loadedKey.current === stateKey && cutEdits(next) !== cutEdits(before)) {
      history.current = [...history.current.slice(-(UNDO_STEPS - 1)), before];
      setCanUndo(true);
    }
    write(next);
  }, [stateKey, write]);

  // Back to the cut before the last edit. The video made, and what is being made, stay as they are now.
  const undo = useCallback(() => {
    const before = history.current[history.current.length - 1];
    if (!before) return;
    history.current = history.current.slice(0, -1);
    setCanUndo(history.current.length > 0);
    const now = cutRef.current;
    textEditedAt.current = 0;
    write({
      ...before, made: now.made, making: now.making, remaking: now.remaking,
      // The same project may have been saved since that edit; another one was opened by it.
      project: before.project?.id === now.project?.id ? now.project : before.project,
    });
  }, [write]);

  // ---- The named project the cut is saved as: cut.project = { id, name, mark } ----
  const [saving, setSaving] = useState(false);
  const [projectError, setProjectError] = useState(null);
  const project = cut.project || null;
  const dirty = project ? project.mark !== projectMark(cut) : cutHasWork(cut);
  const ask = useCallback(async (call) => {
    setSaving(true);
    setProjectError(null);
    try {
      return await call();
    } catch (e) {
      setProjectError(e.videoEditorMessage || formatUiError(e));
      return null;
    } finally {
      setSaving(false);
    }
  }, []);
  const saveAs = (name) => ask(async () => {
    const now = cutRef.current;
    const made = await createProject(name, projectFromCut(now, takeId));
    write({ ...cutRef.current, project: { id: made.id, name: made.name, mark: projectMark(now) } });
  });
  const save = () => ask(async () => {
    const now = cutRef.current;
    if (!now.project) return;
    const { id, name } = now.project;
    try {
      const saved = await saveProject(id, projectFromCut(now, takeId));
      write({ ...cutRef.current, project: { id, name: saved.name || name, mark: projectMark(now) } });
    } catch (e) {
      if (e?.response?.status !== 404) throw e;
      // Its file was deleted meanwhile; the work is saved under the same name again.
      const made = await createProject(name, projectFromCut(now, takeId));
      write({ ...cutRef.current, project: { id: made.id, name: made.name, mark: projectMark(now) } });
    }
  });
  const rename = (name) => ask(async () => {
    const now = cutRef.current.project;
    if (!now) return;
    const renamed = await renameProject(now.id, name);
    write({ ...cutRef.current, project: { ...now, name: renamed.name || name } });
  });
  const open = (id) => ask(async () => {
    const found = await openProject(id);
    const meta = found._meta || { id: found.id, name: found.name };
    const opened = { ...NEW_CUT, ...cutFromProject(found) };
    opened.clips = withUids(opened.clips);
    // Work an earlier version kept as an unsaved draft is still unsaved.
    opened.project = { id: meta.id, name: meta.name, mark: meta.isDirty ? "draft" : projectMark(opened) };
    const beside = found.ui?.takeId;
    const there = beside && beside !== takeId && onOpenTake ? await getLongTake(beside).then(() => true, () => false) : false;
    if (there) {
      arriving.current = { key: cutStateKey(beside), cut: opened };
      onOpenTake(beside);
      return;
    }
    // The joined take it was cut from is gone or is not this one: its listed clips are what is left.
    if (beside !== takeId) opened.source = "clips";
    setCut(opened);
    setNote(null);
  });
  placeArrived.current = () => {
    const held = arriving.current;
    if (held?.key !== stateKey) return;
    arriving.current = null;
    setCut(held.cut);
  };
  const startNew = () => {
    setProjectError(null);
    setCut({ ...NEW_CUT });
  };
  const forgetProject = (id) => {
    if (cutRef.current.project?.id === id) write({ ...cutRef.current, project: undefined });
  };

  // Counts what was put on the timeline from elsewhere on the page, which brings it forward.
  const [landed, setLanded] = useState(0);
  const showTimeline = useCallback(() => setLanded((n) => n + 1), []);

  const pick = useCallback(async (item, kind) => {
    const now = cutRef.current;
    if (styles === null && kind !== "image") {
      setNote(t("videoEditor.tools.cut.notInstalled"));
      return;
    }
    if (kind === "video") {
      if (now.clips.some((clip) => clip.id === item.id)) {
        setNote(t("videoEditor.tools.library.alreadyInCut", { name: item.filename }));
        return;
      }
      setCut({ ...now, source: "clips", clips: insertAt(now.clips, [item]) });
      showTimeline();
      setNote(t("videoEditor.tools.library.addedToCut", { name: item.filename }));
    } else if (kind === "audio") {
      setCut({ ...now, ...withSong(now, item) });
      showTimeline();
      setNote(t("videoEditor.tools.library.songForCut", { name: item.filename }));
    } else if (onPickImage) {
      setNote(null);
      // The page answers false when the take refused the picture; it shows why itself.
      if ((await onPickImage(item)) !== false) setNote(t("videoEditor.tools.library.pictureToTake", { name: item.filename }));
    }
  }, [setCut, onPickImage, styles, showTimeline, t]);

  // Answers whether the clips went on: the page's own buttons say so.
  const addTakeClips = useCallback(async () => {
    if (!takeId) return false;
    setTakeClipsBusy(true);
    try {
      const docs = await longTakeLibraryClips(takeId);
      const now = cutRef.current;
      setCut({
        ...now,
        source: "clips",
        clips: insertAt(now.clips, docs.filter((doc) => !now.clips.some((clip) => clip.id === doc.id))),
      });
      showTimeline();
      refreshLibrary();
      return true;
    } catch (e) {
      setNote(formatUiError(e));
      throw e;
    } finally {
      setTakeClipsBusy(false);
    }
  }, [takeId, setCut, refreshLibrary, showTimeline]);

  // Which clips on the cut are clips of the open take: { [library id]: { clip, current } }. Asked again
  // when the cut's list changes and when the take holds other clips than before.
  const [links, setLinks] = useState({});
  const rows = takeClips ? take?.plan?.segments || [] : [];
  const listed = cut.clips.map((clip) => clip.id).join(",");
  const held = rows.map((row) => row.url || "").join("|");
  useEffect(() => {
    if (!takeId || !listed || !held.replace(/\|/g, "")) {
      setLinks({});
      return undefined;
    }
    let cancelled = false;
    longTakeClipsAmong(takeId, listed.split(","))
      .then((found) => { if (!cancelled) setLinks(Object.fromEntries((found || []).map((row) => [row.id, row]))); })
      .catch((err) => { if (!cancelled) { setLinks({}); console.warn("clips of the take not read:", err); } });
    return () => { cancelled = true; };
  }, [takeId, listed, held]);

  /** The clip the take holds now, in place of the earlier version on the cut. */
  const swapping = useRef(new Set());
  const takeNewest = useCallback(async (docId, rowId, lengthS) => {
    if (swapping.current.has(docId)) return;
    swapping.current.add(docId);
    const key = loadedKey.current;
    try {
      const [doc] = await longTakeLibraryClips(takeId, rowId);
      if (loadedKey.current !== key) return; // another take's cut is open by now
      const { [docId]: _done, ...remaking } = cutRef.current.remaking || {};
      if (doc) setCut({ ...swapCutClip(cutRef.current, docId, doc, lengthS), remaking });
      refreshLibrary();
    } catch (e) {
      const { [docId]: _failed, ...remaking } = cutRef.current.remaking || {};
      if (loadedKey.current === key) write({ ...cutRef.current, remaking });
      setNote(formatUiError(e));
    } finally {
      swapping.current.delete(docId);
    }
  }, [takeId, setCut, write, refreshLibrary]);

  // A clip made again from the cut: the cut waits for it, and the new clip takes the old one's place.
  const makeFromCut = useCallback(async (docId, rowId, url, make) => {
    const started = await make();
    if (!started || started.id !== takeId) return;
    write({ ...cutRef.current, remaking: { ...cutRef.current.remaking, [docId]: { clip: rowId, url: url || null, at: started.updated_at || "" } } });
  }, [takeId, write]);

  const waiting = cut.remaking;
  const takeStatus = take?.status;
  const takeUpdated = take?.updated_at || "";
  useEffect(() => {
    // Not before the run ends: a clip whose face changed is made a second time in the same run.
    if (!waiting || takeStatus === "running" || loadedKey.current !== stateKey) return;
    Object.entries(waiting).forEach(([docId, was]) => {
      if (takeUpdated < was.at) return; // the take on the page is from before the run began
      const row = rows.find((seg) => seg.id === was.clip);
      const id = cutRef.current.clips.find((clip) => String(clip.id) === docId)?.id;
      if (row && id != null && row.state === "ready" && row.url && row.url !== was.url) {
        takeNewest(id, was.clip, Number(row.length_s) || null);
      } else {
        // The run ended without a new clip, or the clip left the cut or the take: nothing to wait for.
        const { [docId]: _gone, ...remaking } = cutRef.current.remaking || {};
        write({ ...cutRef.current, remaking });
      }
    });
  }, [waiting, held, takeStatus, takeUpdated, stateKey, rows, takeNewest, write]);

  /** One library video onto the cut's clips: { id, filename }. */
  const addClip = useCallback((doc) => {
    const now = cutRef.current;
    if (!now.clips.some((clip) => clip.id === doc.id)) {
      setCut({ ...now, source: "clips", clips: insertAt(now.clips, [doc]) });
    }
    showTimeline();
    refreshLibrary();
  }, [setCut, refreshLibrary, showTimeline]);

  // ---- The timeline ----
  const clips = cut.clips;
  const [dropNote, setDropNote] = useState(null);
  const [uploading, setUploading] = useState(null); // percent, while files from the computer come in
  // Each file's length, size and rate, asked for once: { [library id]: { seconds, width, height, fps, audio } | { error } }.
  const [facts, setFacts] = useState({});
  const factsAsked = useRef(new Set());
  const files = [...new Set(clips.map((clip) => clip.id))].join(",");
  useEffect(() => {
    const ids = files.split(",").filter((id) => id && !factsAsked.current.has(id));
    if (!ids.length) return;
    ids.forEach((id) => factsAsked.current.add(id));
    mediaFacts(ids)
      .then((found) => setFacts((prev) => ({ ...prev, ...found })))
      .catch((err) => {
        ids.forEach((id) => factsAsked.current.delete(id));
        setDropNote(formatUiError(err));
      });
  }, [files]);


  /** Library videos put in at gap `at` (the end without one) and a library song under them. */
  const putOn = useCallback((videos, song, at = null) => {
    const now = cutRef.current;
    if (!videos.length && !song) return;
    setCut({
      ...now,
      ...(videos.length ? { source: "clips", clips: insertAt(now.clips, videos, at) } : {}),
      ...(song ? withSong(now, song) : {}),
    });
    showTimeline();
  }, [setCut, showTimeline]);

  const leftOut = useCallback((pictures, other, songs) => [
    pictures.length ? t("videoEditor.timeline.noPictures", { names: pictures.join(", ") }) : null,
    other.length ? t("videoEditor.timeline.notMedia", { names: other.join(", ") }) : null,
    songs.length > 1 ? t("videoEditor.timeline.oneSong", { name: songs[0] }) : null,
  ].filter(Boolean).join(" ") || null, [t]);

  const dropItems = useCallback(async (items, at = null) => {
    await loading.current;
    const of = (kind) => items.filter((item) => item.kind === kind);
    setDropNote(leftOut(of("image").map((item) => item.filename), [], of("audio").map((item) => item.filename)));
    putOn(of("video"), of("audio")[0], at);
  }, [putOn, leftOut]);

  // A ready clip of a take: its library file is asked for, then put where it was dropped.
  const dropTakeClip = useCallback(async ({ take: from, clip }, at = null) => {
    await loading.current;
    const key = loadedKey.current;
    const before = at ? cutRef.current.clips[at - 1]?.uid : null;
    setDropNote(null);
    try {
      const docs = await longTakeLibraryClips(from, clip);
      if (loadedKey.current !== key) return;
      const now = cutRef.current.clips.findIndex((one) => one.uid === before);
      putOn(docs, null, at && now >= 0 ? now + 1 : at);
      refreshLibrary();
    } catch (e) {
      setDropNote(formatUiError(e));
    }
  }, [putOn, refreshLibrary]);

  // Files from the computer go into the library first, then where they were dropped.
  const dropFiles = useCallback(async (dropped, at = null) => {
    const { image, audio, video, other } = sortDropped(dropped);
    const says = leftOut(image.map((file) => file.name), other.map((file) => file.name), audio.map((file) => file.name));
    setDropNote(says);
    const taken = Array.from(dropped).filter((file) => video.includes(file) || file === audio[0]);
    if (!taken.length) return;
    await loading.current;
    const key = loadedKey.current;
    // The clip it was dropped after: the list may change while the files come in.
    const before = at == null ? null : cutRef.current.clips[at - 1]?.uid;
    setUploading(0);
    try {
      const docs = await uploadDroppedMedia(taken, { http: axios, autoIndex: false, onProgress: setUploading });
      refreshLibrary();
      if (loadedKey.current !== key) return; // another take's cut is open by now; the files are in the library
      const now = cutRef.current.clips.findIndex((clip) => clip.uid === before);
      putOn(docs.filter((doc) => doc.kind === "video"), docs.find((doc) => doc.kind === "audio"), at ? (now < 0 ? at : now + 1) : at);
    } catch (e) {
      setDropNote(cutError(e));
    } finally {
      setUploading(null);
    }
  }, [putOn, leftOut, refreshLibrary]);

  const editClips = (next) => { if (next) setCut({ ...cutRef.current, source: "clips", clips: next }); };
  const places = useMemo(() => placesOf(clips, facts), [clips, facts]);
  const length = totalOf(places);

  // What the video will be made from, when that is not the timeline as it lies there.
  const directed = directedFor(cut);
  const mode = cut.source === "take" ? "take" : directed ? "directed" : cut.song && cut.barsPerCut ? "bars" : null;
  const backToTimeline = () => setCut({ ...cutRef.current, source: "clips", directed: undefined, barsPerCut: 0 });

  // The player shows the timeline; in the other modes, the video made from the cut once there is one.
  const madeNow = madeFor(cut, take);
  const made = mode ? madeNow : null;
  const clean = made?.clean || made?.doc;
  const wholeUrl = clean ? libraryFileUrl(clean.id) : mode === "take" && take?.final_url ? longTakeFileUrl(take.final_url) : null;
  const wholeLength = useVideoLength(wholeUrl);
  const items = useMemo(() => {
    if (wholeUrl) return wholeLength ? [{ key: wholeUrl, url: wholeUrl, start: 0, length: wholeLength, from: 0 }] : [];
    return clips.map((clip, i) => ({ key: clip.uid, url: libraryFileUrl(clip.id), ...places[i] }));
  }, [wholeUrl, wholeLength, clips, places]);
  const songUrl = cut.song && !wholeUrl ? libraryFileUrl(cut.song.id) : null;
  const player = useCutPlayer({
    items, clipVolume: wholeUrl ? 1 : cut.clipVolume ?? 1, song: songUrl ? { url: songUrl, volume: cut.song.volume ?? 1 } : null,
  });

  const style = (styles || []).find((entry) => entry.id === cut.style);
  const set = style?.exports?.[cut.frame];
  const frame = set ? { width: set.w, height: set.h, fps: set.fps } : frameOf(clips, facts);
  const aspect = frame && !wholeUrl ? frame.width / frame.height : null;
  const [wholeAspect, setWholeAspect] = useState(null);
  useEffect(() => { setWholeAspect(null); }, [wholeUrl]);
  const fits = Object.fromEntries(clips.map((clip) => [clip.uid, fillsFrame(facts[clip.id], aspect)]));
  const sizeText = frame ? t(frame.fps ? "videoEditor.timeline.size" : "videoEditor.timeline.sizeOnly", frame) : "";

  // "Make the video" is the Cut card's: `asked` carries a press to it, and the page brings the card forward.
  const taken = useRef(0);
  const [asked, setAsked] = useState(null);
  const [work, setWork] = useState(null); // { ready, busy, part }: what the Cut card is doing; null while it is not on the page
  const actionsOf = useRef(null);
  const make = () => setAsked((was) => ({ at: (was?.at || 0) + 1, taken }));

  // The preview shows the finished video as soon as there is one, until the cut is played or changed again.
  const finishedDoc = madeNow && (madeNow.texts || "") === textsKey(cut.texts) ? madeNow.doc : null;
  const [watching, setWatching] = useState(null); // the library id of the finished video the preview shows
  const [finished, setFinished] = useState(0);
  const finishedVideo = useRef(null);
  const wasBusy = useRef(false);
  const pausePlayer = player.pause;
  const watch = useCallback(() => {
    if (!finishedDoc) return;
    pausePlayer();
    setWatching(finishedDoc.id);
    setFinished((n) => n + 1);
  }, [finishedDoc?.id, pausePlayer]);
  useEffect(() => {
    if (wasBusy.current && work && !work.busy && work.done) watch();
    wasBusy.current = Boolean(work?.busy);
  }, [work, watch]);
  const nothingFinished = !finishedDoc;
  useEffect(() => { if (nothingFinished) setWatching(null); }, [nothingFinished]);
  const watched = finishedDoc && watching === finishedDoc.id ? finishedDoc : null;
  const showInLibrary = () => {
    library.setQuery(finishedDoc.filename);
    setLibraryKind((was) => ({ kind: "video", at: (was?.at || 0) + 1 }));
  };
  const [libraryKind, setLibraryKind] = useState(null);
  // Playing or scrubbing the timeline brings its own picture back.
  const fromTimeline = (act) => (...args) => { setWatching(null); act(...args); };
  const timelinePlayer = { ...player, toggle: fromTimeline(player.toggle), seek: fromTimeline(player.seek) };
  const togglePlay = () => {
    const el = watched && finishedVideo.current;
    if (!el) player.toggle();
    else if (el.paused) el.play().catch(() => {});
    else el.pause();
  };

  const timelineCard = (
    <CutTimeline
      clips={clips} facts={facts} places={places} song={cut.song} clipVolume={cut.clipVolume ?? 1} player={timelinePlayer}
      plays={!wholeUrl} sizeText={sizeText} mode={mode} onBackToTimeline={backToTimeline}
      engine={styles === null ? "missing" : "there"} work={work} onMake={make}
      uploading={uploading} note={dropNote} onCloseNote={() => setDropNote(null)}
      onDropFiles={dropFiles} onDropItems={dropItems} onDropTakeClip={dropTakeClip} onWatch={watch} onShowInLibrary={showInLibrary}
      onMove={(uid, slot) => editClips(moveTo(cutRef.current.clips, uid, slot))}
      onTrim={(uid, trim) => editClips(cutRef.current.clips.map((clip) => (clip.uid === uid ? { ...clip, trim } : clip)))}
      onSplit={(at) => editClips(splitAt(cutRef.current.clips, facts, at))}
      onRemove={(uid) => editClips(cutRef.current.clips.filter((clip) => clip.uid !== uid))}
      onRemoveSong={() => setCut({ ...cutRef.current, song: null })}
      onSongVolume={(volume) => setCut({ ...cutRef.current, song: { ...cutRef.current.song, volume } })}
      onClipVolume={(clipVolume) => setCut({ ...cutRef.current, clipVolume })}
      onUndo={undo} canUndo={canUndo} actionsOf={actionsOf}
    />
  );
  let previewNote = null;
  if (mode === "take" && !wholeUrl) previewNote = t("videoEditor.tools.cut.takeNotJoined");
  else if (mode && !wholeUrl) previewNote = t("videoEditor.timeline.previewAsArranged");
  else if (made) previewNote = t("videoEditor.timeline.previewMade");
  const previewCard = (
    <>
    {watched && (
      <FinishedVideo key={watched.id} doc={watched} videoRef={finishedVideo} onBack={() => setWatching(null)} onShowInLibrary={showInLibrary} />
    )}
    <CutPreview
      hidden={Boolean(watched)} onWatch={finishedDoc ? watch : undefined}
      player={player} songUrl={songUrl} fits={wholeUrl ? {} : fits} pictureOf={Object.fromEntries(clips.map((clip) => [clip.uid, clip.id]))}
      aspect={aspect || wholeAspect} onShape={wholeUrl ? setWholeAspect : undefined} caption={wholeUrl ? "" : sizeText} note={previewNote}
      empty={items.length ? null : t("videoEditor.timeline.previewEmpty")}
      texts={cut.texts || []} onChange={(texts) => setCut({ ...cutRef.current, texts })}
    />
    </>
  );

  const libraryCard = (
    <LibraryCard library={library} onPick={pick} note={note} hint={t("videoEditor.tools.library.hint")} showKind={libraryKind} />
  );
  const cutCard = (
    <CutCard
      cut={cut}
      setCut={setCut}
      styles={styles}
      stylesError={stylesError}
      take={take}
      onAddTakeClips={addTakeClips}
      takeClipsBusy={takeClipsBusy}
      takeClips={takeClips}
      links={links}
      onMakeClip={makeFromCut}
      onTakeNewest={takeNewest}
      onLibraryChanged={refreshLibrary}
      project={{
        id: project?.id || null, name: project?.name || null, dirty, saving, error: projectError, clearError: () => setProjectError(null),
        onNew: startNew, onOpen: open, onSave: save, onSaveAs: saveAs, onRename: rename, onDeleted: forgetProject,
      }}
      onDropTakeClip={dropTakeClip}
      onUndo={undo}
      canUndo={canUndo}
      asked={asked}
      onWork={setWork}
      actionsOf={actionsOf}
    />
  );
  const captionsCard = (
    <TextOverlayCard videos={captionVideos || library.lists.video.items} loading={captionVideos === null && library.loading} onRendered={refreshLibrary} />
  );

  return {
    libraryCard, cutCard, captionsCard, timelineCard, previewCard, addTakeClips, takeClipsBusy, addClip,
    dropFiles, dropItems, togglePlay, making: asked?.at || 0, landed, finished, inLibrary: libraryKind?.at || 0,
  };
}
