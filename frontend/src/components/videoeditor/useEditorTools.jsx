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
import { longTakeLibraryClips } from "../../api/longTakeService";
import { loadBoardState, saveBoardState } from "../board/boardState";
import { formatUiError } from "../../utils/uiError";
import { useUiTranslation } from "../../i18n";

// Plain hard cuts at the footage's own size: a cut that looks like its clips.
const PLAIN_STYLE = "straight-cut";
const NEW_CUT = { source: "clips", clips: [], song: null, style: PLAIN_STYLE, frame: "source", barsPerCut: 2 };
const UNDO_STEPS = 20;

/** What the person edits on a cut, without the record of the video made from it. */
export const cutEdits = ({ made: _made, making: _making, ...edits }) => JSON.stringify(edits);

/** Where a take's cut is kept: board keys are lower-case letters, digits and hyphens. */
export const cutStateKey = (takeId) =>
  `board/cut-${String(takeId || "new").toLowerCase().replace(/[^a-z0-9]+/g, "-")}`.slice(0, 46);

/**
 * @param {object|null} take         the open take
 * @param {function} [onPickImage]   (doc) => a library picture was chosen for the take
 */
export default function useEditorTools({ take, onPickImage }) {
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
      .then((saved) => { if (!cancelled) setCutState(saved?.cut ? { ...NEW_CUT, ...saved.cut } : NEW_CUT); })
      .catch(() => { if (!cancelled) setCutState(NEW_CUT); })
      .finally(() => { if (!cancelled) loadedKey.current = stateKey; });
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
    if (loadedKey.current === stateKey && cutEdits(next) !== cutEdits(before)) {
      history.current = [...history.current.slice(-(UNDO_STEPS - 1)), before];
      setCanUndo(true);
    }
    write(next);
  }, [stateKey, write]);

  // Back to the cut before the last edit. The video made, and one being made, stay as they are now.
  const undo = useCallback(() => {
    const before = history.current[history.current.length - 1];
    if (!before) return;
    history.current = history.current.slice(0, -1);
    setCanUndo(history.current.length > 0);
    const now = cutRef.current;
    write({ ...before, made: now.made, making: now.making });
  }, [write]);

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
      onLibraryChanged={refreshLibrary}
      onUndo={undo}
      canUndo={canUndo}
    />
  );
  const captionsCard = (
    <TextOverlayCard videos={captionVideos || library.lists.video.items} loading={captionVideos === null && library.loading} onRendered={refreshLibrary} />
  );

  return { libraryCard, cutCard, captionsCard, addTakeClips, takeClipsBusy, addClip };
}
