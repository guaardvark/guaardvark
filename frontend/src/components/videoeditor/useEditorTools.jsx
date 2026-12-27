// The editing cards a page of takes carries beside its own: Library, Cut and
// Captions. The hook holds what the three share (the library's lists, the cut
// being put together) and answers each card's body, so the page only places
// them. The cut is kept per take in the page-state store.
import React, { useCallback, useEffect, useRef, useState } from "react";
import LibraryCard, { useLibraryPages } from "./LibraryCard";
import CutCard from "./CutCard";
import TextOverlayCard from "./TextOverlayCard";
import { listCutStyles } from "../../api/cutService";
import { longTakeLibraryClips } from "../../api/longTakeService";
import { loadBoardState, saveBoardState } from "../board/boardState";
import { formatUiError } from "../../utils/uiError";
import { useUiTranslation } from "../../i18n";

// Plain hard cuts at the footage's own size: a cut that looks like its clips.
const PLAIN_STYLE = "walkthrough";
const NEW_CUT = { source: "clips", clips: [], song: null, style: PLAIN_STYLE, frame: "source", barsPerCut: 2 };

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
  const [cut, setCutState] = useState(NEW_CUT);
  const [note, setNote] = useState(null);
  const [takeClipsBusy, setTakeClipsBusy] = useState(false);
  const takeId = take?.id || null;
  const stateKey = cutStateKey(takeId);
  const loadedKey = useRef(null);
  const cutRef = useRef(cut);
  cutRef.current = cut;

  useEffect(() => {
    let cancelled = false;
    listCutStyles()
      .then((found) => { if (!cancelled) setStyles(found); })
      .catch(() => { if (!cancelled) setStyles([]); });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    loadedKey.current = null;
    loadBoardState(stateKey)
      .then((saved) => { if (!cancelled) setCutState(saved?.cut ? { ...NEW_CUT, ...saved.cut } : NEW_CUT); })
      .catch(() => { if (!cancelled) setCutState(NEW_CUT); })
      .finally(() => { if (!cancelled) loadedKey.current = stateKey; });
    return () => { cancelled = true; };
  }, [stateKey]);

  const setCut = useCallback((next) => {
    setCutState(next);
    // Nothing is written until this take's saved cut has been read.
    if (loadedKey.current === stateKey) {
      saveBoardState(stateKey, { cut: next }).catch((err) => console.warn("cut not saved:", err));
    }
  }, [stateKey]);

  const pick = useCallback((item, kind) => {
    const now = cutRef.current;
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
      onPickImage(item);
      setNote(t("videoEditor.tools.library.pictureToTake", { name: item.filename }));
    }
  }, [setCut, onPickImage, t]);

  const addTakeClips = useCallback(async () => {
    if (!takeId) return;
    setTakeClipsBusy(true);
    try {
      const docs = await longTakeLibraryClips(takeId);
      const now = cutRef.current;
      setCut({
        ...now,
        source: "clips",
        clips: [...now.clips, ...docs.filter((doc) => !now.clips.some((clip) => clip.id === doc.id))],
      });
      library.refresh();
    } catch (e) {
      setNote(formatUiError(e));
    } finally {
      setTakeClipsBusy(false);
    }
  }, [takeId, setCut, library.refresh]);

  const libraryCard = (
    <LibraryCard library={library} onPick={pick} note={note} hint={t("videoEditor.tools.library.hint")} />
  );
  const cutCard = (
    <CutCard
      cut={cut}
      setCut={setCut}
      styles={styles}
      take={take}
      onAddTakeClips={addTakeClips}
      takeClipsBusy={takeClipsBusy}
      onLibraryChanged={library.refresh}
    />
  );
  const captionsCard = (
    <TextOverlayCard videos={library.lists.video.items} loading={library.loading} onRendered={library.refresh} />
  );

  return { libraryCard, cutCard, captionsCard };
}
