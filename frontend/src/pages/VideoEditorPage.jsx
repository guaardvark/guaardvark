import { useLocation } from "react-router-dom";
// frontend/src/pages/VideoEditorPage.jsx
//
// Bin-driven Video Editor — drop B-roll into the Bin, pick a song, hit Plan,
// the Art Director arranges everything, Render produces a .mlt + .mp4.
// Refine in Shotcut if needed. See plans/video-editor-bin-autoedit-vision.md.
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Box,
  Typography,
  Stack,
  Button,
  IconButton,
  Chip,
  CircularProgress,
  Tooltip,
  Menu,
  MenuItem,
} from "@mui/material";
import {
  PlayArrow as PlayIcon,
  Pause as PauseIcon,
  AutoFixHigh as RenderIcon,
  MovieFilter as VideoIcon,
  AutoAwesome as PlanIcon,
  OpenInNew as ShotcutIcon,
  RocketLaunch as QuickRenderIcon,
} from "@mui/icons-material";
import VerticalIcon from "@mui/icons-material/StayCurrentPortrait";
import ViewQuiltIcon from "@mui/icons-material/ViewQuilt";
import ShareExportDialog from "../components/share/ShareExportDialog";
import PageLayout from "../components/layout/PageLayout";
import { PagePrimaryAction } from "../components/layout/PageStatus";
import { usePageHeaderSlot } from "../components/layout/pageHeaderSlot";
import GpuGateBanner from "../components/common/GpuGateBanner";
import useJobsGate from "../hooks/useJobsGate";
import ProjectBar from "../components/videoeditor/ProjectBar";
import OpenProjectDialog from "../components/videoeditor/OpenProjectDialog";
import MediaLibraryPanel from "../components/videoeditor/MediaLibraryPanel";
import OverlayLayer from "../components/videoeditor/OverlayLayer";
import BinPanel from "../components/videoeditor/BinPanel";
import ArrangementPreview from "../components/videoeditor/ArrangementPreview";
import OptionsPanel from "../components/videoeditor/OptionsPanel";
import TextOverlayCard from "../components/videoeditor/TextOverlayCard";
import PlanStatusPanel from "../components/videoeditor/PlanStatusPanel";
import { usePlanJob } from "../components/videoeditor/usePlanJob";
import { useTimelineHistory } from "../components/videoeditor/useTimelineHistory";
import { normalizeTimeline } from "../components/videoeditor/normalizeTimeline";
import { buildPlanRequest, getKeptRangeDecorations, getPlanInputs } from "../components/videoeditor/buildPlanRequest";
import { listVideoDocuments, listAudioDocuments, listImageDocuments } from "../api/videoOverlayService";
import {
  listStyleRecipes,
  renderArrangement,
  openInShotcut,
  rescanClip,
  getClipHash,
  getVideoEditorErrorMessage,
  getCurrentProject,
  openProject,
  createProject,
  autosaveProjectDraft,
  saveProject,
  saveProjectAs,
  renameProject,
} from "../api/videoEditorService";
import {
  CardBoard,
  TILED,
  fitRows,
  layoutBottom,
  loadBoardState,
  saveBoardState,
  useAvailableHeight,
  useBoardGestures,
  useCardStacking,
} from "../components/board";
import DashboardCardWrapper from "../components/dashboard/DashboardCardWrapper";
import { useLayout, useDashboardWidth } from "../contexts/LayoutContext";
import { useUiTranslation, translate, uiLocale } from "../i18n";

// Bumped whenever DEFAULT_VE_LAYOUT changes shape — a saved layout from an older
// version is discarded so everyone picks up the improved tiling once (otherwise
// a stale, messy hand-dragged layout shadows the default forever).
const LAYOUT_VERSION = 4;

// The header's Layout button. This page's board is a bare CardBoard (tiled edge to edge), so it
// offers the one choice a CardWorkspace menu has here: putting the cards back where they start.
const LayoutMenuButton = ({ onReset }) => {
  const { t } = useUiTranslation();
  const slot = usePageHeaderSlot("actions");
  const [anchor, setAnchor] = useState(null);
  if (!slot) return null;
  return createPortal(
    <>
      <Button
        size="small"
        color="inherit"
        aria-haspopup="menu"
        startIcon={<ViewQuiltIcon fontSize="small" />}
        onClick={(e) => setAnchor(e.currentTarget)}
        sx={{ textTransform: "none", opacity: 0.8, "&:hover": { opacity: 1 } }}
      >
        {t("layout.board.layout")}
      </Button>
      <Menu anchorEl={anchor} open={Boolean(anchor)} onClose={() => setAnchor(null)}>
        <MenuItem onClick={() => { setAnchor(null); onReset(); }}>{t("layout.board.resetLayout")}</MenuItem>
      </Menu>
    </>,
    slot,
  );
};

// Padding of the box the board scrolls in.
const BOARD_BOX_PAD_PX = 4;
// Default card placement on a ~175-col grid (10px units). Three across the top
// (library / preview / properties) and three across the bottom (bin /
// arrangement / text) — the familiar NLE layout, but every card is draggable/resizable.
// Each row's widths sum to COLS_COUNT (175) so there's no right-edge gap, and the
// two row heights fill the ~calc(100vh-96px) canvas.
const DEFAULT_VE_LAYOUT = [
  { i: "media",       x: 0,   y: 0,  w: 32,  h: 46, minW: 16, minH: 14 },
  { i: "preview",     x: 32,  y: 0,  w: 111, h: 46, minW: 30, minH: 14 },
  { i: "options",     x: 143, y: 0,  w: 32,  h: 46, minW: 16, minH: 14 },
  { i: "bin",         x: 0,   y: 46, w: 40,  h: 46, minW: 26, minH: 12 },
  { i: "arrangement", x: 40,  y: 46, w: 85,  h: 46, minW: 26, minH: 12 },
  { i: "text",        x: 125, y: 46, w: 50,  h: 46, minW: 30, minH: 14 },
];
const veCardTitles = () => ({
  media: translate("videoEditor.cards.media"),
  preview: translate("videoEditor.cards.preview"),
  options: translate("videoEditor.cards.options"),
  bin: translate("videoEditor.cards.bin"),
  arrangement: translate("videoEditor.cards.arrangement"),
  text: translate("videoEditor.cards.text"),
});

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

