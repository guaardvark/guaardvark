// frontend/src/pages/ImageEditPage.jsx
// Image Edit: one place for every photo tool. The picture is in the middle; the
// tools are beside it, the settings of the tool in use on the other side, and
// every picture made here along the bottom. What a tool makes becomes the
// picture, ready for the next one, and undo goes back to the one before.
//   New scene, same face -> generate_identity (PuLID-FLUX, up to three faces)
//   Edit the photo       -> edit_image (Qwen-Image-Edit, FLUX Kontext, MOSS)
//   Expand               -> outpaint_image
//   Remove background    -> remove_background
//   Upscale              -> the function behind /api/upscaling/upscale/image, from the full-size picture;
//                           several pictures opened at once wait in the queue, one run each
//   Crop, rotate, flip   -> /image-edit/crop and /turn, on the processor, from the photo as it was sent
// LoRAs added in Manage Image Models stack on the first three, for the family
// the editing model in use takes (capabilities name it per engine).
// An edit can be kept to an area brushed over the photo, on the editing models
// whose capabilities say they take one; the rest of the picture is not redrawn.
// Photos are uploaded to outputs/edit_inputs; a face photo is checked with the
// detector PuLID crops with, and the person says once that they may use it (the
// same consent record chat reads). An identity result comes back with its
// likeness score, measured after the render (likeness_score.py). A run waits in
// the page's queue on the server and renders in turn, so more can be added while
// one renders and leaving the tab stops nothing. Every run is kept with what
// was asked, so an earlier one can be shown, run again, loaded back into the
// form, or deleted.

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Chip,
  FormControl,
  FormControlLabel,
  Grid,
  IconButton,
  InputLabel,
  LinearProgress,
  MenuItem,
  Paper,
  Select,
  Slider,
  Stack,
  Switch,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
  useMediaQuery,
} from "@mui/material";
import {
  AddPhotoAlternate as AddPhotoIcon,
  Brush as BrushIcon,
  Close as CloseIcon,
  Compare as CompareIcon,
  Download as DownloadIcon,
  Face as FaceIcon,
  OpenInFull as OpenIcon,
  Redo as RedoIcon,
  Replay as ReplayIcon,
  SaveAs as SaveAsIcon,
  Tune as TuneIcon,
  Undo as UndoIcon,
} from "@mui/icons-material";
import { useSearchParams } from "react-router-dom";
import ImageLightbox from "../components/images/ImageLightbox";
import EditLoraPicker from "../components/images/EditLoraPicker";
import MaskPainter from "../components/images/MaskPainter";
import { CropSettings } from "../components/images/PhotoCropper";
import ImageStage from "../components/images/ImageStage";
import ImageTools from "../components/images/ImageTools";
import MadeStrip from "../components/images/MadeStrip";
import PhotoSlot from "../components/images/PhotoSlot";
import SaveToLibraryDialog from "../components/images/SaveToLibraryDialog";
import UpscaleSettings from "../components/images/UpscaleSettings";
import ExpandSettings from "../components/images/ExpandSettings";
import { CROP_SHAPES, expandPlan, startingCrop } from "../utils/imageEditOps";
import { UPSCALE_DEFAULTS, UPSCALE_SCALES, upscaledSize } from "../utils/upscaleSettings";
import { withTriggerWords } from "../utils/loraTriggerWords";
import lazyWithReload from "../utils/lazyWithReload";
import { guardedMediaSrc, isLocalAssetUrl } from "../utils/assetGuard";
import { ACTIVE_RUN, EditQueue } from "../components/images/EditRunsPanel";
import {
  cancelRun,
  checkFaces,
  clearRuns,
  cropPhoto,
  deleteRun,
  getCapabilities,
  importRuns,
  listRuns,
  photoInfo,
  recordConsent,
  retryRun,
  startRun,
  turnPhoto,
  uploadMask,
  uploadPhoto,
} from "../api/imageEditService";
import { offerNetworkAccess } from "../api/networkAccess";
import { enablePlugin, offerComfyInstall, startPlugin } from "../api/pluginsService";
import { useUiTranslation } from "../i18n";
import ResetSettingsButton from "../components/layout/ResetSettingsButton";
import { useOpeningSettings, useSaveSettings } from "../hooks/useSavedSettings";
import { clearSavedSettings } from "../utils/savedSettings";
import { CardWorkspace } from "../components/board";
import PageStatus, { PagePrimaryAction, StatusChip } from "../components/layout/PageStatus";
import { useModelsChanged } from "../stores/useModelDownloadsStore";
import GpuGateBanner from "../components/common/GpuGateBanner";

const ImageModelsModal = lazyWithReload(() => import("../components/modals/ImageModelsModal"));

const MODES = ["identity", "edit", "expand", "background", "crop", "upscale"];
// The modes that run no prompted model: no words, seed, takes or LoRAs.
const PLAIN_MODES = ["background", "crop", "upscale"];
const FRAMING = ["faceToCamera", "mediumCloseUp", "threeQuarter", "lookingAtCamera"];
const SIZES = ["portrait", "square", "landscape", "video", "fullhd", "vertical"];
const MAX_SEED = 2 ** 32 - 1;
const RUNS_POLL_MS = 2000;
// Where an earlier version of the page kept its results and its one pending job.
const OLD_HISTORY_KEY = "imageEdit.history.v1";
const OLD_PENDING_KEY = "imageEdit.pendingJob.v1";
const MAX_TAKES = 4;
const BACKDROPS = ["transparent", "#ffffff", "#000000"];
const HEX_COLOR = /^#[0-9a-f]{6}$/i;
// How many pictures undo goes back through.
const UNDO_STEPS = 30;
// Modes whose result is still the person's own photo, so it can be a face photo or a source.
const STILL_A_PHOTO = ["crop", "turn", "background", "upscale"];
// How long the upscaling service gets to answer after it was switched on here.
const UPSCALER_START_MS = 60000;

const randomSeed = () => Math.floor(Math.random() * MAX_SEED);

/** A finished run as the Result panel shows it, or null when it made no final picture. */
const resultOf = (run) => (run && run.status === "done" && run.result?.image_url && run.result.stage !== "scene" ? {
  id: run.id,
  url: run.result.image_url,
  mode: run.mode,
  name: run.request?.name || "",
  prompt: run.request?.prompt || "",
  seed: run.result.seed ?? run.request?.settings?.seed ?? null,
  engine: run.request?.settings?.engine || null,
  loras: run.request?.loraNames || [],
  masked: Boolean(run.request?.mask),
  background: run.result.background || null,
  width: run.result.width || null,
  height: run.result.height || null,
  joinNotes: run.result.join_notes || [],
  // A scene with the faces put on was made from that scene.
  sources: run.request?.scene ? [run.request.scene] : run.sources || [],
  ofScene: Boolean(run.request?.scene),
  likeness: run.result.likeness || null,
} : null);

/** A stored painted area (white on black) as the strokes the page tints over the photo. */
const maskToStrokes = (url) => new Promise((resolve, reject) => {
  const img = new Image();
  img.onload = () => {
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 1024 / Math.max(img.naturalWidth, img.naturalHeight));
    canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
    canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
    const ctx = canvas.getContext("2d");
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height);
    for (let i = 0; i < pixels.data.length; i += 4) {
      const painted = pixels.data[i] >= 128;
      pixels.data[i] = 255;
      pixels.data[i + 1] = 59;
      pixels.data[i + 2] = 48;
      pixels.data[i + 3] = painted ? 255 : 0;
    }
    ctx.putImageData(pixels, 0, 0);
    resolve(canvas.toDataURL("image/png"));
  };
  img.onerror = () => reject(new Error("the painted area could not be read"));
  img.src = guardedMediaSrc(url);
});

const readStored = (key, fallback) => {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
};

const writeStored = (key, value) => {
  try {
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage blocked: the page still works, it only forgets on reload.
  }
};

const LIKENESS_COLORS = { strong: "success", partial: "warning", not_taken: "error" };
// Bands below "strong" where the face was lost; a restage that lands here is offered a PuLID render.
const LIKENESS_MISSED = ["partial", "not_taken", "no_face"];

/** How close each person's face in the result is to their photos, as scored after the render. */
const LikenessReport = ({ likeness, ofScene, t }) => {
  const people = likeness?.people || [];
  if (!people.length) return null;
  const named = people.length > 1;
  // In a scene only the chosen heads were changed, so another face that scores is somebody who looks alike.
  const spread = people.length === 1 && !ofScene ? people[0].faces_with_likeness : 0;
  return (
    <Stack spacing={0.5}>
      <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap", alignItems: "center" }}>
        {people.map((p) => {
          const label = t(`imageEdit.likeness.${p.band}`, { score: p.score?.toFixed(2) });
          const who = p.person === 1 ? t("imageEdit.scene.you") : t("imageEdit.scene.second");
          return (
            <Tooltip key={p.person} title={t("imageEdit.likeness.help")}>
              <Chip size="small" icon={<FaceIcon />} color={LIKENESS_COLORS[p.band] || "default"}
                label={named ? `${who}: ${label}` : label} />
            </Tooltip>
          );
        })}
      </Stack>
      {spread > 1 && (
        <Typography variant="caption" sx={{ color: "warning.main" }}>
          {t("imageEdit.likeness.onMany", { count: spread })}
        </Typography>
      )}
    </Stack>
  );
};

// The settings the page remembers between visits (utils/savedSettings), with
// the value each has on a first visit and after Reset settings.
const SAVED_SETTINGS_PAGE = "imageEdit";
const SETTING_DEFAULTS = {
  mode: "identity",
  size: "portrait",
  strength: 1.0,
  engine: "auto",
  editSteps: "",
  padUnit: "px",
  pad: { left: 256, right: 256, top: 256, bottom: 256 },
  padPercent: { left: 25, right: 25, top: 25, bottom: 25 },
  cropShape: "free",
  identityEngine: "pulid",
  expandSteps: "",
  takes: 1,
  backdrop: "transparent",
  // Every LoRA switched on, for any editing model, so a change of model keeps the picks.
  selectedLoras: [],
  loraStrengths: {},
  upscale: UPSCALE_DEFAULTS,
};

