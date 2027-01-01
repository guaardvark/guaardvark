// The editing cards a page of takes carries beside its own: Library, Cut and
// Captions. The hook holds what the three share (the library's lists, the cut
// being put together) and answers each card's body, so the page only places
// them. The cut is kept per take in the page-state store.
import React, { useCallback, useEffect, useRef, useState } from "react";
import LibraryCard, { useLibraryPages } from "./LibraryCard";
import CutCard from "./CutCard";
import TextOverlayCard from "./TextOverlayCard";
import { cutError, listCutStyles } from "../../api/cutService";
import { listLibraryPage } from "../../api/videoOverlayService";
import { getLongTake, longTakeClipsAmong, longTakeLibraryClips } from "../../api/longTakeService";
import { loadBoardState, saveBoardState } from "../board/boardState";
import { createProject, openProject, renameProject, saveProject } from "../../api/videoEditorService";
import { cutFromProject, cutHasWork, projectFromCut, projectMark } from "./cutProject";
import { formatUiError } from "../../utils/uiError";
import { useUiTranslation } from "../../i18n";

// Plain hard cuts at the footage's own size: a cut that looks like its clips.
const PLAIN_STYLE = "straight-cut";
const NEW_CUT = { source: "clips", clips: [], song: null, texts: [], style: PLAIN_STYLE, frame: "source", barsPerCut: 2 };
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
      : cut.clips.map((clip) => (clip.id === oldId ? { id: doc.id, filename: doc.filename, trim: trimmed(clip.trim) } : clip)),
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
    loadBoardState(stateKey)
      .then((saved) => (saved?.cut ? { ...NEW_CUT, ...saved.cut } : NEW_CUT))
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
      setCut({ ...now, source: "clips", clips: [...now.clips, { id: item.id, filename: item.filename }] });
      setNote(t("videoEditor.tools.library.addedToCut", { name: item.filename }));
    } else if (kind === "audio") {
      setCut({ ...now, song: { id: item.id, filename: item.filename } });
      setNote(t("videoEditor.tools.library.songForCut", { name: item.filename }));
    } else if (onPickImage) {
      setNote(null);
      // The page answers false when the take refused the picture; it shows why itself.
      if ((await onPickImage(item)) !== false) setNote(t("videoEditor.tools.library.pictureToTake", { name: item.filename }));
    }
  }, [setCut, onPickImage, styles, t]);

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
        clips: [...now.clips, ...docs.filter((doc) => !now.clips.some((clip) => clip.id === doc.id))],
      });
      refreshLibrary();
      return true;
    } catch (e) {
      setNote(formatUiError(e));
      throw e;
    } finally {
      setTakeClipsBusy(false);
    }
  }, [takeId, setCut, refreshLibrary]);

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
      setCut({ ...now, source: "clips", clips: [...now.clips, { id: doc.id, filename: doc.filename }] });
    }
    refreshLibrary();
  }, [setCut, refreshLibrary]);

  const libraryCard = (
    <LibraryCard library={library} onPick={pick} note={note} hint={t("videoEditor.tools.library.hint")} />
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
      onUndo={undo}
      canUndo={canUndo}
    />
  );
  const captionsCard = (
    <TextOverlayCard videos={captionVideos || library.lists.video.items} loading={captionVideos === null && library.loading} onRendered={refreshLibrary} />
  );

  return { libraryCard, cutCard, captionsCard, addTakeClips, takeClipsBusy, addClip };
}