// Initial blank timeline state. Bin holds clips for THIS project; song is
// the master soundtrack. Text overlays are kept for A2+ — currently they
// don't flow through the Plan pipeline.
const _emptyTimeline = () => ({
  // BinClip[]: { clipId, documentId, filename, kind, keptRanges, durationSeconds,
  //              isMasterSong?, volume? }. The master soundtrack is the one audio
  //              clip flagged isMasterSong — there is no separate song slot.
  bin: [],
  textElements: [],
});

const VideoEditorPage = () => {
  const { t } = useUiTranslation();
  const { gpuBlocked, blockReason, blockDetail } = useJobsGate();
  const { timeline, commitTimeline, handleUndo } = useTimelineHistory(_emptyTimeline());
  const videoElRef = useRef(null);
  const [mediaLibrary, setMediaLibrary] = useState([]);
  const [audioLibrary, setAudioLibrary] = useState([]);
  const [imageLibrary, setImageLibrary] = useState([]);
  const [loadingMedia, setLoadingMedia] = useState(false);
  const [selectedItem, setSelectedItem] = useState(null);  // {type, id} for properties panel
  const [previewPlaying, setPreviewPlaying] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [renderResult, setRenderResult] = useState(null);   // { mlt_path, rendered_mp4, documents }
  const [shareOpen, setShareOpen] = useState(false);        // vertical export of the render
  // Plan pipeline state.
  const [scanMode, setScanMode] = useState("both-and");
  const [styleRecipeName, setStyleRecipeName] = useState("Default");
  const [recipes, setRecipes] = useState([]);
  const planJob = usePlanJob();
  const {
    start: startPlan,
    clearResult: clearPlanResult,
    updateClipAnalysis,
    hydrate: hydratePlan,
  } = planJob;

  // --- Named-project state (file-per-project store on the backend). ---
  const [currentProjectId, setCurrentProjectId] = useState(null);
  const [projectName, setProjectName] = useState("Untitled");
  const [isDirty, setIsDirty] = useState(false);
  const [openProjectDialog, setOpenProjectDialog] = useState(false);
  // Always-current id (for guarding in-flight autosave .then callbacks) and a
  // monotonic load token so the latest New/Open/mount-load wins any race.
  const currentIdRef = useRef(null);
  const loadTokenRef = useRef(0);
  useEffect(() => { currentIdRef.current = currentProjectId; }, [currentProjectId]);
  const [error, setError] = useState(null);

  // Director's Notes overrides — keyed by clip_id. Local until next Plan.
  // Each value is a Partial<ClipAnalysis> patch the user has applied on top
  // of the Art Director's output.
  const [clipOverrides, setClipOverrides] = useState({});

  // Quick Render: when true, the next planJob.result triggers a Render
  // automatically. Cleared on completion or error.
  const [quickRenderPending, setQuickRenderPending] = useState(false);

  // --- The cards sit on the shared card board (components/board), tiled edge
  // to edge. Their arrangement is saved to /api/state/video-editor. ---
  const { gridSettings } = useLayout();
  const gridWidth = useDashboardWidth();
  const [layout, setLayout] = useState(DEFAULT_VE_LAYOUT);
  // The arrangement's rows (the default's, or a saved one's when it reaches
  // lower) fill the room under the project bar, so every card is on screen.
  const [boardBox, setBoardBox] = useState(null);
  const boardHeight = useAvailableHeight(boardBox);
  const boardRows = Math.max(layoutBottom(DEFAULT_VE_LAYOUT), layoutBottom(layout));
  const boardFit = fitRows(
    boardHeight - 2 * BOARD_BOX_PAD_PX,
    boardRows,
    gridSettings.CONTAINER_PADDING_PX * TILED.paddingScale,
    gridSettings.CARD_MARGIN_PX * TILED.marginScale,
  );
  const fittedGrid = useMemo(
    () => (boardFit ? { ...gridSettings, ROW_HEIGHT_PX: boardFit.rowHeight } : gridSettings),
    [gridSettings, boardFit?.rowHeight],
  );
  const [cardColors, setCardColors] = useState({});
  const [minimizedCards, setMinimizedCards] = useState({});
  const layoutLoadedRef = useRef(false);
  const stacking = useCardStacking();
  const layoutRef = useRef(layout);
  layoutRef.current = layout;
  const minimizedRef = useRef(minimizedCards);
  minimizedRef.current = minimizedCards;
  const gestures = useBoardGestures(
    useCallback(() => layoutRef.current, []),
    useCallback(() => minimizedRef.current, []),
  );

  // SaveState indicator (same UX as CodeEditor/Dashboard/Documents): a "Saving…/
  // Saved" chip backed by both the layout save and the session (content) save.
  const [isSaving, setIsSaving] = useState(false);
  const [lastSaveTime, setLastSaveTime] = useState(null);
  const sessionLoadedRef = useRef(false);
  const lastSavedSessionRef = useRef(null);

  useEffect(() => {
    let cancelled = false;
    loadBoardState("video-editor")
      .then((saved) => {
        if (cancelled) return;
        if (saved && saved.version === LAYOUT_VERSION && Array.isArray(saved.layout) && saved.layout.length) {
          // Same version: restore it, but drop any card id no longer in the
          // default set and add any new default card the save predates.
          const defaultIds = new Set(DEFAULT_VE_LAYOUT.map((d) => d.i));
          const kept = saved.layout.filter((l) => defaultIds.has(l.i));
          const keptIds = new Set(kept.map((l) => l.i));
          setLayout([...kept, ...DEFAULT_VE_LAYOUT.filter((d) => !keptIds.has(d.i))]);
        }
        // Older/absent version → keep DEFAULT_VE_LAYOUT (discard stale layout).
        if (saved?.cardColors) setCardColors(saved.cardColors);
        if (saved?.minimizedCards) setMinimizedCards(saved.minimizedCards);
      })
      .catch(() => {})
      .finally(() => { if (!cancelled) layoutLoadedRef.current = true; });
    return () => { cancelled = true; };
  }, []);

  const saveLayoutState = useCallback(async (nextLayout, nextColors, nextMin) => {
    if (!layoutLoadedRef.current) return;  // don't clobber saved state on first paint
    setIsSaving(true);
    try {
      await saveBoardState("video-editor", {
        version: LAYOUT_VERSION,
        layout: nextLayout,
        cardColors: nextColors,
        minimizedCards: nextMin,
        lastSaved: new Date().toISOString(),
      });
      setLastSaveTime(new Date());
    } catch (e) {
      console.warn("video-editor layout save failed:", e);
    } finally {
      setIsSaving(false);
    }
  }, []);

  // --- Named-project working state ----------------------------------------
  // The editable subset persisted per project (the layout/card grid stays a
  // separate, GLOBAL state at /api/state/video-editor — not per project).
  const buildEditable = useCallback(() => ({
    timeline,
    scanMode,
    styleRecipeName,
    clipOverrides,
    plan: planJob.result ? { result: planJob.result } : null,
  }), [timeline, scanMode, styleRecipeName, clipOverrides, planJob.result]);

  const applyServerError = useCallback((e, fallback) => {
    setError(e?.videoEditorMessage || getVideoEditorErrorMessage(e, fallback));
  }, []);

  // Load an opened project's payload into editor state (+ restore its cached
  // arrangement so reopening doesn't force a re-Plan). Reseeds the autosave
  // baseline so opening a project is never mistaken for an edit.
  const loadProjectPayload = useCallback((p) => {
    if (p.timeline) commitTimeline(() => normalizeTimeline(p.timeline));
    setScanMode(p.scanMode || "both-and");
    setStyleRecipeName(p.styleRecipeName || "Default");
    setClipOverrides(p.clipOverrides || {});
    if (p.plan?.result) hydratePlan(p.plan.result);
    else clearPlanResult();
    // Don't let a previous project's render output / pending Quick Render bleed
    // across a switch (stale preview + Shotcut target, or a spurious auto-render).
    setRenderResult(null);
    setQuickRenderPending(false);
    const meta = p._meta || { id: p.id, name: p.name, isDirty: false };
    setCurrentProjectId(meta.id || null);
    setProjectName(meta.name || "Untitled");
    setIsDirty(!!meta.isDirty);
    lastSavedSessionRef.current = null;  // re-baseline on next render
  }, [commitTimeline, hydratePlan, clearPlanResult]);

  // On mount: open the current project (migrating the legacy single session if
  // present, else most-recent / fresh Untitled — handled server-side).
  useEffect(() => {
    let cancelled = false;
    const myToken = ++loadTokenRef.current;
    getCurrentProject()
      // Token guard: a slow initial fetch must not clobber a user New/Open that
      // happened while it was in flight.
      .then((p) => { if (!cancelled && p && loadTokenRef.current === myToken) loadProjectPayload(p); })
      .catch((e) => console.warn("video-editor project load failed:", e))
      .finally(() => { if (!cancelled) sessionLoadedRef.current = true; });
    return () => { cancelled = true; };
  }, [loadProjectPayload]);

  // Debounced AUTOSAVE → writes the current project's DRAFT only (never the
  // saved project file). Seeds its own baseline on the first post-load render so
  // opening a project doesn't fire a spurious save or flip the dirty flag.
  useEffect(() => {
    if (!sessionLoadedRef.current || !currentProjectId) return;
    const editable = buildEditable();
    const serialized = JSON.stringify(editable);
    if (lastSavedSessionRef.current === null) {
      lastSavedSessionRef.current = serialized;  // baseline, not an edit
      return;
    }
    if (lastSavedSessionRef.current === serialized) return;  // nothing changed
    // Eagerly mark dirty the moment local state diverges from the baseline — so
    // a discard-confirm or the Save button reflects edits made inside the 800ms
    // debounce window, not just after the autosave round-trip completes.
    setIsDirty(true);
    const pid = currentProjectId;  // target THIS project explicitly (race-safe)
    const t = setTimeout(() => {
      setIsSaving(true);
      autosaveProjectDraft(pid, editable)
        .then(() => {
          // Only update the baseline if we're still on the same project — a
          // switch mid-flight must not poison the newly-opened project's state.
          if (currentIdRef.current === pid) {
            lastSavedSessionRef.current = serialized;
            setLastSaveTime(new Date());
          }
        })
        .catch((e) => console.warn("video-editor autosave failed:", e))
        .finally(() => setIsSaving(false));
    }, 800);
    return () => clearTimeout(t);
  }, [timeline, scanMode, styleRecipeName, clipOverrides, planJob.result, currentProjectId, buildEditable]);

  // --- File-menu handlers (driven by ProjectBar) --------------------------
  const confirmDiscardIfDirty = useCallback(
    () => !isDirty || window.confirm(t("videoEditor.page.discardConfirm")),
    [isDirty],
  );

  const handleProjectNew = useCallback(async () => {
    if (!confirmDiscardIfDirty()) return;
    setError(null);
    const myToken = ++loadTokenRef.current;
    try {
      const p = await createProject("Untitled");
      if (loadTokenRef.current === myToken) {
        loadProjectPayload({ ...p, _meta: { id: p.id, name: p.name, isDirty: false } });
      }
    } catch (e) { applyServerError(e, t("videoEditor.page.createFailed")); }
  }, [confirmDiscardIfDirty, loadProjectPayload, applyServerError]);

  const handleOpenProjectById = useCallback(async (id) => {
    if (!confirmDiscardIfDirty()) return;
    setError(null);
    const myToken = ++loadTokenRef.current;
    try {
      const p = await openProject(id);
      if (loadTokenRef.current === myToken) loadProjectPayload(p);
      setOpenProjectDialog(false);
    } catch (e) { applyServerError(e, t("videoEditor.page.openFailed")); }
  }, [confirmDiscardIfDirty, loadProjectPayload, applyServerError]);

  const handleProjectSave = useCallback(async () => {
    if (!currentProjectId) return;
    setIsSaving(true);
    try {
      const editable = buildEditable();
      const saved = await saveProject(currentProjectId, editable);
      setProjectName(saved.name || projectName);
      setIsDirty(false);
      lastSavedSessionRef.current = JSON.stringify(editable);
      setLastSaveTime(new Date());
    } catch (e) { applyServerError(e, t("videoEditor.page.saveFailed")); }
    finally { setIsSaving(false); }
  }, [currentProjectId, buildEditable, projectName, applyServerError]);

  const handleProjectSaveAs = useCallback(async (name) => {
    if (!currentProjectId) return;
    setError(null);
    try {
      const editable = buildEditable();
      const np = await saveProjectAs(currentProjectId, name, editable);
      setCurrentProjectId(np.id);
      setProjectName(np.name || name);
      setIsDirty(false);
      lastSavedSessionRef.current = JSON.stringify(editable);
      setLastSaveTime(new Date());
    } catch (e) { applyServerError(e, t("videoEditor.page.saveAsFailed")); }
  }, [currentProjectId, buildEditable, applyServerError]);

  const handleProjectRename = useCallback(async (name) => {
    if (!currentProjectId) { setProjectName(name); return; }
    try {
      const r = await renameProject(currentProjectId, name);
      setProjectName(r.name || name);
    } catch (e) { applyServerError(e, t("videoEditor.page.renameFailed")); }
  }, [currentProjectId, applyServerError]);

  // A drag or resize ended: keep where the cards are now.
  const onUserLayoutChange = useCallback((reported, fromDrag) => {
    if (!layoutLoadedRef.current) return;
    const settled = gestures.settle(reported, fromDrag);
    if (!settled) return;
    setLayout(settled);
    saveLayoutState(settled, cardColors, minimizedCards);
  }, [gestures, minimizedCards, cardColors, saveLayoutState]);

  const handleCardColorChange = useCallback((cardId, color) => {
    const next = { ...cardColors, [cardId]: color };
    setCardColors(next);
    saveLayoutState(layout, next, minimizedCards);
  }, [cardColors, layout, minimizedCards, saveLayoutState]);

  const handleResetLayout = useCallback(() => {
    setLayout(DEFAULT_VE_LAYOUT);
    setCardColors({});
    setMinimizedCards({});
    saveLayoutState(DEFAULT_VE_LAYOUT, {}, {});
  }, [saveLayoutState]);

  const handleToggleMinimize = useCallback((cardId) => {
    gestures.beginToggle(cardId);
    const next = { ...minimizedCards, [cardId]: !minimizedCards[cardId] };
    setMinimizedCards(next);
    saveLayoutState(layout, cardColors, next);
  }, [minimizedCards, layout, cardColors, saveLayoutState, gestures]);

  // Pull video + audio + image Documents into the media library. Three
  // tabs in the panel each render their own icon-grid.
  useEffect(() => {
    let cancelled = false;
    setLoadingMedia(true);
    Promise.all([listVideoDocuments(), listAudioDocuments(), listImageDocuments()])
      .then(([videos, audios, images]) => {
        if (!cancelled) {
          setMediaLibrary(videos);
          setAudioLibrary(audios);
          setImageLibrary(images);
        }
      })
      .catch((e) => {
        if (!cancelled) {
          console.error("VideoEditorPage: media list failed:", e);
          setError(t("videoEditor.page.mediaLoadFailed"));
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingMedia(false);
      });
    return () => { cancelled = true; };
  }, []);

  // Click a media item in the library → add it to the project Bin (any kind).
  // (Drag also works; this handles the click affordance.)
  const handleAddMedia = (mediaItem, kind = "video") => {
    commitTimeline((prev) => {
      // Don't double-add — silently skip if already in bin.
      if (prev.bin.some((c) => c.documentId === mediaItem.id)) return prev;
      return {
        ...prev,
        bin: [
          ...prev.bin,
          {
            clipId: `doc${mediaItem.id}`,
            documentId: mediaItem.id,
            filename: mediaItem.filename,
            kind,
            keptRanges: null,
            durationSeconds: null,
          },
        ],
      };
    });
    clearPlanResult();
  };

  // Bin operations — used by BinPanel.
  const handleBinAdd = useCallback((clip) => {
    commitTimeline((prev) => {
      if (prev.bin.some((c) => c.clipId === clip.clipId)) return prev;
      return { ...prev, bin: [...prev.bin, clip] };
    });
    clearPlanResult();
  }, [commitTimeline, clearPlanResult]);

  // Wait for the existing editor project before adding a local Long Take copy.
  const incoming = useLocation().state?.longTakeClip;
  const imported = useRef(null);
  useEffect(() => {
    if (!currentProjectId || !incoming?.id || imported.current === incoming.id) return;
    imported.current = incoming.id;
    handleBinAdd({ clipId: "doc" + incoming.id, documentId: incoming.id, filename: incoming.filename,
      kind: "video", keptRanges: null, durationSeconds: null });
  }, [currentProjectId, incoming, handleBinAdd]);

  const handleBinAddMany = useCallback((clips) => {
    commitTimeline((prev) => {
      const existing = new Set(prev.bin.map((c) => c.clipId));
      const fresh = clips.filter((c) => !existing.has(c.clipId));
      return { ...prev, bin: [...prev.bin, ...fresh] };
    });
    clearPlanResult();
  }, [commitTimeline, clearPlanResult]);

  const handleBinRemove = useCallback((clipId) => {
    commitTimeline((prev) => ({ ...prev, bin: prev.bin.filter((c) => c.clipId !== clipId) }));
    clearPlanResult();
  }, [commitTimeline, clearPlanResult]);

  // Master soundtrack = the one audio bin clip flagged isMasterSong. Toggling
  // one on clears the others (single-flag invariant); Plan reads the flagged clip.
  const handleSetMasterSong = useCallback((clipId, on) => {
    commitTimeline((prev) => ({
      ...prev,
      bin: prev.bin.map((c) =>
        c.clipId === clipId
          ? { ...c, isMasterSong: on }
          : on ? { ...c, isMasterSong: false } : c,
      ),
    }));
    clearPlanResult();
  }, [commitTimeline, clearPlanResult]);

  const handleSetClipVolume = useCallback((clipId, volume) => {
    commitTimeline((prev) => ({
      ...prev,
      bin: prev.bin.map((c) => (c.clipId === clipId ? { ...c, volume } : c)),
    }));
  }, [commitTimeline]);

  const handleDeleteText = (textId) => {
    commitTimeline((prev) => {
      return {
        ...prev,
        textElements: prev.textElements.filter((t) => t.id !== textId),
      };
    });
    if (selectedItem?.type === "text" && selectedItem.id === textId) {
      setSelectedItem(null);
    }
  };



  // Keyboard shortcuts: space toggles play/pause on the preview video,
  // Delete removes the selected text element, Cmd/Ctrl+Z undoes the last
  // mutation. Skipped when the user is typing in an input/textarea so
  // shortcuts don't fight form-field editing.
  useEffect(() => {
    const handleKeyDown = (e) => {
      const target = e.target;
      const isFormField = target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable;
      if (isFormField) return;

      if (e.key === " " || e.code === "Space") {
        e.preventDefault();
        const v = videoElRef.current;
        if (v) {
          // play() rejects with no source loaded or when paused before it starts.
          if (v.paused) v.play()?.catch?.(() => {}); else v.pause();
        }
      } else if (e.key === "Delete" || e.key === "Backspace") {
        if (selectedItem?.type === "text") {
          e.preventDefault();
          handleDeleteText(selectedItem.id);
        }
      } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        handleUndo();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [selectedItem, handleUndo]);

  const handleUpdateText = (textId, patch) => {
    commitTimeline((prev) => ({
      ...prev,
      textElements: prev.textElements.map((t) =>
        t.id === textId ? { ...t, ...patch } : t,
      ),
    }));
  };

  // Preview shows the rendered MP4 if we have one, else the first bin clip
  // (so the user gets *something* to see before Plan/Render).
  const previewVideoUrl = useMemo(() => {
    if (renderResult?.rendered_mp4_doc_id) {
      return `${API_BASE}/files/document/${renderResult.rendered_mp4_doc_id}/download`;
    }
    const first = timeline.bin?.[0];
    if (first?.documentId) {
      return `${API_BASE}/files/document/${first.documentId}/download`;
    }
    return null;
  }, [renderResult, timeline.bin]);

  const selectedText = useMemo(() => {
    if (selectedItem?.type !== "text") return null;
    return timeline.textElements.find((t) => t.id === selectedItem.id) || null;
  }, [selectedItem, timeline.textElements]);

  // Bin-tile warnings: parse planJob.result.warnings and route to the right clip.
  // Warnings come in the shape "filename: rest of message" — match by basename.
  const warningsByClipId = useMemo(() => {
    const map = {};
    const warnings = planJob.result?.warnings || [];
    if (!warnings.length) return map;
    for (const c of timeline.bin) {
      const base = (c.filename || "").split("/").pop();
      if (!base) continue;
      const hit = warnings.find((w) => w.startsWith(base + ":"));
      if (hit) map[c.clipId] = hit.slice(base.length + 1).trim();
    }
    return map;
  }, [planJob.result, timeline.bin]);

  // The merged analysis for the selected bin clip (AI output + local overrides).
  const selectedClipAnalysis = useMemo(() => {
    if (selectedItem?.type !== "bin") return null;
    const analyses = planJob.result?.clip_analyses || [];
    const base = analyses.find((a) => a.clip_id === selectedItem.id);
    if (!base) return null;
    return { ...base, ...(clipOverrides[selectedItem.id] || {}) };
  }, [selectedItem, planJob.result, clipOverrides]);

  const handleClipOverride = useCallback((patch) => {
    if (!selectedItem || selectedItem.type !== "bin") return;
    setClipOverrides((prev) => ({
      ...prev,
      [selectedItem.id]: { ...(prev[selectedItem.id] || {}), ...patch },
    }));
  }, [selectedItem]);

  // Load style recipes once on mount.
  useEffect(() => {
    listStyleRecipes()
      .then(setRecipes)
      .catch((e) => console.warn("recipes load failed:", e));
  }, []);

  // Master soundtrack = the flagged audio bin clip. Plan arranges the VIDEO
  // clips against it; audio/image clips aren't part of the auto-edit material.
  const planInputs = useMemo(() => getPlanInputs(timeline), [timeline]);
  const { masterSong, videoCount, hasMasterSong } = planInputs;
  const canPlan = planInputs.canPlan && !planJob.planning;
  const planDecorationsByClipId = useMemo(
    () => getKeptRangeDecorations(planJob.result),
    [planJob.result],
  );

  const handleScanModeChange = useCallback((next) => {
    setScanMode(next);
    clearPlanResult();
  }, [clearPlanResult]);

  const handleStyleRecipeNameChange = useCallback((next) => {
    setStyleRecipeName(next);
    clearPlanResult();
  }, [clearPlanResult]);

  const handlePlan = useCallback(() => {
    if (!canPlan) return;
    setError(null);
    setRenderResult(null);
    startPlan(buildPlanRequest({
      timeline,
      masterSong,
      scanMode,
      styleRecipeName,
      clipOverrides,
    }));
  }, [canPlan, startPlan, timeline, masterSong, scanMode, styleRecipeName, clipOverrides]);

  const handleQuickRender = useCallback(() => {
    if (!canPlan) return;
    setQuickRenderPending(true);
    handlePlan();
  }, [canPlan, handlePlan]);

  // Re-analyze a single clip: drops cache, re-samples frames, fresh vision pass.
  // The new analysis replaces both the cached value and the current planJob's
  // clip_analyses entry so the UI updates without a full re-Plan.
  const [rescanInFlight, setRescanInFlight] = useState(null);  // clip_id currently being re-analyzed
  const handleReanalyze = useCallback(async () => {
    if (!selectedItem || selectedItem.type !== "bin") return;
    const clip = timeline.bin.find((c) => c.clipId === selectedItem.id);
    if (!clip?.documentId) return;
    setRescanInFlight(clip.clipId);
    setError(null);
    try {
      const res = await rescanClip({
        document_id: clip.documentId,
        style_recipe_name: styleRecipeName,
      });
      // Clear any local override since it'd shadow the fresh AI read.
      setClipOverrides((prev) => {
        const next = { ...prev };
        delete next[clip.clipId];
        return next;
      });
      updateClipAnalysis(clip.clipId, {
        ...res.analysis,
        source_path: selectedClipAnalysis?.source_path || res.analysis?.source_path,
      });
    } catch (e) {
      console.error("rescan failed:", e);
      setError(e.videoEditorMessage || getVideoEditorErrorMessage(e, t("videoEditor.page.reanalyzeFailed")));
    } finally {
      setRescanInFlight(null);
    }
  }, [selectedItem, timeline.bin, styleRecipeName, updateClipAnalysis, selectedClipAnalysis]);

  // Resolve the clip hash for the selected bin clip so DirectorsNotesPanel
  // can build frame-thumbnail URLs. Cached per documentId.
  const [clipHashByDocId, setClipHashByDocId] = useState({});
  const [clipHashFailedByDocId, setClipHashFailedByDocId] = useState({});
  useEffect(() => {
    if (selectedItem?.type !== "bin") return;
    const clip = timeline.bin.find((c) => c.clipId === selectedItem.id);
    if (!clip?.documentId || clipHashByDocId[clip.documentId] || clipHashFailedByDocId[clip.documentId]) return;
    getClipHash({ document_id: clip.documentId })
      .then((h) => h && setClipHashByDocId((prev) => ({ ...prev, [clip.documentId]: h })))
      .catch((e) => {
        setClipHashFailedByDocId((prev) => ({ ...prev, [clip.documentId]: true }));
        console.warn("clip-hash lookup skipped for this clip:", e.videoEditorMessage || e.message);
      });
  }, [selectedItem, timeline.bin, clipHashByDocId, clipHashFailedByDocId]);

  // A2 render: full multi-clip arrangement with per-clip filters + transitions.
  // Plugin synthesizes the .mlt and renders to .mp4 in one synchronous call.
  const handleRender = useCallback(async () => {
    const arr = planJob.result?.arrangement;
    if (!arr || arr.clips.length === 0) {
      setError(t("videoEditor.page.noArrangement"));
      return;
    }
    setRendering(true);
    setError(null);
    try {
      const res = await renderArrangement({
        arrangement: arr,
        song_document_id: masterSong?.documentId,
        audio_volume: masterSong?.volume ?? 1.0,
        song_duration_seconds: planJob.result?.song?.duration_seconds,
        render_mp4: true,
      });
      setRenderResult(res);
    } catch (e) {
      console.error("render failed:", e);
      setError(e.videoEditorMessage || getVideoEditorErrorMessage(e, t("videoEditor.page.renderFailed")));
    } finally {
      setRendering(false);
    }
  }, [planJob.result, masterSong]);

  // Quick Render: when planJob lands with a result and we're pending, chain into Render.
  useEffect(() => {
    if (!quickRenderPending) return;
    if (planJob.result && !planJob.planning && !rendering) {
      setQuickRenderPending(false);
      handleRender();
    } else if (planJob.error) {
      setQuickRenderPending(false);
    }
  }, [quickRenderPending, planJob.result, planJob.planning, planJob.error, rendering, handleRender]);

  const handleOpenInShotcut = useCallback(async () => {
    if (!renderResult?.mlt_path) return;
    try {
      await openInShotcut(renderResult.mlt_path);
    } catch (e) {
      console.error("openInShotcut failed:", e);
      setError(e.videoEditorMessage || getVideoEditorErrorMessage(e, t("videoEditor.page.shotcutFailed")));
    }
  }, [renderResult]);

  // HTML5 drag-and-drop. dataTransfer carries the media-library row id +
  // kind so BinPanel knows what kind of media is being dropped.
  const handleDragStartMedia = (e, mediaItem, kind) => {
    e.dataTransfer.setData("application/json", JSON.stringify({ id: mediaItem.id, kind, filename: mediaItem.filename }));
    e.dataTransfer.effectAllowed = "copy";
  };

  // A rendered caption is a new video Document: pull it into the media list.
  const handleTextRendered = useCallback(() => {
    listVideoDocuments().then(setMediaLibrary).catch((e) => {
      console.error("VideoEditorPage: media refresh failed:", e);
    });
  }, []);

  // Each card's body. The card chrome (title bar, drag handle, minimize, color)
  // comes from DashboardCardWrapper — these just fill the card.
  const renderCardBody = (cardId) => {
    switch (cardId) {
      case "media":
        return (
          <MediaLibraryPanel
            videos={mediaLibrary}
            audios={audioLibrary}
            images={imageLibrary}
            loading={loadingMedia}
            onItemClick={(item, kind) => handleAddMedia(item, kind)}
            onItemDragStart={handleDragStartMedia}
          />
        );

      case "preview":
        return (
          <Box sx={{ display: "flex", flexDirection: "column", height: "100%", minHeight: 0 }}>
            <Box sx={{ position: "relative", flex: 1, minHeight: 0, bgcolor: "#000", display: "flex", alignItems: "center", justifyContent: "center", overflow: "hidden", borderRadius: 1 }}>
              {previewVideoUrl ? (
                <video
                  ref={videoElRef}
                  src={previewVideoUrl}
                  controls
                  onPlay={() => setPreviewPlaying(true)}
                  onPause={() => setPreviewPlaying(false)}
                  style={{ maxWidth: "100%", maxHeight: "100%", display: "block" }}
                />
              ) : (
                <Stack spacing={1} sx={{ alignItems: "center", color: "rgba(255,255,255,0.5)" }}>
                  <VideoIcon sx={{ fontSize: 48 }} />
                  <Typography variant="caption">{t("videoEditor.page.previewEmpty")}</Typography>
                </Stack>
              )}

              {/* Text overlays — drag to reposition. */}
              <OverlayLayer
                textElements={timeline.textElements}
                selectedTextId={selectedItem?.type === "text" ? selectedItem.id : null}
                onSelectText={(id) => setSelectedItem({ type: "text", id })}
                onMoveText={(id, x, y) => commitTimeline((prev) => ({
                  ...prev,
                  textElements: prev.textElements.map(t => t.id === id ? { ...t, x, y } : t)
                }))}
              />
            </Box>

            <Box sx={{ mt: 1 }}>
              <PlanStatusPanel
                planJob={planJob}
                canPlan={canPlan}
                videoCount={videoCount}
                hasMasterSong={hasMasterSong}
                warnings={planJob.result?.warnings || []}
                compact
              />
            </Box>

            <GpuGateBanner gpuBlocked={gpuBlocked} blockReason={blockReason} blockDetail={blockDetail} />

            {/* Toolbar under the preview — play, save state, Open in Shotcut (Plan and Render are in the page header) */}
            <Stack
              direction="row"
              spacing={1}
              useFlexGap
              sx={{ alignItems: "center", flexWrap: "wrap", pt: 1, mt: 1, borderTop: 1, borderColor: "divider" }}
            >
              <IconButton onClick={() => setPreviewPlaying(!previewPlaying)} size="small" className="non-draggable">
                {previewPlaying ? <PauseIcon /> : <PlayIcon />}
              </IconButton>
              {(isSaving || lastSaveTime) && (
                <Tooltip title={isSaving ? t("videoEditor.project.saving") : t("videoEditor.page.lastSaved", { time: lastSaveTime?.toLocaleTimeString?.(uiLocale()) || "" })}>
                  <Chip
                    label={isSaving ? t("videoEditor.project.saving") : t("videoEditor.project.saved")}
                    size="small"
                    color={isSaving ? "primary" : "success"}
                    className="non-draggable"
                    sx={{ fontSize: "0.6rem", height: 18, "& .MuiChip-label": { px: 0.75, py: 0 } }}
                  />
                </Tooltip>
              )}
              <Box sx={{ flexGrow: 1 }} />
              {renderResult?.rendered_mp4_doc_id && (
                <Button
                  size="small"
                  variant="text"
                  startIcon={<VerticalIcon />}
                  onClick={() => setShareOpen(true)}
                >
                  {t("share.export.openShort")}
                </Button>
              )}
              {renderResult?.mlt_path && (
                <Tooltip title={t("videoEditor.page.shotcutTooltip")}>
                  <Button size="small" variant="text" startIcon={<ShotcutIcon />} onClick={handleOpenInShotcut}>
                    Shotcut
                  </Button>
                </Tooltip>
              )}
            </Stack>
          </Box>
        );

      case "options": {
        const selectedClip = selectedItem?.type === "bin"
          ? timeline.bin.find((c) => c.clipId === selectedItem.id) || null
          : null;
        return (
          <OptionsPanel
            selectedItem={selectedItem}
            selectedClip={selectedClip}
            selectedClipAnalysis={selectedClipAnalysis}
            selectedText={selectedText}
            scanMode={scanMode}
            setScanMode={handleScanModeChange}
            styleRecipeName={styleRecipeName}
            setStyleRecipeName={handleStyleRecipeNameChange}
            recipes={recipes}
            planning={planJob.planning}
            onClipOverride={handleClipOverride}
            onReanalyze={handleReanalyze}
            rescanning={rescanInFlight === selectedItem?.id}
            clipHash={selectedClip?.documentId ? clipHashByDocId[selectedClip.documentId] : null}
            onSetMasterSong={handleSetMasterSong}
            onSetVolume={handleSetClipVolume}
            onUpdateText={handleUpdateText}
            onDeleteText={handleDeleteText}
            error={error}
            planError={planJob.error}
          />
        );
      }

      case "bin":
        return (
          <BinPanel
            binClips={timeline.bin}
            selectedClipId={selectedItem?.type === "bin" ? selectedItem.id : null}
            onSelect={(id) => setSelectedItem({ type: "bin", id })}
            onAdd={handleBinAdd}
            onAddMany={handleBinAddMany}
            onRemove={handleBinRemove}
            warningsByClipId={warningsByClipId}
            planDecorationsByClipId={planDecorationsByClipId}
          />
        );

      case "arrangement":
        return (
          <Box sx={{ display: "flex", flexDirection: "column", height: "100%", minHeight: 0 }}>
            <PlanStatusPanel
              planJob={planJob}
              canPlan={canPlan}
              videoCount={videoCount}
              hasMasterSong={hasMasterSong}
              warnings={planJob.result?.warnings || []}
            />
            <Box sx={{ flex: 1, overflow: "auto" }}>
              <ArrangementPreview arrangement={planJob.result?.arrangement} />
            </Box>
          </Box>
        );

      case "text":
        return (
          <TextOverlayCard
            videos={mediaLibrary}
            loading={loadingMedia}
            onRendered={handleTextRendered}
          />
        );

      default:
        return null;
    }
  };

  return (
    <PageLayout title={t("videoEditor.page.title")} subtitle={t("videoEditor.page.subtitle")}>
      <PagePrimaryAction>
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <Tooltip title={t("videoEditor.page.planTooltip")}>
            <span>
              <Button
                size="small"
                variant="outlined"
                startIcon={planJob.planning ? <CircularProgress size={16} /> : <PlanIcon />}
                onClick={handlePlan}
                disabled={!canPlan}
              >
                {planJob.planning && !quickRenderPending
                  ? t("videoEditor.page.planning", { percent: Math.round((planJob.progress || 0) * 100) })
                  : t("videoEditor.page.plan")}
              </Button>
            </span>
          </Tooltip>
          <Tooltip title={t("videoEditor.page.quickRenderTooltip")}>
            <span>
              <Button
                size="small"
                variant="outlined"
                color="secondary"
                startIcon={
                  (planJob.planning || rendering) && quickRenderPending
                    ? <CircularProgress size={18} color="inherit" />
                    : <QuickRenderIcon />
                }
                onClick={handleQuickRender}
                disabled={!canPlan || rendering || quickRenderPending || gpuBlocked}
              >
                {quickRenderPending
                  ? (rendering ? t("videoEditor.page.rendering") : t("videoEditor.page.planning", { percent: Math.round((planJob.progress || 0) * 100) }))
                  : t("videoEditor.page.quickRender")}
              </Button>
            </span>
          </Tooltip>
          <Tooltip title={planJob.result ? t("videoEditor.page.renderTooltip") : t("videoEditor.page.planFirst")}>
            <span>
              <Button
                size="small"
                variant="contained"
                startIcon={rendering ? <CircularProgress size={18} color="inherit" /> : <RenderIcon />}
                onClick={handleRender}
                disabled={!planJob.result || rendering || quickRenderPending || gpuBlocked}
              >
                {rendering ? t("videoEditor.page.rendering") : t("videoEditor.page.render")}
              </Button>
            </span>
          </Tooltip>
        </Stack>
      </PagePrimaryAction>
      <LayoutMenuButton onReset={handleResetLayout} />
      {/* Project File menu (New/Open/Save/Save As/Rename) + dirty indicator.
          Named projects persist per-project; the card layout below stays global. */}
      <ProjectBar
        projectName={projectName}
        isDirty={isDirty}
        isSaving={isSaving}
        onNew={handleProjectNew}
        onOpen={() => setOpenProjectDialog(true)}
        onSave={handleProjectSave}
        onSaveAs={handleProjectSaveAs}
        onRename={handleProjectRename}
      />
      <OpenProjectDialog
        open={openProjectDialog}
        onClose={() => setOpenProjectDialog(false)}
        onOpenProject={handleOpenProjectById}
        currentId={currentProjectId}
      />
      {/* Drag a card by its title bar, resize it from any edge, double-click
          the bar to minimize. */}
      <Box
        ref={setBoardBox}
        sx={{
          height: boardHeight > 0 ? `${boardHeight}px` : "calc(100vh - 136px)",
          overflow: "auto",
          p: `${BOARD_BOX_PAD_PX}px`,
        }}
      >
        <CardBoard
          fitWidth
          width={gridWidth}
          grid={fittedGrid}
          spacing={TILED}
          // A card dragged below the last row would add rows, and every card would shrink to fit them.
          maxRows={boardFit ? boardRows : undefined}
          layout={layout}
          minimized={minimizedCards}
          stacking={stacking}
          dragHandle=".card-header-buttons"
          onDragStart={gestures.onDragStart}
          onDragStop={(reported) => onUserLayoutChange(reported, true)}
          onResizeStop={(reported) => onUserLayoutChange(reported, false)}
          renderCard={(item, isMinimized) => (
            <DashboardCardWrapper
              id={item.i}
              title={veCardTitles()[item.i] || item.i}
              cardColor={cardColors[item.i]}
              onCardColorChange={(c) => handleCardColorChange(item.i, c)}
              isMinimized={isMinimized}
              onToggleMinimize={() => handleToggleMinimize(item.i)}
            >
              {renderCardBody(item.i)}
            </DashboardCardWrapper>
          )}
        />
      </Box>
      <ShareExportDialog
        open={shareOpen}
        source={renderResult?.rendered_mp4_doc_id ? { documentId: renderResult.rendered_mp4_doc_id } : null}
        onClose={() => setShareOpen(false)}
      />
    </PageLayout>
  );
};

export default VideoEditorPage;