/** What an upscaled picture is saved as: the photo's own name and what was done to it. */
const downloadName = (result) => (result.mode === "upscale" && result.name
  ? `${result.name.replace(/\.[^.]+$/, "")}_upscaled.png` : result.url.split("/").pop());

const ImageEditPage = () => {
  const { t } = useUiTranslation();

  const [caps, setCaps] = useState(null);
  const [capsError, setCapsError] = useState(null);
  const opening = useOpeningSettings(SAVED_SETTINGS_PAGE, SETTING_DEFAULTS);
  const [mode, setMode] = useState(MODES.includes(opening.mode) ? opening.mode : SETTING_DEFAULTS.mode);
  // The picture in the middle and the ones before it: { photo, runId, documentId },
  // `at` being the one shown. Undo and redo move along the list.
  const [pictures, setPictures] = useState({ list: [], at: -1 });
  const current = pictures.list[pictures.at] || null;
  const primary = current?.photo || null;
  const currentRef = useRef(null);
  currentRef.current = current;
  // The photos of the face a new scene keeps, and the references of an edit.
  const [faces, setFaces] = useState([]);
  const [references, setReferences] = useState([]);
  const [comparing, setComparing] = useState(false);
  const [savingBack, setSavingBack] = useState(false);
  // Pictures that came in while another was being worked on.
  const [fresh, setFresh] = useState(() => new Set());
  const [uploadingSlot, setUploadingSlot] = useState(null);
  const [confirming, setConfirming] = useState(null);
  const [prompts, setPrompts] = useState({ identity: "", edit: "", expand: "" });
  const [size, setSize] = useState(SIZES.includes(opening.size) ? opening.size : SETTING_DEFAULTS.size);
  const [strength, setStrength] = useState(opening.strength);
  const [seed, setSeed] = useState(randomSeed);
  const [newSeedEachRun, setNewSeedEachRun] = useState(true);
  const [engine, setEngine] = useState(opening.engine);
  const [editSteps, setEditSteps] = useState(opening.editSteps);
  // Expand's four sides, kept apart for each unit so switching units loses neither.
  const [padUnit, setPadUnit] = useState(opening.padUnit === "percent" ? "percent" : "px");
  const [pad, setPad] = useState({ ...SETTING_DEFAULTS.pad, ...opening.pad });
  const [padPercent, setPadPercent] = useState({ ...SETTING_DEFAULTS.padPercent, ...opening.padPercent });
  const [cropShape, setCropShape] = useState(opening.cropShape in CROP_SHAPES ? opening.cropShape : SETTING_DEFAULTS.cropShape);
  // The area to keep, { photo, rect } in the full-size photo's pixels, for that photo only.
  const [cropArea, setCropArea] = useState(null);
  // "With other people": the scene first, then the faces placed on the ones chosen.
  const [withOthers, setWithOthers] = useState(false);
  // "pulid" draws a new picture around the face; "kontext" restages the photo itself.
  const [identityEngine, setIdentityEngine] = useState(opening.identityEngine === "kontext" ? "kontext" : "pulid");
  // Set by "Try again with PuLID": the run starts once the page has switched engines.
  const [retryWithPulid, setRetryWithPulid] = useState(false);
  const [person2, setPerson2] = useState([]);
  const [scene, setScene] = useState(null);
  const [assign, setAssign] = useState({ person1: null, person2: null });
  const [assignTarget, setAssignTarget] = useState("person1");
  // Every run of the page, newest first, as the server keeps them.
  const [runs, setRuns] = useState([]);
  // Runs started from this tab, to show each one's result when it finishes.
  const watchedRef = useRef(new Set());
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [lightbox, setLightbox] = useState(null);
  const [installId, setInstallId] = useState(null);
  const [modelsOpen, setModelsOpen] = useState(false);
  const [expandSteps, setExpandSteps] = useState(opening.expandSteps);
  const [takes, setTakes] = useState(Math.min(MAX_TAKES, Math.max(1, Number(opening.takes) || 1)));
  const [backdrop, setBackdrop] = useState(
    HEX_COLOR.test(opening.backdrop) ? opening.backdrop.toLowerCase() : SETTING_DEFAULTS.backdrop,
  );
  const [selectedLoras, setSelectedLoras] = useState(
    Array.isArray(opening.selectedLoras) ? opening.selectedLoras : [],
  );
  const [loraStrengths, setLoraStrengths] = useState(opening.loraStrengths || {});
  const [upscale, setUpscale] = useState({ ...UPSCALE_DEFAULTS, ...opening.upscale });
  const [startingUpscaler, setStartingUpscaler] = useState(false);
  const addPhotoRef = useRef(null);
  // The area painted over the photo to edit: { photo, url, strokes }, for that photo only.
  const [area, setArea] = useState(null);
  const [painting, setPainting] = useState(false);
  const [savingArea, setSavingArea] = useState(false);
  const [searchParams, setSearchParams] = useSearchParams();
  const openedLinkRef = useRef(false);

  const phone = useMediaQuery("(max-width:899px)");

  // Put a picture in the middle; what was undone before it is dropped.
  const showPicture = useCallback((photo, { runId = null, documentId = null } = {}) => {
    setPictures(({ list, at }) => {
      const next = [...list.slice(0, at + 1), { photo, runId, documentId }].slice(-UNDO_STEPS);
      return { list: next, at: next.length - 1 };
    });
    setComparing(false);
  }, []);
  // Not while a picture is being made at once: it would land after the wrong one.
  const canUndo = !submitting && pictures.at > 0;
  const canRedo = !submitting && pictures.at < pictures.list.length - 1;
  const step = useCallback((by) => {
    setPictures((cur) => ({ ...cur, at: Math.min(cur.list.length - 1, Math.max(0, cur.at + by)) }));
    setComparing(false);
    setScene(null);
  }, []);
  // A photo learned something (its face check, its consent): said wherever it is listed.
  const markPhoto = useCallback((url, patch) => {
    const mark = (p) => (p?.url === url ? { ...p, ...patch } : p);
    setPictures((cur) => ({ ...cur, list: cur.list.map((entry) => ({ ...entry, photo: mark(entry.photo) })) }));
    [setFaces, setReferences, setPerson2].forEach((set) => set((cur) => cur.map(mark)));
  }, []);

  const strengthRestored = useRef(opening.restored);
  const openingModeChecked = useRef(false);
  const defaultStrength = useRef(SETTING_DEFAULTS.strength);
  // Saved once the capabilities have had their say on restored engines.
  useSaveSettings(
    SAVED_SETTINGS_PAGE,
    { mode, size, strength, engine, editSteps, padUnit, pad, padPercent, cropShape, identityEngine,
      expandSteps, takes, backdrop, selectedLoras, loraStrengths, upscale },
    Boolean(caps || capsError),
  );
  // Reset settings: back to a first visit's values; photos and prompts stay.
  const resetSettings = () => {
    clearSavedSettings(SAVED_SETTINGS_PAGE);
    const engines = caps?.modes?.identity?.engines;
    setSize(SETTING_DEFAULTS.size);
    setStrength(defaultStrength.current);
    setEngine(SETTING_DEFAULTS.engine);
    setEditSteps(SETTING_DEFAULTS.editSteps);
    setPadUnit(SETTING_DEFAULTS.padUnit);
    setPad(SETTING_DEFAULTS.pad);
    setPadPercent(SETTING_DEFAULTS.padPercent);
    setCropShape(SETTING_DEFAULTS.cropShape);
    setCropArea(null);
    setExpandSteps(SETTING_DEFAULTS.expandSteps);
    setTakes(SETTING_DEFAULTS.takes);
    setBackdrop(SETTING_DEFAULTS.backdrop);
    setSelectedLoras([]);
    setLoraStrengths({});
    setUpscale(UPSCALE_DEFAULTS);
    setIdentityEngine(engines && !engines.pulid && engines.kontext ? "kontext" : SETTING_DEFAULTS.identityEngine);
  };

  const loadCaps = useCallback(async () => {
    try {
      const res = await getCapabilities();
      setCaps(res.data);
      setCapsError(null);
      // The page opens on a mode that works here; a later pick is left alone.
      if (!openingModeChecked.current) {
        openingModeChecked.current = true;
        const modes = res.data?.modes || {};
        const firstAvailable = MODES.find((m) => modes[m]?.available);
        if (firstAvailable) setMode((current) => (modes[current]?.available ? current : firstAvailable));
      }
      const defaults = res.data?.modes?.identity?.defaults;
      // The engine's own strength, unless the person's is being restored.
      if (defaults?.weight && !strengthRestored.current) setStrength(Number(defaults.weight));
      defaultStrength.current = defaults?.weight ? Number(defaults.weight) : SETTING_DEFAULTS.strength;
      const identityEngines = res.data?.modes?.identity?.engines;
      if (identityEngines && !identityEngines.pulid && identityEngines.kontext) setIdentityEngine("kontext");
      if (identityEngines && identityEngines.pulid && !identityEngines.kontext) setIdentityEngine("pulid");
      // A restored edit engine that is no longer installed goes back to Auto.
      const editEngines = res.data?.modes?.edit?.engines || [];
      setEngine((current) => (
        current === "auto" || editEngines.some((e) => e.model === current && e.installed) ? current : "auto"
      ));
    } catch (err) {
      setCapsError(err.message);
    }
  }, []);
  // A model download can finish after its install dialog closed.
  useModelsChanged("image", loadCaps);
  useModelsChanged("upscale", loadCaps);

  useEffect(() => {
    loadCaps();
  }, [loadCaps]);

  const modeCaps = caps?.modes?.[mode] || {};
  const identityCaps = caps?.modes?.identity || {};
  const editCaps = caps?.modes?.edit || {};
  const faceMode = mode === "identity";
  const restage = faceMode && identityEngine === "kontext";
  const maxFaces = restage ? 1 : identityCaps.max_references || 3;
  const maxReferences = mode === "edit" && (engine === "auto" || engine === "qwen-image-edit")
    ? Math.max(0, (editCaps.max_references || 1) - 1) : 0;
  const sentFaces = faces.slice(0, maxFaces);
  const sentReferences = references.slice(0, maxReferences);
  const secondPhotos = faceMode && withOthers && !restage ? person2 : [];
  const facePhotos = faceMode ? [...sentFaces, ...secondPhotos] : [];
  // What a run starts from: the face photos for a new scene, else the picture in the middle.
  const source = faceMode ? sentFaces[0] || null : primary;
  // "With other people" is two renders of one seed, so it makes one take.
  const twoStep = faceMode && withOthers && !restage;
  const seeded = !PLAIN_MODES.includes(mode);

  const sides = padUnit === "percent" ? padPercent : pad;
  const askedSides = Object.fromEntries(Object.entries(sides).map(([side, amount]) => [side, Number(amount) || 0]));
  const setSides = padUnit === "percent" ? setPadPercent : setPad;
  const expandCaps = caps?.modes?.expand || {};
  const expandLimits = { maxPx: expandCaps.max_px, grid: expandCaps.grid, maxRatio: expandCaps.max_ratio,
    addsCanvas: Boolean(expandCaps.adds_canvas) };
  const plan = primary?.width ? expandPlan(primary, padUnit, sides, expandLimits) : null;

  const cropRect = !primary?.full_width ? null
    : cropArea?.photo === primary.url ? cropArea.rect
      : startingCrop(cropShape, primary.full_width, primary.full_height);
  const cropsNothing = Boolean(cropRect) && cropRect.width === primary.full_width && cropRect.height === primary.full_height;
  const setCropRect = (rect) => setCropArea({ photo: primary.url, rect });
  const pickCropShape = (shape) => {
    setCropShape(shape);
    setCropArea(null);
  };

  // The upscale that would run: the model chosen while it can be used, else the one this install upscales with.
  const upscaleCaps = caps?.modes?.upscale || null;
  const upscalers = (upscaleCaps?.models || []).filter((m) => !m.commercial_blocked);
  const upscaler = upscalers.find((m) => m.name === upscale.model) || upscalers.find((m) => m.name === upscaleCaps.model)
    || upscalers.find((m) => m.installed) || upscalers[0] || null;
  const upscaling = {
    ...upscale,
    model: upscaler?.name || "",
    scale: UPSCALE_SCALES.includes(upscale.scale) ? upscale.scale : "",
    faceEnhance: upscale.faceEnhance && !upscaleCaps?.face_enhance?.commercial_blocked,
  };
  const upscaled = primary?.full_width
    ? upscaledSize({ width: primary.full_width, height: primary.full_height }, upscaling, upscaler?.scale, upscaleCaps?.max_pixels) : null;
  const facesTooLarge = upscaling.faceEnhance && upscaled?.size
    && Math.max(upscaled.size.width, upscaled.size.height) > upscaleCaps.faces_max_side;
  const upscaleProblem = mode !== "upscale" ? null
    : upscaled?.tooLarge && current.photo.upscaled ? t("imageEdit.upscale.already")
      : upscaled?.tooLarge ? t(upscaling.twoPass ? "imageEdit.upscale.tooLargeTwoPass" : "imageEdit.upscale.tooLarge")
      : facesTooLarge ? t("imageEdit.upscale.facesTooLarge", { max: upscaleCaps.faces_max_side }) : null;
  const upscalerOff = Boolean(upscaleCaps) && !upscaleCaps.service.running && !upscaleCaps.service.starts_on_job;
  const upscaleRequest = (photo) => ({
    mode: "upscale",
    image: photo.url,
    ...(photo.title ? { name: photo.title } : {}),
    settings: { model: upscaling.model, scale: upscaling.scale, two_pass: upscaling.twoPass, face_enhance: upscaling.faceEnhance,
      sharpen: upscaling.sharpen, denoise_strength: upscaling.denoise },
  });

  // The LoRA family the model of this run stacks, and the picks that reach it.
  const engineRow = (model) => (editCaps.engines || []).find((e) => e.model === model);
  const loraFamily = !modeCaps.available ? null
    : mode === "identity" ? (restage ? engineRow("flux-kontext-dev")?.lora_family : identityCaps.lora_family) || null
      : mode === "edit" ? engineRow(engine === "auto" ? editCaps.auto_engine : engine)?.lora_family || null
        : mode === "expand" ? modeCaps.lora_family || null : null;
  const allLoras = caps?.loras || [];
  const maxLoras = caps?.max_loras || 4;
  const loraRange = caps?.lora_strength || { min: 0, max: 2 };
  const sentLoras = loraFamily
    ? allLoras.filter((l) => l.is_downloaded && !l.commercial_blocked
      && (l.applies_to || []).includes(loraFamily) && selectedLoras.includes(l.id)).slice(0, maxLoras)
    : [];
  const adapters = sentLoras.map((l) => ({ id: l.id, strength: Number(loraStrengths[l.id] ?? l.strength ?? 0.8) }));
  // A painted area belongs to the photo it was painted on and reaches an edit
  // only on a model that takes one.
  const takesArea = mode === "edit"
    && Boolean(engineRow(engine === "auto" ? editCaps.auto_engine : engine)?.mask);
  const paintedArea = area && primary && area.photo === primary.url ? area : null;
  const sentArea = takesArea ? paintedArea : null;
  const saveArea = async (blob, strokes) => {
    setSavingArea(true);
    try {
      const res = await uploadMask(primary.url, blob);
      setArea({ photo: primary.url, url: res.data.url, strokes });
      setPainting(false);
    } catch (err) {
      setError(t("imageEdit.area.failed", { message: err.message }));
    } finally {
      setSavingArea(false);
    }
  };
  const toggleLora = (id) => setSelectedLoras((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]));
  const addTriggerWords = (words) => setPrompts((cur) => ({
    ...cur, [mode]: withTriggerWords(cur[mode] || "", words, "single"),
  }));

  // Face photos need a face check; run it for a photo added under another mode.
  useEffect(() => {
    if (!faceMode) return;
    const unchecked = facePhotos.filter((p) => p && !p.faces && !p.face_check_error && !p.checking);
    unchecked.forEach(async (photo) => {
      markPhoto(photo.url, { checking: true });
      try {
        const res = await checkFaces(photo.url);
        markPhoto(photo.url, { ...res.data, checking: false });
      } catch (err) {
        markPhoto(photo.url, { checking: false, face_check_error: err.message });
      }
    });
    // photos is derived each render; which photos and whether each was checked is what matters.
  }, [faceMode, facePhotos.map((p) => `${p.url}:${Boolean(p.faces)}`).join("|")]);

  // `where`: "picture" (the middle), "face", "reference", "person2", or "pasted",
  // which goes where the tool in use still has room.
  const addPhoto = async (where, file, { documentId = null } = {}) => {
    if (!file.type.startsWith("image/")) {
      setError(t("imageEdit.photos.notAnImage"));
      return;
    }
    const slot = where !== "pasted" ? where
      : faceMode ? "face"
        : primary && sentReferences.length < maxReferences ? "reference" : "picture";
    setError(null);
    setUploadingSlot(slot);
    try {
      const res = await uploadPhoto(file, { checkFaces: faceMode });
      const photo = { ...res.data, title: file.name };
      if (slot === "person2") setPerson2((cur) => [...cur, photo]);
      else if (slot === "reference") setReferences((cur) => [...cur, photo]);
      else {
        // With no picture yet, or no face, one photo is both.
        if (slot === "picture" || !currentRef.current?.photo) showPicture(photo, { documentId });
        if (slot === "face" || (faceMode && !faces.length)) {
          setFaces((cur) => (cur.length < maxFaces ? [...cur, photo] : [photo, ...cur.slice(1)]));
        }
      }
      setScene(null);
    } catch (err) {
      setError(t("imageEdit.photos.uploadFailed", { message: err.message }));
    } finally {
      setUploadingSlot(null);
    }
  };

  addPhotoRef.current = addPhoto;

  // Several pictures at once with Upscale in use: each goes in line with the
  // settings as they are, and its result waits in the strip.
  const upscaleMany = async (files) => {
    setSubmitting(true);
    setError(null);
    const failed = [];
    let added = 0;
    for (let i = 0; i < files.length; i += 1) {
      const file = files[i];
      setNotice(t("imageEdit.upscale.adding", { current: i + 1, total: files.length }));
      try {
        if (!file.type.startsWith("image/")) throw new Error(t("imageEdit.photos.notAnImage"));
        const photo = { ...(await uploadPhoto(file)).data, title: file.name };
        const res = await startRun(upscaleRequest(photo));
        (res.data?.runs || []).forEach((r) => watchedRef.current.add(r.id));
        if (!currentRef.current?.photo && !added) showPicture(photo);
        added += 1;
        await refreshRuns();
      } catch (err) {
        // Something has to be downloaded and the network is off: the rest would be refused too.
        const rest = files.slice(i);
        if (offerNetworkAccess(err, () => upscaleMany(rest))) {
          failed.push(err.message);
          break;
        }
        failed.push(`${file.name}: ${err.message}`);
      }
    }
    setNotice(added ? t("imageEdit.upscale.added", { count: added }) : null);
    if (failed.length) setError(t("imageEdit.upscale.notAdded", { details: failed.join(" ") }));
    setSubmitting(false);
  };
  const several = mode === "upscale" && Boolean(upscaleCaps) && !upscalerOff;
  const takePictures = (file, all = [file]) => {
    if (several && all.length > 1) upscaleMany(all);
    else addPhoto("picture", file);
  };

  // Switched off on the Plugins page: on again from here, and started.
  const startUpscaler = async () => {
    setStartingUpscaler(true);
    setError(null);
    try {
      if (upscaleCaps.service.why_not === "switched_off") await enablePlugin("upscaling");
      await startPlugin("upscaling");
      const end = Date.now() + UPSCALER_START_MS;
      for (let up = false; !up;) {
        const res = await getCapabilities();
        setCaps(res.data);
        up = Boolean(res.data?.modes?.upscale?.service?.running);
        if (!up && Date.now() > end) throw new Error(t("upscaling.service.startTimeout"));
        if (!up) await new Promise((resolve) => setTimeout(resolve, 2000));
      }
    } catch (err) {
      setError(t("upscaling.service.startFailed", { error: err.message }));
    } finally {
      setStartingUpscaler(false);
    }
  };

  // A picture on the clipboard is added like a dropped one: a face photo for a
  // new scene, a reference where an edit takes one, else the picture.
  useEffect(() => {
    const onPaste = (e) => {
      const file = Array.from(e.clipboardData?.files || []).find((f) => f.type.startsWith("image/"));
      if (!file) return;
      e.preventDefault();
      addPhotoRef.current?.("pasted", file);
    };
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  }, []);

  // Opened from another page's picture (?image=<its address on this install>,
  // and &document=<id> for a library file): the picture is copied in, and what is
  // made of a library file can be saved back to it.
  useEffect(() => {
    const incoming = searchParams.get("image");
    const documentId = Number(searchParams.get("document")) || null;
    // Which tool it opens on depends on what is installed.
    if (!incoming || openedLinkRef.current || !(caps || capsError)) return;
    openedLinkRef.current = true;
    setSearchParams((cur) => {
      const next = new URLSearchParams(cur);
      next.delete("image");
      next.delete("document");
      return next;
    }, { replace: true });
    if (!isLocalAssetUrl(incoming)) return;
    setMode(caps?.modes?.edit?.available ? "edit" : "crop");
    (async () => {
      try {
        const response = await fetch(incoming);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const blob = await response.blob();
        const name = decodeURIComponent(incoming.split("?")[0].split("/").pop() || "") || "picture.png";
        await addPhotoRef.current?.("picture", new File([blob], name, { type: blob.type || "image/png" }), { documentId });
      } catch (err) {
        setError(t("imageEdit.photos.uploadFailed", { message: err.message }));
      }
    })();
  }, [searchParams, setSearchParams, caps, capsError, t]);

  const confirmLikeness = async (photo) => {
    setConfirming(photo.url);
    try {
      await recordConsent(photo.url);
      markPhoto(photo.url, { consented: true });
    } catch (err) {
      setError(t("imageEdit.consent.failed", { message: err.message }));
    } finally {
      setConfirming(null);
    }
  };

  const addFraming = (key) => {
    const phrase = t(`imageEdit.framing.${key}`);
    setPrompts((cur) => {
      const text = (cur.identity || "").trim();
      if (text.toLowerCase().includes(phrase.toLowerCase())) return cur;
      return { ...cur, identity: text ? `${text.replace(/[.,;\s]+$/, "")}, ${phrase}` : phrase };
    });
  };

  const blocker = useMemo(() => {
    if (!caps) return null;
    if (!modeCaps.available) return modeCaps.reason;
    if (!source) return t("imageEdit.run.needPhoto");
    if (mode === "identity") {
      // PuLID skips a photo its detector finds no face in; a Kontext restage edits the photo as it is.
      if (!restage && facePhotos.some((p) => !p.faces?.count)) return t("imageEdit.run.needFace");
      if (facePhotos.some((p) => !p.consented)) return t("imageEdit.run.needConsent");
      if (!prompts.identity.trim()) return t("imageEdit.run.needPrompt");
    }
    // Automatic never runs an engine that is chosen by name only; the reason says which one is installed.
    if (mode === "edit" && engine === "auto" && editCaps.auto_engine === null) return editCaps.auto_reason;
    if (mode === "edit" && !prompts.edit.trim()) return t("imageEdit.run.needPrompt");
    if (mode === "expand" && plan?.problem) {
      const { kind, side, max } = plan.problem;
      if (kind === "none") return t("imageEdit.run.needSides");
      if (kind === "side") {
        return t(padUnit === "percent" ? "imageEdit.run.sideTooFarPercent" : "imageEdit.run.sideTooFar",
          { side: t(`imageEdit.settings.${side}`), max });
      }
      return t(kind === "wide" ? "imageEdit.run.tooWide" : "imageEdit.run.tooTall",
        { width: plan.width, height: plan.height });
    }
    if (mode === "crop" && (!cropRect || cropsNothing)) return t("imageEdit.crop.wholePhoto");
    if (mode === "upscale") {
      if (upscalerOff) {
        return t(upscaleCaps.service.why_not === "switched_off" ? "upscaling.service.switchedOff" : "upscaling.service.stopped");
      }
      return upscaleProblem;
    }
    return null;
  }, [caps, modeCaps, editCaps, engine, source, mode, restage, facePhotos, prompts, plan, padUnit, cropRect, cropsNothing,
    upscalerOff, upscaleCaps, upscaleProblem, t]);

  const refreshRuns = useCallback(async () => {
    const res = await listRuns();
    setRuns(res.data?.runs || []);
  }, []);

  // The list is read when the page opens, and again every two seconds while
  // anything waits or renders. Results the browser used to keep are handed
  // to the server once.
  useEffect(() => {
    (async () => {
      const old = readStored(OLD_HISTORY_KEY, []);
      writeStored(OLD_PENDING_KEY, null);
      if (Array.isArray(old) && old.length) {
        try {
          await importRuns(old);
          writeStored(OLD_HISTORY_KEY, null);
        } catch {
          // Kept in the browser for the next visit.
        }
      }
      refreshRuns().catch((err) => setError(t("imageEdit.queue.listFailed", { message: err.message })));
    })();
  }, [refreshRuns, t]);

  const hasActive = runs.some((r) => ACTIVE_RUN.includes(r.status));
  const rendering = runs.some((r) => r.status === "running");
  useEffect(() => {
    if (!hasActive) return undefined;
    const timer = setInterval(() => refreshRuns().catch(() => {}), RUNS_POLL_MS);
    return () => clearInterval(timer);
  }, [hasActive, refreshRuns]);

  // A run's picture in the middle. What is made of a library file keeps its document.
  const showRun = useCallback(async (r) => {
    const res = await photoInfo(r.result.image_url);
    const photo = { ...res.data, upscaled: r.mode === "upscale", ...(r.request?.name ? { title: r.request.name } : {}) };
    const from = pictures.list.find((entry) => entry.runId !== r.id && entry.photo?.url === r.request?.image);
    showPicture(photo, { runId: r.id, documentId: from?.documentId || null });
    setFresh((cur) => (cur.has(r.id) ? new Set([...cur].filter((id) => id !== r.id)) : cur));
  }, [pictures.list, showPicture]);

  // A run started here that has finished: its picture goes to the middle when
  // that still shows what it was made from, else it waits in the strip; a scene
  // goes to the face chooser, a failure to the error line.
  useEffect(() => {
    runs.forEach((r) => {
      if (!watchedRef.current.has(r.id) || ACTIVE_RUN.includes(r.status)) return;
      watchedRef.current.delete(r.id);
      // It may have started the service and installed a model.
      if (r.mode === "upscale") loadCaps();
      if (r.status === "failed") {
        setError(r.error || t("imageEdit.result.failed"));
      } else if (r.status === "done" && r.result?.stage === "scene") {
        openScene(r);
      } else if (r.status === "done") {
        if (r.request?.scene) setScene(null);
        const shownNow = currentRef.current;
        const shownRun = shownNow?.runId ? runs.find((x) => x.id === shownNow.runId) : null;
        const sameWork = !shownNow?.photo || r.mode === "identity" || shownNow.photo.url === r.request?.image
          || (shownRun && shownRun.mode === r.mode && shownRun.request?.image === r.request?.image);
        if (sameWork) {
          showRun(r).catch((err) => setError(t("imageEdit.photos.uploadFailed", { message: err.message })));
        } else {
          setFresh((cur) => new Set(cur).add(r.id));
          setNotice(t("imageEdit.made.ready"));
        }
      }
    });
  }, [runs, t, loadCaps]);

  const openScene = (r) => {
    const faces = r.result?.faces || [];
    setScene({ url: r.result.image_url, faces, width: r.result.width, height: r.result.height,
      seed: r.result.seed, prompt: r.request?.prompt || "", sources: r.sources || [],
      adapters: r.request?.adapters || [], loraNames: r.request?.loraNames || [] });
    setAssign({ person1: faces.length === 1 ? 0 : null, person2: null });
    setAssignTarget(faces.length === 1 ? "person2" : "person1");
  };

  const currentRun = runs.find((r) => r.id === current?.runId) || null;
  const result = resultOf(currentRun);

  // Queue a request (once per take); the form stays as it is for the next one.
  const enqueue = async (request) => {
    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const res = await startRun(request);
      const started = res.data?.runs || [];
      started.forEach((r) => watchedRef.current.add(r.id));
      await refreshRuns();
    } catch (err) {
      // ComfyUI is not on this machine: install it here, then send the same request.
      if (!offerComfyInstall(err, () => enqueue(request)) && !offerNetworkAccess(err, () => enqueue(request))) {
        setError(t("imageEdit.run.startFailed", { message: err.message }));
      }
    } finally {
      setSubmitting(false);
    }
  };

  const cancel = async (r) => {
    try {
      await cancelRun(r.id);
      watchedRef.current.delete(r.id);
      await refreshRuns();
    } catch (err) {
      setError(t("imageEdit.queue.cancelFailed", { message: err.message }));
    }
  };

  const retry = async (r) => {
    setError(null);
    try {
      const res = await retryRun(r.id);
      (res.data?.runs || []).forEach((x) => watchedRef.current.add(x.id));
      // The run it replaces made no picture; one line for it is enough.
      if (r.status !== "done") await deleteRun(r.id).catch(() => {});
      await refreshRuns();
    } catch (err) {
      if (!offerComfyInstall(err, () => retry(r)) && !offerNetworkAccess(err, () => retry(r))) {
        setError(t("imageEdit.run.startFailed", { message: err.message }));
      }
    }
  };

  // Rejects with the reason, which the confirmation shows.
  const removeRun = async (r) => {
    await deleteRun(r.id);
    // Its picture is gone, so undo cannot go back to it either.
    setPictures(({ list, at }) => {
      const gone = list.slice(0, at + 1).filter((entry) => entry.runId === r.id).length;
      const next = list.filter((entry) => entry.runId !== r.id);
      return { list: next, at: Math.min(next.length - 1, Math.max(next.length ? 0 : -1, at - gone)) };
    });
    await refreshRuns();
  };

  const clearUnfinished = async () => {
    try {
      await clearRuns();
      await refreshRuns();
    } catch (err) {
      setError(t("imageEdit.queue.listFailed", { message: err.message }));
    }
  };

  const selectRun = (r) => {
    // On a phone the strip is below the picture it changes.
    if (phone) document.querySelector("[data-card-id='picture']")?.scrollIntoView({ behavior: "smooth", block: "start" });
    if (r.result?.stage === "scene") {
      openScene(r);
      return;
    }
    setScene(null);
    showRun(r).catch((err) => setError(t("imageEdit.photos.uploadFailed", { message: err.message })));
  };

  // Adjust and retry: an earlier run's photos, words and settings go back into the form.
  const loadRun = async (r) => {
    const asked = r.request || {};
    const settings = asked.settings || {};
    const ofFaces = r.mode === "identity";
    setError(null);
    try {
      const row = async (url, check) => (await photoInfo(url, check)).data;
      const first = { ...(await row(asked.image, ofFaces)), ...(asked.name ? { title: asked.name } : {}) };
      const refs = await Promise.all((asked.references || []).map((url) => row(url, ofFaces)));
      const second = await Promise.all((asked.person2 || []).map((url) => row(url, true)));
      const strokes = r.mode === "edit" && asked.mask ? await maskToStrokes(asked.mask).catch(() => null) : null;
      setMode(r.mode);
      if (ofFaces) setFaces([first, ...refs]);
      else {
        const from = pictures.list.find((entry) => entry.photo?.url === asked.image);
        showPicture(first, { runId: from?.runId || null, documentId: from?.documentId || null });
      }
      if (r.mode === "edit") setReferences(refs);
      setArea(strokes ? { photo: first.url, url: asked.mask, strokes } : null);
      if (!PLAIN_MODES.includes(r.mode)) setPrompts((cur) => ({ ...cur, [r.mode]: asked.prompt || "" }));
      if (r.mode === "identity") {
        const restaged = settings.engine === "kontext";
        setIdentityEngine(restaged ? "kontext" : "pulid");
        setPerson2(second);
        setWithOthers(!restaged && Boolean(settings.others || asked.scene || second.length));
        if (SIZES.includes(settings.size)) setSize(settings.size);
        if (settings.weight != null) setStrength(Number(settings.weight));
      } else if (r.mode === "edit") {
        setEngine(settings.engine || "auto");
        setEditSteps(settings.steps ? String(settings.steps) : "");
      } else if (r.mode === "expand") {
        const amounts = { left: settings.left || 0, right: settings.right || 0, top: settings.top || 0, bottom: settings.bottom || 0 };
        setPadUnit(settings.unit === "percent" ? "percent" : "px");
        (settings.unit === "percent" ? setPadPercent : setPad)(amounts);
        setExpandSteps(settings.steps ? String(settings.steps) : "");
      } else if (r.mode === "crop") {
        setCropShape(settings.shape in CROP_SHAPES ? settings.shape : "free");
        setCropArea({ photo: first.url, rect: { x: settings.x, y: settings.y, width: settings.width, height: settings.height } });
      } else if (r.mode === "upscale") {
        setUpscale({ model: settings.model || "", scale: settings.scale || "", twoPass: Boolean(settings.two_pass),
          faceEnhance: Boolean(settings.face_enhance), sharpen: Number(settings.sharpen ?? UPSCALE_DEFAULTS.sharpen),
          denoise: Number(settings.denoise_strength ?? UPSCALE_DEFAULTS.denoise) });
      } else if (HEX_COLOR.test(settings.background || "")) {
        setBackdrop(settings.background.toLowerCase());
      } else {
        setBackdrop("transparent");
      }
      if (settings.seed != null) {
        setSeed(Number(settings.seed));
        setNewSeedEachRun(false);
      }
      const picks = (asked.adapters || []).filter((a) => a?.id);
      if (loraFamilyOf(r)) {
        // This run's LoRAs replace the picks for its model; picks for other models stay.
        const sameModel = new Set(allLoras.filter((l) => (l.applies_to || []).includes(loraFamilyOf(r))).map((l) => l.id));
        setSelectedLoras((cur) => [...cur.filter((id) => !sameModel.has(id)), ...picks.map((a) => a.id)]);
        setLoraStrengths((cur) => ({ ...cur, ...Object.fromEntries(picks.filter((a) => a.strength != null).map((a) => [a.id, Number(a.strength)])) }));
      }
      setScene(null);
      setNotice(t("imageEdit.history.loaded"));
    } catch (err) {
      setError(t("imageEdit.history.loadFailed", { message: err.message }));
    }
  };

  // The LoRA family a run's model stacks, from the LoRAs it was sent.
  const loraFamilyOf = (r) => {
    const first = (r.request?.adapters || [])[0]?.id;
    const known = allLoras.find((l) => l.id === first);
    return known?.family || null;
  };

  // A crop or a turn is made at once: the answer is the finished run.
  const takeMade = async (res) => {
    const made = res.data?.runs?.[0];
    setRuns((cur) => [made, ...cur]);
    setScene(null);
    await showRun(made);
  };

  const crop = async () => {
    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const res = await cropPhoto({ image: primary.url, settings: { ...cropRect, shape: cropShape } });
      await takeMade(res);
    } catch (err) {
      setError(t("imageEdit.crop.failed", { message: err.message }));
    } finally {
      setSubmitting(false);
    }
  };

  const turn = async (how) => {
    if (!primary || submitting) return;
    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      await takeMade(await turnPhoto(primary.url, how));
    } catch (err) {
      setError(t("imageEdit.tools.turnFailed", { message: err.message }));
    } finally {
      setSubmitting(false);
    }
  };

  const run = async (overrideSeed) => {
    if (blocker || submitting) return;
    if (mode === "crop") {
      await crop();
      return;
    }
    if (mode === "upscale") {
      await enqueue(upscaleRequest(primary));
      return;
    }
    const runSeed = overrideSeed ?? (newSeedEachRun ? randomSeed() : seed);
    if (seeded) setSeed(runSeed);
    const others = twoStep;
    const settings = restage
      ? { engine: "kontext", seed: runSeed }
      : mode === "identity"
      ? { size, weight: strength, seed: runSeed, ...(others ? { others: true } : {}) }
      : mode === "edit"
        ? { engine, steps: editSteps || undefined, seed: runSeed }
        : mode === "expand" ? { unit: padUnit, ...askedSides, steps: expandSteps || undefined, seed: runSeed }
          : { background: backdrop };
    const request = {
      mode,
      image: source.url,
      references: (faceMode ? sentFaces.slice(1) : sentReferences).map((p) => p.url),
      ...(others && person2.length ? { person2: person2.map((p) => p.url) } : {}),
      prompt: mode === "background" ? "" : prompts[mode] || "",
      settings,
      ...(adapters.length ? { adapters, loraNames: sentLoras.map((l) => l.name) } : {}),
      ...(sentArea ? { mask: sentArea.url } : {}),
    };
    if (others) {
      setScene(null);
      setAssign({ person1: null, person2: null });
    }
    await enqueue({ ...request, takes: seeded && !others ? takes : 1 });
  };

  useEffect(() => {
    if (!retryWithPulid || restage) return;
    setRetryWithPulid(false);
    if (!blocker) run();
  }, [retryWithPulid, restage, blocker]);

  // Another take of what made the picture, from the same source.
  const again = () => enqueue({
    ...currentRun.request, settings: { ...currentRun.request.settings, seed: randomSeed() }, takes,
  });
  const canRunAgain = Boolean(currentRun) && currentRun.status === "done"
    && (currentRun.request?.settings?.seed != null || Boolean(currentRun.request?.scene));

  const pickMode = (next) => {
    setMode(next);
    setScene(null);
    // The photo in the middle is the first face, unless it is a picture a model drew.
    if (next === "identity" && !faces.length && primary
      && (!current.runId || STILL_A_PHOTO.includes(currentRun?.mode))) setFaces([primary]);
  };

  const restageMissed = faceMode && result?.mode === "identity" && result.engine === "kontext"
    && Boolean(identityCaps.engines?.pulid)
    && (result.likeness?.people || []).some((p) => LIKENESS_MISSED.includes(p.band));

  // Second step of "With other people": the chosen faces get their identities.
  const placeFaces = async () => {
    // A scene opened from the strip brings the photo it was asked for with.
    const face = sentFaces[0]?.url || scene?.sources[0];
    if (!scene || assign.person1 === null || !face) return;
    const settings = { face: assign.person1 + 1, weight: strength };
    if (person2.length && assign.person2 !== null) settings.person2_face = assign.person2 + 1;
    // The scene was rendered with these LoRAs, so the faces go on with the same ones.
    await enqueue({ mode: "identity", image: face, scene: scene.url, prompt: scene.prompt, settings,
      ...(scene.adapters?.length ? { adapters: scene.adapters, loraNames: scene.loraNames } : {}) });
  };

  const pickFace = (index) => {
    if (assignTarget === "person2" && person2.length) {
      setAssign((cur) => ({ person1: cur.person1 === index ? null : cur.person1, person2: index }));
      return;
    }
    setAssign((cur) => ({ person1: index, person2: cur.person2 === index ? null : cur.person2 }));
    if (person2.length) setAssignTarget("person2");
  };
  const facesReady = scene && assign.person1 !== null && (!person2.length || assign.person2 !== null);

  // Undo, redo and the quick tools by key, while nothing is being typed and no dialog is open.
  const keysRef = useRef(null);
  keysRef.current = { canUndo, canRedo, turn, pickMode };
  useEffect(() => {
    const onKey = (e) => {
      if (e.defaultPrevented || e.altKey || e.target.closest?.("input, textarea, select, [contenteditable='true'], [role='dialog']")
        || document.querySelector("[role='dialog']")) return;
      const keys = keysRef.current;
      const key = e.key.toLowerCase();
      if (e.ctrlKey || e.metaKey) {
        const back = key === "z" && !e.shiftKey;
        const forward = key === "y" || (key === "z" && e.shiftKey);
        if (!(back && keys.canUndo) && !(forward && keys.canRedo)) return;
        e.preventDefault();
        step(back ? -1 : 1);
      } else if (key === "r") {
        keys.turn("right");
      } else if (key === "c") {
        keys.pickMode("crop");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [step]);

  // An upscaled cut-out is as transparent as the one it was made from.
  const cutOutRun = result?.mode === "upscale"
    ? runs.find((r) => r.mode === "background" && r.result?.image_url === currentRun.request?.image) : currentRun;
  const cutOut = cutOutRun?.mode === "background" && !cutOutRun.result?.background;
  const resultSize = ["crop", "turn", "upscale"].includes(result?.mode) && result.width
    ? t("imageEdit.result.size", { width: result.width, height: result.height }) : null;
  const notes = result ? [
    resultSize,
    result.seed != null && t("imageEdit.result.seed", { seed: result.seed }),
    result.loras?.length > 0 && t("imageEdit.result.loras", { names: result.loras.join(", ") }),
    result.masked && t("imageEdit.result.masked"),
  ].filter(Boolean) : [];
  const iconAction = (key, label, Icon, onClick, { disabled = false, pressed } = {}) => (
    <Tooltip key={key} title={label}>
      <span>
        <IconButton size="small" onClick={onClick} disabled={disabled} aria-label={label} aria-pressed={pressed}
          color={pressed ? "primary" : "default"}>
          <Icon fontSize="small" />
        </IconButton>
      </span>
    </Tooltip>
  );
  const pictureInput = useRef(null);
  const canTurn = Boolean(primary) && !scene && !submitting;
  const tools = (
    <ImageTools mode={mode} modes={caps?.modes || null} onMode={pickMode} onTurn={turn} canTurn={canTurn} across={phone} t={t} />
  );

  // The panels were outlined boxes on the old two-column page; in a card frame they are plain sections.
  const cardBodySx = { p: 1, "& > .MuiPaper-outlined": { border: "none", backgroundColor: "transparent", backgroundImage: "none", p: 0.5 } };

  const pictureCard = (
    <Box sx={{ display: "flex", flexDirection: "column", gap: 0.5, p: 1, height: "100%", minHeight: phone ? 420 : 0, boxSizing: "border-box" }}>
      {phone && tools}
      <Stack direction="row" sx={{ alignItems: "center", flexWrap: "wrap" }}>
        {iconAction("undo", t("imageEdit.picture.undo"), UndoIcon, () => step(-1), { disabled: !canUndo })}
        {iconAction("redo", t("imageEdit.picture.redo"), RedoIcon, () => step(1), { disabled: !canRedo })}
        {iconAction("compare", t("imageEdit.picture.compare"), CompareIcon, () => setComparing((on) => !on),
          { disabled: !result?.sources?.length || Boolean(scene), pressed: comparing })}
        {iconAction("open", t("imageEdit.result.open"), OpenIcon,
          () => setLightbox(scene || { ...result, url: primary.url, prompt: result?.prompt || "" }), { disabled: !primary && !scene })}
        <Box sx={{ flex: 1 }} />
        {primary && !scene && (
          <Typography variant="caption" sx={{ color: "text.secondary", mx: 1 }}>
            {primary.full_width || primary.width} × {primary.full_height || primary.height}
          </Typography>
        )}
        {iconAction("change", t("imageEdit.picture.change"), AddPhotoIcon, () => pictureInput.current?.click())}
        {iconAction("close", t("imageEdit.photos.remove"), CloseIcon, () => { setScene(null); showPicture(null); }, { disabled: !primary && !scene })}
        <input ref={pictureInput} type="file" accept="image/*" multiple={several} hidden
          onChange={(e) => {
            const files = Array.from(e.target.files || []);
            if (files.length) takePictures(files[0], files);
            e.target.value = "";
          }} />
      </Stack>
      <ImageStage
        photo={primary}
        scene={scene?.faces.length ? scene : null}
        assign={assign}
        onPickFace={pickFace}
        crop={mode === "crop" && cropRect ? { rect: cropRect, shape: cropShape, minSide: modeCaps.min_side, onChange: setCropRect } : null}
        plan={mode === "expand" && expandCaps.adds_canvas && plan && plan.problem?.kind !== "none" ? plan : null}
        overlay={mode === "edit" && sentArea ? sentArea.strokes : null}
        before={comparing && result ? result.sources : null}
        beforeLabel={result?.ofScene ? t("imageEdit.history.scene") : null}
        transparent={cutOut}
        uploading={uploadingSlot === "picture"}
        addLabel={t(faceMode ? "imageEdit.photos.add" : several ? "imageEdit.photos.several" : "imageEdit.photos.editSource")}
        several={several}
        onFile={takePictures}
        onOpen={() => setLightbox({ ...result, url: primary.url, prompt: result?.prompt || "" })}
        t={t}
      />
      {scene && (
        <Box sx={{ display: "flex", flexDirection: "column", gap: 1 }}>
          <Typography variant="subtitle2">{t("imageEdit.scene.title")}</Typography>
          {scene.faces.length === 0 ? <Alert severity="warning">{t("imageEdit.scene.noFaces")}</Alert> : (
            <>
              <Typography variant="body2" sx={{ color: "text.secondary" }}>
                {assignTarget === "person2" && person2.length
                  ? t("imageEdit.scene.helpSecond") : t("imageEdit.scene.help")}
              </Typography>
              {person2.length > 0 && (
                <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                  <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.scene.pickFor")}</Typography>
                  <Chip size="small" label={t("imageEdit.scene.you")}
                    color={assignTarget === "person1" ? "success" : "default"}
                    onClick={() => setAssignTarget("person1")} />
                  <Chip size="small" label={t("imageEdit.scene.second")}
                    color={assignTarget === "person2" ? "info" : "default"}
                    onClick={() => setAssignTarget("person2")} />
                </Stack>
              )}
            </>
          )}
          <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
            <Button variant="contained" size="small" disabled={!facesReady || submitting} onClick={placeFaces}>
              {t("imageEdit.scene.apply")}
            </Button>
            <Button size="small" startIcon={<ReplayIcon />} disabled={Boolean(blocker) || submitting}
              onClick={() => run(randomSeed())}>
              {t("imageEdit.scene.newScene")}
            </Button>
          </Stack>
        </Box>
      )}
      {result && !scene && (
        <Box sx={{ display: "flex", flexDirection: "column", gap: 0.5 }}>
          {result.mode === "identity" && <LikenessReport likeness={result.likeness} ofScene={result.ofScene} t={t} />}
          {restageMissed && (
            <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.likeness.retryPulidHelp")}</Typography>
          )}
          {result.joinNotes.map((note) => (
            <Typography key={note} variant="caption" sx={{ color: "warning.main" }}>{t(`imageEdit.result.joinNotes.${note}`)}</Typography>
          ))}
          {notes.length > 0 && <Typography variant="caption" sx={{ color: "text.secondary" }}>{notes.join(" · ")}</Typography>}
          <Stack direction="row" spacing={0.5} useFlexGap sx={{ flexWrap: "wrap" }}>
            {restageMissed && (
              <Button size="small" variant="outlined" startIcon={<FaceIcon />}
                onClick={() => { setIdentityEngine("pulid"); setRetryWithPulid(true); }}>
                {t("imageEdit.likeness.retryPulid")}
              </Button>
            )}
            {canRunAgain && (
              <Button size="small" startIcon={<ReplayIcon />} disabled={submitting} onClick={again}>{t("imageEdit.result.again")}</Button>
            )}
            <Button size="small" startIcon={<TuneIcon />} onClick={() => loadRun(currentRun)}>{t("imageEdit.history.adjust")}</Button>
            <Button size="small" startIcon={<DownloadIcon />} component="a" href={result.url} download={downloadName(result)}>
              {t("imageEdit.result.download")}
            </Button>
            {result.mode === "upscale" && (
              <Button size="small" startIcon={<OpenIcon />} component="a" href={result.url} target="_blank" rel="noreferrer">
                {t("upscaling.result.openFullSize")}
              </Button>
            )}
            {current.documentId && (
              <Button size="small" startIcon={<SaveAsIcon />} onClick={() => setSavingBack(true)}>{t("imageEdit.picture.saveBack")}</Button>
            )}
            {seeded && result.seed != null && (
              <Button size="small" onClick={() => { setNewSeedEachRun(false); setSeed(result.seed); }}>
                {t("imageEdit.result.reuseSeed", { seed: result.seed })}
              </Button>
            )}
          </Stack>
        </Box>
      )}
    </Box>
  );

  const slots = (list, setList, max, { label, where, faceCheck = false }) => (
    <Grid container spacing={1}>
      {list.map((photo) => (
        <Grid key={photo.url} size={6}>
          <PhotoSlot photo={photo} label={label} onRemove={() => setList((cur) => cur.filter((p) => p.url !== photo.url))}
            faceCheck={faceCheck} needConsent={faceCheck} onConfirm={() => confirmLikeness(photo)} confirming={confirming === photo.url} t={t} />
        </Grid>
      ))}
      {list.length < max && (
        <Grid size={list.length ? 6 : 12}>
          <PhotoSlot photo={null} label={label} uploading={uploadingSlot === where} onFile={(file) => addPhoto(where, file)} t={t} />
        </Grid>
      )}
    </Grid>
  );

  const settingsCard = (
    <Stack spacing={2} sx={cardBodySx}>
      <Typography variant="body2" sx={{ color: "text.secondary" }}>{t(`imageEdit.modeHelp.${mode}`)}</Typography>
      {caps && !modeCaps.available && (
        <Alert
          severity="warning"
          action={modeCaps.install && (
            <Button size="small" onClick={() => setInstallId(modeCaps.install)}>{t("imageEdit.install")}</Button>
          )}
        >
          {modeCaps.reason}
        </Alert>
      )}
      {faceMode && (
        <Paper variant="outlined" sx={{ p: 2, display: "flex", flexDirection: "column", gap: 1.5 }}>
          <Typography variant="subtitle2">{t("imageEdit.photos.faces")}</Typography>
          {!restage && (
            <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.photos.facesHelp")}</Typography>
          )}
          {slots(sentFaces, setFaces, maxFaces, { where: "face", faceCheck: true,
            label: sentFaces.length ? t("imageEdit.photos.addAnother") : t("imageEdit.photos.add") })}
          <Box sx={{ display: "flex", flexDirection: "column", gap: 1, mt: 1 }}>
            <ToggleButtonGroup
              exclusive
              size="small"
              value={identityEngine}
              onChange={(_e, value) => {
                if (!value) return;
                setIdentityEngine(value);
                setScene(null);
              }}
            >
              <ToggleButton value="pulid" disabled={identityCaps.engines ? !identityCaps.engines.pulid : false}
                sx={{ textTransform: "none" }}>
                {t("imageEdit.identityEngine.pulid")}
              </ToggleButton>
              <ToggleButton value="kontext" disabled={!identityCaps.engines?.kontext} sx={{ textTransform: "none" }}>
                {t("imageEdit.identityEngine.kontext")}
              </ToggleButton>
            </ToggleButtonGroup>
            <Typography variant="caption" sx={{ color: "text.secondary" }}>
              {restage ? t("imageEdit.identityEngine.kontextHelp") : t("imageEdit.identityEngine.pulidHelp")}
            </Typography>
          </Box>
          {!restage && (
            <Box sx={{ display: "flex", flexDirection: "column", gap: 1, mt: 1 }}>
              <ToggleButtonGroup
                exclusive
                size="small"
                value={withOthers ? "others" : "only"}
                onChange={(_e, value) => {
                  if (!value) return;
                  setWithOthers(value === "others");
                  setScene(null);
                }}
              >
                <ToggleButton value="only" sx={{ textTransform: "none" }}>{t("imageEdit.people.only")}</ToggleButton>
                <ToggleButton value="others" sx={{ textTransform: "none" }}>{t("imageEdit.people.others")}</ToggleButton>
              </ToggleButtonGroup>
              <Typography variant="caption" sx={{ color: "text.secondary" }}>
                {withOthers ? t("imageEdit.people.othersHelp") : t("imageEdit.people.onlyHelp")}
              </Typography>
            </Box>
          )}
        </Paper>
      )}
      {mode === "identity" && withOthers && !restage && (
        <Paper variant="outlined" sx={{ p: 2, display: "flex", flexDirection: "column", gap: 1.5 }}>
          <Typography variant="subtitle2">{t("imageEdit.people.second")}</Typography>
          <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.people.secondHelp")}</Typography>
          {slots(person2, setPerson2, 2, { where: "person2", faceCheck: true,
            label: person2.length ? t("imageEdit.photos.addAnother") : t("imageEdit.people.addSecond") })}
        </Paper>
      )}
      {seeded && (
        <Paper variant="outlined" sx={{ p: 2, display: "flex", flexDirection: "column", gap: 1.5 }}>
          <TextField
            label={t(`imageEdit.prompt.${mode}`)}
            placeholder={t(`imageEdit.prompt.${mode}Placeholder`)}
            value={prompts[mode] || ""}
            onChange={(e) => setPrompts((cur) => ({ ...cur, [mode]: e.target.value }))}
            multiline
            minRows={3}
            fullWidth
            helperText={mode === "identity" ? t("imageEdit.prompt.identityHelp") : undefined}
          />
          {mode === "identity" && (
            <Stack
              direction="row"
              spacing={1}
              useFlexGap
              sx={{ alignItems: "center", flexWrap: "wrap" }}
            >
              <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.prompt.framing")}</Typography>
              {FRAMING.map((key) => (
                <Chip key={key} size="small" variant="outlined" label={t(`imageEdit.framing.${key}`)}
                  onClick={() => addFraming(key)} />
              ))}
            </Stack>
          )}
        </Paper>
      )}

      {mode === "edit" && primary && (
        <Paper variant="outlined" sx={{ p: 2, display: "flex", flexDirection: "column", gap: 1 }}>
          {takesArea && (
            <Box>
              <Stack direction="row" spacing={1} useFlexGap sx={{ alignItems: "center", flexWrap: "wrap" }}>
                <Button size="small" variant="outlined" startIcon={<BrushIcon />}
                  onClick={() => setPainting(true)}>
                  {paintedArea ? t("imageEdit.area.change") : t("imageEdit.area.paint")}
                </Button>
                {paintedArea && (
                  <Button size="small" onClick={() => setArea(null)}>{t("imageEdit.area.remove")}</Button>
                )}
              </Stack>
              <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 0.5 }}>
                {paintedArea ? t("imageEdit.area.on") : t("imageEdit.area.off")}
              </Typography>
            </Box>
          )}
          {!takesArea && paintedArea && (
            <Typography variant="caption" sx={{ color: "warning.main" }}>{t("imageEdit.area.notThisModel")}</Typography>
          )}
          {maxReferences > 0 && (
            <>
              <Typography variant="subtitle2">{t("imageEdit.photos.references")}</Typography>
              <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.photos.referencesHelp")}</Typography>
              {slots(sentReferences, setReferences, maxReferences, { where: "reference", label: t("imageEdit.photos.addReference") })}
            </>
          )}
        </Paper>
      )}

      {seeded && (
        <Paper variant="outlined" sx={{ p: 2, display: "flex", flexDirection: "column", gap: 2 }}>
          {mode === "identity" && (
            <>
              {!restage && (
                <FormControl size="small" fullWidth>
                  <InputLabel>{t("imageEdit.settings.size")}</InputLabel>
                  <Select value={size} label={t("imageEdit.settings.size")} onChange={(e) => setSize(e.target.value)}>
                    {SIZES.map((key) => (
                      <MenuItem key={key} value={key}>{t(`imageEdit.settings.sizes.${key}`)}</MenuItem>
                    ))}
                  </Select>
                </FormControl>
              )}
              {!restage && (
                <Box>
                  <Typography variant="body2" gutterBottom>
                    {t("imageEdit.settings.strength")}: {strength.toFixed(2)}
                  </Typography>
                  <Slider
                    value={strength}
                    min={0.8}
                    max={1.2}
                    step={0.05}
                    marks={[{ value: 0.8, label: "0.8" }, { value: 1.0, label: "1.0" }, { value: 1.2, label: "1.2" }]}
                    onChange={(_e, value) => setStrength(Number(value))}
                  />
                  <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.settings.strengthHelp")}</Typography>
                </Box>
              )}
            </>
          )}
          {mode === "edit" && (
            <>
              <FormControl size="small" fullWidth>
                <InputLabel>{t("imageEdit.settings.engine")}</InputLabel>
                <Select value={engine} label={t("imageEdit.settings.engine")} onChange={(e) => setEngine(e.target.value)}>
                  <MenuItem value="auto">{t("imageEdit.settings.engineAuto")}</MenuItem>
                  {(editCaps.engines || []).map((e) => (
                    <MenuItem key={e.id} value={e.model} disabled={!e.installed}>
                      {e.name}{e.installed ? "" : ` (${t("imageEdit.unavailable")})`}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              <TextField
                size="small"
                type="number"
                label={t("imageEdit.settings.steps")}
                helperText={t("imageEdit.settings.stepsHelp")}
                value={editSteps}
                onChange={(e) => setEditSteps(e.target.value)}
                sx={{ width: 180 }}
              />
            </>
          )}
          {mode === "expand" && (
            <>
              {!expandCaps.adds_canvas && expandCaps.available && (
                <Alert severity="info">{t("imageEdit.settings.insideFrame")}</Alert>
              )}
              <ExpandSettings photo={primary} unit={padUnit} onUnit={setPadUnit} sides={sides} onSides={setSides}
                plan={plan}
                problem={plan?.problem ? blocker : null} limits={expandLimits} t={t} />
              <TextField
                size="small"
                type="number"
                label={t("imageEdit.settings.steps")}
                helperText={t("imageEdit.settings.stepsHelp")}
                value={expandSteps}
                onChange={(e) => setExpandSteps(e.target.value)}
                sx={{ width: 180 }}
              />
            </>
          )}
          <Stack direction="row" spacing={2} useFlexGap sx={{ alignItems: "center", flexWrap: "wrap" }}>
            <TextField
              size="small"
              type="number"
              label={t("imageEdit.settings.seed")}
              value={seed}
              disabled={newSeedEachRun}
              onChange={(e) => setSeed(Math.max(0, Math.min(MAX_SEED, Number(e.target.value) || 0)))}
              sx={{ width: 180 }}
            />
            <FormControlLabel
              control={<Switch checked={newSeedEachRun} onChange={(e) => setNewSeedEachRun(e.target.checked)} />}
              label={t("imageEdit.settings.randomSeed")}
            />
          </Stack>
          <Box>
            <Stack direction="row" spacing={1.5} sx={{ alignItems: "center" }}>
              <Typography variant="body2">{t("imageEdit.settings.takes")}</Typography>
              <ToggleButtonGroup
                exclusive
                size="small"
                value={twoStep ? 1 : takes}
                disabled={twoStep}
                onChange={(_e, value) => value && setTakes(value)}
              >
                {Array.from({ length: MAX_TAKES }, (_x, i) => i + 1).map((n) => (
                  <ToggleButton key={n} value={n} sx={{ px: 1.5 }}>{n}</ToggleButton>
                ))}
              </ToggleButtonGroup>
            </Stack>
            <Typography variant="caption" sx={{ color: "text.secondary" }}>
              {twoStep ? t("imageEdit.settings.takesTwoStep") : t("imageEdit.settings.takesHelp")}
            </Typography>
          </Box>
          {loraFamily && (
            <EditLoraPicker
              loras={allLoras}
              family={loraFamily}
              familyLabel={caps?.lora_families?.[loraFamily] || loraFamily}
              selected={selectedLoras}
              strengths={loraStrengths}
              range={loraRange}
              max={maxLoras}
              onToggle={toggleLora}
              onStrength={(id, value) => setLoraStrengths((cur) => ({ ...cur, [id]: value }))}
              prompt={prompts[mode] || ""}
              onAddWords={addTriggerWords}
              onManage={() => setModelsOpen(true)}
              t={t}
            />
          )}
        </Paper>
      )}

      {mode === "crop" && (
        <Paper variant="outlined" sx={{ p: 2, display: "flex", flexDirection: "column", gap: 1.5 }}>
          <CropSettings photo={primary} rect={cropRect} shape={cropShape} minSide={modeCaps.min_side}
            onShape={pickCropShape} onChange={setCropRect} t={t} />
        </Paper>
      )}

      {mode === "upscale" && (
        <Paper variant="outlined" sx={{ p: 2, display: "flex", flexDirection: "column", gap: 2 }}>
          <UpscaleSettings photo={primary} caps={upscaleCaps} settings={upscaling} size={upscaled?.size || null} tooLarge={Boolean(upscaled?.tooLarge)}
            problem={upscaleProblem} already={Boolean(upscaled?.tooLarge && primary.upscaled)}
            onChange={(patch) => setUpscale((cur) => ({ ...cur, ...patch }))} starting={startingUpscaler} onStart={startUpscaler} t={t} />
        </Paper>
      )}

      {mode === "background" && (
        <Paper variant="outlined" sx={{ p: 2, display: "flex", flexDirection: "column", gap: 1.5 }}>
          <Typography variant="subtitle2">{t("imageEdit.backdrop.title")}</Typography>
          <Stack direction="row" spacing={1.5} useFlexGap sx={{ alignItems: "center", flexWrap: "wrap" }}>
            <ToggleButtonGroup
              exclusive
              size="small"
              value={BACKDROPS.includes(backdrop) ? backdrop : "custom"}
              onChange={(_e, value) => {
                if (!value) return;
                setBackdrop(value === "custom" ? "#808080" : value);
              }}
            >
              <ToggleButton value="transparent" sx={{ textTransform: "none" }}>{t("imageEdit.backdrop.transparent")}</ToggleButton>
              <ToggleButton value="#ffffff" sx={{ textTransform: "none" }}>{t("imageEdit.backdrop.white")}</ToggleButton>
              <ToggleButton value="#000000" sx={{ textTransform: "none" }}>{t("imageEdit.backdrop.black")}</ToggleButton>
              <ToggleButton value="custom" sx={{ textTransform: "none" }}>{t("imageEdit.backdrop.custom")}</ToggleButton>
            </ToggleButtonGroup>
            {!BACKDROPS.includes(backdrop) && (
              <Box
                component="input"
                type="color"
                value={backdrop}
                onChange={(e) => setBackdrop(e.target.value.toLowerCase())}
                aria-label={t("imageEdit.backdrop.pick")}
                sx={{ width: 44, height: 32, p: 0, border: "1px solid", borderColor: "divider", borderRadius: 1,
                  bgcolor: "transparent", cursor: "pointer" }}
              />
            )}
          </Stack>
          <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.backdrop.help")}</Typography>
        </Paper>
      )}
      {error && <Alert severity="error" onClose={() => setError(null)}>{error}</Alert>}
      {notice && !error && <Alert severity="info" onClose={() => setNotice(null)}>{notice}</Alert>}
      {blocker && caps && modeCaps.available && !(mode === "expand" && plan?.problem) && !(mode === "upscale" && source) && (
        <Typography variant="caption" sx={{ color: "text.secondary" }}>{blocker}</Typography>
      )}
    </Stack>
  );

  const madeCard = (
    <Box sx={{ display: "flex", flexDirection: phone ? "column" : "row", gap: 1.5, p: 1, minWidth: 0 }}>
      {runs.some((r) => r.status !== "done") && (
        <Box sx={{ flex: phone ? "none" : "0 0 300px", minWidth: 0 }}>
          <EditQueue runs={runs} onCancel={cancel} onRetry={retry} onAdjust={loadRun}
            onDelete={(r) => removeRun(r).catch((err) => setError(err.message))} onClear={clearUnfinished} t={t} />
        </Box>
      )}
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <MadeStrip runs={runs} selectedId={scene ? null : current?.runId || null} freshIds={fresh} onSelect={selectRun}
          onAdjust={loadRun} onDelete={removeRun} t={t} />
      </Box>
    </Box>
  );

  const card = (id, title, body, layout) => ({ id, title, body, layout });
  const settingsTitle = `${t("imageEdit.settings.title")}: ${t(`imageEdit.modes.${mode}`)}`;
  // A narrow page stacks the cards, with the tools in the picture's own card.
  const cards = phone ? [
    card("picture", t("imageEdit.picture.title"), pictureCard, { x: 0, y: 0, w: 175, h: 31 }),
    card("settings", settingsTitle, settingsCard, { x: 0, y: 31, w: 175, h: 30 }),
    card("made", t("imageEdit.made.title"), madeCard, { x: 0, y: 61, w: 175, h: 10 }),
  ] : [
    card("tools", t("imageEdit.tools.title"), tools, { x: 0, y: 0, w: 24, h: 63, minW: 16 }),
    card("picture", t("imageEdit.picture.title"), pictureCard, { x: 24, y: 0, w: 101, h: 63, minW: 40, minH: 24 }),
    card("settings", settingsTitle, settingsCard, { x: 125, y: 0, w: 50, h: 63, minW: 30 }),
    card("made", t("imageEdit.made.title"), madeCard, { x: 0, y: 63, w: 175, h: 15, minH: 12 }),
  ];

  return (
    <Box sx={{ display: "flex", flexDirection: "column", gap: 2 }}>
      <ResetSettingsButton onReset={resetSettings} />
      <PagePrimaryAction>
        <Tooltip title={blocker || ""} disableHoverListener={!blocker}>
          <span>
            <Button
              variant="contained"
              size="small"
              disabled={Boolean(blocker) || submitting || !caps}
              onClick={() => run()}
            >
              {mode === "identity" && withOthers && !restage ? t("imageEdit.run.identityScene") : t(`imageEdit.run.${mode}`)}
            </Button>
          </span>
        </Tooltip>
      </PagePrimaryAction>
      {mode !== "crop" && <GpuGateBanner needsGpu={mode === "upscale" ? "upscaling" : "imageEdit"} />}
      {capsError && <Alert severity="error">{t("imageEdit.capabilitiesFailed", { message: capsError })}</Alert>}
      {!caps && !capsError && <LinearProgress aria-label={t("imageEdit.loading")} />}
      <PageStatus>
        <StatusChip
          label={t("layout.board.status.queue")}
          value={
            !hasActive
              ? t("layout.board.status.idle")
              : rendering
                ? t("layout.board.status.running")
                : t("layout.board.status.queued")
          }
          tone={hasActive ? "warn" : "ok"}
        />
      </PageStatus>
      <CardWorkspace key={phone ? "phone" : "desktop"} boardKey={phone ? "image-edit-phone" : "image-edit"} version={2} cards={cards} narrowAtPx={110} />

      {savingBack && current?.documentId && result && (
        <SaveToLibraryDialog open picture={result.url} documentId={current.documentId} onClose={() => setSavingBack(false)}
          onSaved={(saved) => setNotice(t("imageEdit.picture.savedBack", { name: saved.filename }))} t={t} />
      )}

      {lightbox && (
        <ImageLightbox
          imageUrl={lightbox.url}
          imageName={lightbox.url.split("/").pop()}
          caption={lightbox.prompt}
          seed={lightbox.seed ?? null}
          onClose={() => setLightbox(null)}
        />
      )}

      <MaskPainter
        open={painting && Boolean(primary)}
        photo={primary}
        strokes={paintedArea?.strokes || null}
        saving={savingArea}
        onDone={saveArea}
        onClose={() => setPainting(false)}
        t={t}
      />

      <React.Suspense fallback={null}>
        {(installId || modelsOpen) && (
          <ImageModelsModal
            open
            installModelId={installId || undefined}
            onClose={() => {
              setInstallId(null);
              setModelsOpen(false);
              loadCaps();
            }}
            showMessage={(msg, severity) => {
              if (severity === "error") setError(msg);
            }}
          />
        )}
      </React.Suspense>
    </Box>
  );
};

export default ImageEditPage;
