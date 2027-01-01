// frontend/src/pages/ImageEditPage.jsx
// Image Edit: one place for every photo tool, with the mode chosen here rather
// than guessed from a chat message. Four modes that are each one backend tool, and a crop:
//   New scene, same face -> generate_identity (PuLID-FLUX, up to three faces)
//   Edit the photo       -> edit_image (Qwen-Image-Edit, FLUX Kontext, MOSS)
//   Expand               -> outpaint_image
//   Remove background    -> remove_background
//   Crop                 -> /image-edit/crop, on the processor, from the photo as it was sent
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
  CircularProgress,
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
} from "@mui/material";
import {
  AddPhotoAlternate as AddPhotoIcon,
  Close as CloseIcon,
  Download as DownloadIcon,
  Brush as BrushIcon,
  Edit as EditIcon,
  Face as FaceIcon,
  OpenInFull as OpenIcon,
  Replay as ReplayIcon,
  Tune as TuneIcon,
} from "@mui/icons-material";
import { useSearchParams } from "react-router-dom";
import ImageLightbox from "../components/images/ImageLightbox";
import EditLoraPicker from "../components/images/EditLoraPicker";
import MaskPainter from "../components/images/MaskPainter";
import PhotoCropper, { CropSettings } from "../components/images/PhotoCropper";
import ExpandSettings from "../components/images/ExpandSettings";
import { CROP_SHAPES, expandPlan, startingCrop } from "../utils/imageEditOps";
import { withTriggerWords } from "../utils/loraTriggerWords";
import lazyWithReload from "../utils/lazyWithReload";
import { guardedMediaSrc, isLocalAssetUrl } from "../utils/assetGuard";
import { ACTIVE_RUN, EditHistory, EditQueue } from "../components/images/EditRunsPanel";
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
  uploadMask,
  uploadPhoto,
} from "../api/imageEditService";
import { offerComfyInstall } from "../api/pluginsService";
import { useUiTranslation } from "../i18n";
import ResetSettingsButton from "../components/layout/ResetSettingsButton";
import { useOpeningSettings, useSaveSettings } from "../hooks/useSavedSettings";
import { clearSavedSettings } from "../utils/savedSettings";
import { CardWorkspace } from "../components/board";
import PageStatus, { PagePrimaryAction, StatusChip } from "../components/layout/PageStatus";
import { useModelsChanged } from "../stores/useModelDownloadsStore";
import GpuGateBanner from "../components/common/GpuGateBanner";

const ImageModelsModal = lazyWithReload(() => import("../components/modals/ImageModelsModal"));

const MODES = ["identity", "edit", "expand", "background", "crop"];
// The modes that run no prompted model: no words, seed, takes or LoRAs.
const PLAIN_MODES = ["background", "crop"];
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
// Shown behind a cut-out so its transparent area reads as transparent.
const CHECKERBOARD = {
  backgroundImage: "repeating-conic-gradient(rgba(128,128,128,0.35) 0% 25%, transparent 0% 50%)",
  backgroundSize: "16px 16px",
};

const randomSeed = () => Math.floor(Math.random() * MAX_SEED);

/** A finished run as the Result panel shows it, or null when it made no final picture. */
const resultOf = (run) => (run && run.status === "done" && run.result?.image_url && run.result.stage !== "scene" ? {
  id: run.id,
  url: run.result.image_url,
  mode: run.mode,
  prompt: run.request?.prompt || "",
  seed: run.result.seed ?? run.request?.settings?.seed ?? null,
  engine: run.request?.settings?.engine || null,
  loras: run.request?.loraNames || [],
  masked: Boolean(run.request?.mask),
  background: run.result.background || null,
  width: run.result.width || null,
  height: run.result.height || null,
  joinNotes: run.result.join_notes || [],
  sources: run.sources || [],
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

/** The face a photo's check found, drawn over its thumbnail. */
const FaceBox = ({ photo }) => {
  const face = photo?.faces?.faces?.[0];
  if (!face || !photo.width || !photo.height) return null;
  const [x0, y0, x1, y1] = face.box;
  return (
    <Box
      sx={{
        position: "absolute",
        left: `${(x0 / photo.width) * 100}%`,
        top: `${(y0 / photo.height) * 100}%`,
        width: `${((x1 - x0) / photo.width) * 100}%`,
        height: `${((y1 - y0) / photo.height) * 100}%`,
        border: "2px solid",
        borderColor: "success.main",
        borderRadius: 1,
        pointerEvents: "none",
      }}
    />
  );
};

const FaceStatus = ({ photo, t }) => {
  if (photo.checking) {
    return <Chip size="small" icon={<CircularProgress size={12} />} label={t("imageEdit.faces.checking")} />;
  }
  if (photo.faces) {
    const count = photo.faces.count || 0;
    if (!count) {
      return (
        <Tooltip title={t("imageEdit.faces.noneHelp")}>
          <Chip size="small" color="error" icon={<FaceIcon />} label={t("imageEdit.faces.none")} />
        </Tooltip>
      );
    }
    return (
      <Chip
        size="small"
        color="success"
        icon={<FaceIcon />}
        label={count > 1 ? t("imageEdit.faces.foundMany", { count }) : t("imageEdit.faces.found")}
      />
    );
  }
  if (photo.face_check_error) {
    return (
      <Tooltip title={photo.face_check_error}>
        <Chip size="small" label={t("imageEdit.faces.unavailable")} />
      </Tooltip>
    );
  }
  return null;
};

const LIKENESS_COLORS = { strong: "success", partial: "warning", not_taken: "error" };
// Bands below "strong" where the face was lost; a restage that lands here is offered a PuLID render.
const LIKENESS_MISSED = ["partial", "not_taken", "no_face"];

/** How close each person's face in the result is to their photos, as scored after the render. */
const LikenessReport = ({ likeness, t }) => {
  const people = likeness?.people || [];
  if (!people.length) return null;
  const named = people.length > 1;
  const spread = people.length === 1 ? people[0].faces_with_likeness : 0;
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

/** The scene with its faces numbered; clicking a face gives it to the person being chosen. */
const SceneChooser = ({ scene, assign, onPick, t }) => (
  <Box sx={{ position: "relative", width: "100%", aspectRatio: `${scene.width} / ${scene.height}` }}>
    <Box component="img" src={guardedMediaSrc(scene.url)} alt=""
      sx={{ width: "100%", height: "100%", display: "block", borderRadius: 1 }} />
    {scene.faces.map((face, i) => {
      const [x0, y0, x1, y1] = face.box;
      const who = assign.person1 === i ? "you" : assign.person2 === i ? "second" : null;
      const color = who === "you" ? "success.main" : who === "second" ? "info.main" : "warning.main";
      return (
        <Box
          key={i}
          role="button"
          tabIndex={0}
          aria-label={t("imageEdit.scene.faceNumber", { number: i + 1 })}
          onClick={() => onPick(i)}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") onPick(i);
          }}
          sx={{
            position: "absolute",
            left: `${(x0 / scene.width) * 100}%`,
            top: `${(y0 / scene.height) * 100}%`,
            width: `${((x1 - x0) / scene.width) * 100}%`,
            height: `${((y1 - y0) / scene.height) * 100}%`,
            border: "2px solid",
            borderColor: color,
            borderRadius: 1,
            cursor: "pointer",
            "&:hover": { bgcolor: "rgba(255,255,255,0.15)" },
          }}
        >
          <Box sx={{ position: "absolute", bottom: "100%", left: -2, mb: 0.25, px: 0.5, bgcolor: color,
            color: "common.black", fontSize: 12, fontWeight: 600, borderRadius: 0.5, whiteSpace: "nowrap" }}>
            {i + 1}{who ? ` · ${t(`imageEdit.scene.${who}`)}` : ""}
          </Box>
        </Box>
      );
    })}
  </Box>
);

/** One photo, or the tile that adds one. */
const PhotoSlot = ({
  photo, label, uploading, onFile, onRemove, faceCheck, needConsent, onConfirm, confirming, t,
  // The strokes of a painted area (a transparent PNG), tinted over the photo.
  overlay = null,
}) => {
  const inputRef = useRef(null);
  const [dragging, setDragging] = useState(false);

  const takeFiles = (files) => {
    const file = files && files[0];
    if (file) onFile(file);
  };

  if (!photo) {
    return (
      <Paper
        variant="outlined"
        role="button"
        tabIndex={0}
        onClick={() => inputRef.current?.click()}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") inputRef.current?.click();
        }}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          takeFiles(e.dataTransfer.files);
        }}
        sx={{
          p: 2,
          minHeight: 140,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          gap: 1,
          cursor: "pointer",
          borderStyle: "dashed",
          borderColor: dragging ? "primary.main" : "divider",
          textAlign: "center",
        }}
      >
        {uploading ? <CircularProgress size={28} /> : <AddPhotoIcon color="action" />}
        <Typography variant="body2" sx={{ color: "text.secondary" }}>
          {uploading ? t("imageEdit.photos.uploading") : label}
        </Typography>
        {!uploading && (
          <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.photos.drop")}</Typography>
        )}
        <input
          ref={inputRef}
          type="file"
          accept="image/*"
          hidden
          onChange={(e) => {
            takeFiles(e.target.files);
            e.target.value = "";
          }}
        />
      </Paper>
    );
  }

  return (
    <Paper variant="outlined" sx={{ p: 1, display: "flex", flexDirection: "column", gap: 1 }}>
      <Box sx={{ position: "relative", width: "100%", aspectRatio: `${photo.width} / ${photo.height}`, maxHeight: 260 }}>
        <Box
          component="img"
          src={guardedMediaSrc(photo.url)}
          alt={label}
          sx={{ width: "100%", height: "100%", objectFit: "contain", display: "block", borderRadius: 1 }}
        />
        {faceCheck && <FaceBox photo={photo} />}
        {overlay && (
          <Box component="img" src={overlay} alt="" sx={{ position: "absolute", inset: 0, width: "100%",
            height: "100%", objectFit: "contain", opacity: 0.55, pointerEvents: "none" }} />
        )}
        <IconButton
          size="small"
          onClick={onRemove}
          aria-label={t("imageEdit.photos.remove")}
          sx={{ position: "absolute", top: 4, right: 4, bgcolor: "rgba(0,0,0,0.55)", color: "white",
            "&:hover": { bgcolor: "rgba(0,0,0,0.75)" } }}
        >
          <CloseIcon fontSize="small" />
        </IconButton>
      </Box>
      {faceCheck && (
        <Stack direction="row" spacing={1} useFlexGap sx={{ alignItems: "center", flexWrap: "wrap" }}>
          <FaceStatus photo={photo} t={t} />
          {photo.consented && <Chip size="small" variant="outlined" label={t("imageEdit.consent.confirmed")} />}
        </Stack>
      )}
      {needConsent && !photo.consented && (
        <Alert severity="info" icon={false} sx={{ py: 0.5 }}>
          <Typography variant="caption" component="p" sx={{ mb: 1 }}>{t("imageEdit.consent.question")}</Typography>
          <Button size="small" variant="outlined" onClick={onConfirm} disabled={confirming}>
            {t("imageEdit.consent.confirm")}
          </Button>
        </Alert>
      )}
    </Paper>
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
};

const ImageEditPage = () => {
  const { t } = useUiTranslation();

  const [caps, setCaps] = useState(null);
  const [capsError, setCapsError] = useState(null);
  const opening = useOpeningSettings(SAVED_SETTINGS_PAGE, SETTING_DEFAULTS);
  const [mode, setMode] = useState(MODES.includes(opening.mode) ? opening.mode : SETTING_DEFAULTS.mode);
  // The first photo is shared by every mode; extra photos belong to a mode.
  const [primary, setPrimary] = useState(null);
  const [extras, setExtras] = useState({ identity: [], edit: [] });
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
  // The run shown in the Result panel.
  const [selectedId, setSelectedId] = useState(null);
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
  const addPhotoRef = useRef(null);
  // The area painted over the photo to edit: { photo, url, strokes }, for that photo only.
  const [area, setArea] = useState(null);
  const [painting, setPainting] = useState(false);
  const [savingArea, setSavingArea] = useState(false);
  const [searchParams, setSearchParams] = useSearchParams();
  const openedLinkRef = useRef(false);

  const strengthRestored = useRef(opening.restored);
  const openingModeChecked = useRef(false);
  const defaultStrength = useRef(SETTING_DEFAULTS.strength);
  // Saved once the capabilities have had their say on restored engines.
  useSaveSettings(
    SAVED_SETTINGS_PAGE,
    { mode, size, strength, engine, editSteps, padUnit, pad, padPercent, cropShape, identityEngine,
      expandSteps, takes, backdrop, selectedLoras, loraStrengths },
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

  useEffect(() => {
    loadCaps();
  }, [loadCaps]);

  const modeCaps = caps?.modes?.[mode] || {};
  const identityCaps = caps?.modes?.identity || {};
  const editCaps = caps?.modes?.edit || {};
  const faceMode = mode === "identity";
  const restage = faceMode && identityEngine === "kontext";
  const maxExtras = mode === "identity"
    ? (restage ? 0 : Math.max(0, (identityCaps.max_references || 3) - 1))
    : mode === "edit" && (engine === "auto" || engine === "qwen-image-edit")
      ? Math.max(0, (editCaps.max_references || 1) - 1)
      : 0;
  const modeExtras = (extras[mode] || []).slice(0, maxExtras);
  const photos = [primary, ...modeExtras].filter(Boolean);
  const secondPhotos = faceMode && withOthers && !restage ? person2 : [];
  const facePhotos = faceMode ? [...photos, ...secondPhotos] : [];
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
      const mark = (patch) => {
        setPrimary((cur) => (cur?.url === photo.url ? { ...cur, ...patch } : cur));
        setExtras((cur) => ({
          ...cur,
          identity: cur.identity.map((p) => (p.url === photo.url ? { ...p, ...patch } : p)),
        }));
        setPerson2((cur) => cur.map((p) => (p.url === photo.url ? { ...p, ...patch } : p)));
      };
      mark({ checking: true });
      try {
        const res = await checkFaces(photo.url);
        mark({ ...res.data, checking: false });
      } catch (err) {
        mark({ checking: false, face_check_error: err.message });
      }
    });
    // photos is derived each render; which photos and whether each was checked is what matters.
  }, [faceMode, facePhotos.map((p) => `${p.url}:${Boolean(p.faces)}`).join("|")]);

  const addPhoto = async (where, file) => {
    if (!file.type.startsWith("image/")) {
      setError(t("imageEdit.photos.notAnImage"));
      return;
    }
    const slot = where !== "pasted" ? where
      : primary && modeExtras.length < maxExtras ? "extra" : "primary";
    setError(null);
    setUploadingSlot(slot);
    try {
      const res = await uploadPhoto(file, { checkFaces: faceMode });
      const photo = res.data;
      if (slot === "primary") setPrimary(photo);
      else if (slot === "person2") setPerson2((cur) => [...cur, photo]);
      else setExtras((cur) => ({ ...cur, [mode]: [...(cur[mode] || []), photo] }));
    } catch (err) {
      setError(t("imageEdit.photos.uploadFailed", { message: err.message }));
    } finally {
      setUploadingSlot(null);
    }
  };

  addPhotoRef.current = addPhoto;

  // A picture on the clipboard is added like a dropped one: the photo, then a
  // reference where the mode takes one, else it replaces the photo.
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

  // Opened from another page's picture (?image=<its address on this install>):
  // the picture is copied in as the photo to edit.
  useEffect(() => {
    const incoming = searchParams.get("image");
    if (!incoming || openedLinkRef.current) return;
    openedLinkRef.current = true;
    setSearchParams((cur) => {
      const next = new URLSearchParams(cur);
      next.delete("image");
      return next;
    }, { replace: true });
    if (!isLocalAssetUrl(incoming)) return;
    setMode("edit");
    (async () => {
      try {
        const response = await fetch(incoming);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const blob = await response.blob();
        const name = decodeURIComponent(incoming.split("?")[0].split("/").pop() || "") || "picture.png";
        await addPhotoRef.current?.("primary", new File([blob], name, { type: blob.type || "image/png" }));
      } catch (err) {
        setError(t("imageEdit.photos.uploadFailed", { message: err.message }));
      }
    })();
  }, [searchParams, setSearchParams, t]);

  const removePhoto = (photo) => {
    if (person2.some((p) => p.url === photo.url)) {
      setPerson2((cur) => cur.filter((p) => p.url !== photo.url));
    } else if (primary?.url === photo.url) {
      const [next, ...rest] = modeExtras;
      setPrimary(next || null);
      if (next) setExtras((cur) => ({ ...cur, [mode]: rest }));
    } else {
      setExtras((cur) => ({ ...cur, [mode]: (cur[mode] || []).filter((p) => p.url !== photo.url) }));
    }
  };

  const confirmLikeness = async (photo) => {
    setConfirming(photo.url);
    try {
      await recordConsent(photo.url);
      const mark = (p) => (p?.url === photo.url ? { ...p, consented: true } : p);
      setPrimary(mark);
      setExtras((cur) => ({ ...cur, identity: cur.identity.map(mark), edit: cur.edit.map(mark) }));
      setPerson2((cur) => cur.map(mark));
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
    if (!primary) return t("imageEdit.run.needPhoto");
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
    return null;
  }, [caps, modeCaps, editCaps, engine, primary, mode, restage, facePhotos, prompts, plan, padUnit, cropRect, cropsNothing, t]);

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

  // A run started here that has finished: its picture goes to the Result
  // panel, a scene to the face chooser, a failure to the error line.
  useEffect(() => {
    runs.forEach((r) => {
      if (!watchedRef.current.has(r.id) || ACTIVE_RUN.includes(r.status)) return;
      watchedRef.current.delete(r.id);
      if (r.status === "failed") {
        setError(r.error || t("imageEdit.result.failed"));
      } else if (r.status === "done" && r.result?.stage === "scene") {
        openScene(r);
      } else if (r.status === "done") {
        if (r.request?.scene) setScene(null);
        setSelectedId(r.id);
      }
    });
  }, [runs, t]);

  const openScene = (r) => {
    const faces = r.result?.faces || [];
    setScene({ url: r.result.image_url, faces, width: r.result.width, height: r.result.height,
      seed: r.result.seed, prompt: r.request?.prompt || "", sources: r.sources || [],
      adapters: r.request?.adapters || [], loraNames: r.request?.loraNames || [] });
    setAssign({ person1: faces.length === 1 ? 0 : null, person2: null });
    setAssignTarget(faces.length === 1 ? "person2" : "person1");
  };

  const result = resultOf(runs.find((r) => r.id === selectedId));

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
      if (!offerComfyInstall(err, () => enqueue(request))) {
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
      if (!offerComfyInstall(err, () => retry(r))) {
        setError(t("imageEdit.run.startFailed", { message: err.message }));
      }
    }
  };

  // Rejects with the reason, which the confirmation shows.
  const removeRun = async (r) => {
    await deleteRun(r.id);
    if (selectedId === r.id) setSelectedId(null);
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
    if (r.result?.stage === "scene") {
      openScene(r);
      return;
    }
    setScene(null);
    setSelectedId(r.id);
  };

  // Adjust and retry: an earlier run's photos, words and settings go back into the form.
  const loadRun = async (r) => {
    const asked = r.request || {};
    const settings = asked.settings || {};
    const faces = r.mode === "identity";
    setError(null);
    try {
      const row = async (url, check) => (await photoInfo(url, check)).data;
      const first = await row(asked.image, faces);
      const refs = await Promise.all((asked.references || []).map((url) => row(url, faces)));
      const second = await Promise.all((asked.person2 || []).map((url) => row(url, true)));
      const strokes = r.mode === "edit" && asked.mask ? await maskToStrokes(asked.mask).catch(() => null) : null;
      setMode(r.mode);
      setPrimary(first);
      if (r.mode === "identity" || r.mode === "edit") setExtras((cur) => ({ ...cur, [r.mode]: refs }));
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

  // Cut at once: the answer is the finished run.
  const crop = async () => {
    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const res = await cropPhoto({ image: primary.url, settings: { ...cropRect, shape: cropShape } });
      const made = res.data?.runs?.[0];
      setRuns((cur) => [made, ...cur]);
      setScene(null);
      setSelectedId(made.id);
    } catch (err) {
      setError(t("imageEdit.crop.failed", { message: err.message }));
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
      image: primary.url,
      references: modeExtras.map((p) => p.url),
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

  const restageMissed = faceMode && result?.mode === "identity" && result.engine === "kontext"
    && Boolean(identityCaps.engines?.pulid)
    && (result.likeness?.people || []).some((p) => LIKENESS_MISSED.includes(p.band));

  // Second step of "With other people": the chosen faces get their identities.
  const placeFaces = async () => {
    if (!scene || assign.person1 === null || !primary) return;
    const settings = { face: assign.person1 + 1, weight: strength };
    if (person2.length && assign.person2 !== null) settings.person2_face = assign.person2 + 1;
    // The scene was rendered with these LoRAs, so the faces go on with the same ones.
    await enqueue({ mode: "identity", image: primary.url, scene: scene.url, prompt: scene.prompt, settings,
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

  // The result becomes the photo, in Edit the photo where a model for it is installed.
  const editResult = async (entry) => {
    setError(null);
    // Nothing runs on the photo it replaces while it opens.
    setSubmitting(true);
    try {
      const res = await photoInfo(entry.url);
      setPrimary(res.data);
      if (caps?.modes?.edit?.available) setMode("edit");
    } catch (err) {
      setError(t("imageEdit.photos.uploadFailed", { message: err.message }));
    } finally {
      setSubmitting(false);
    }
  };

  const photoSlots = () => {
    const label = mode === "identity" ? t("imageEdit.photos.add")
      : mode === "edit" ? t("imageEdit.photos.editSource") : t("imageEdit.photos.source");
    const slots = [
      <PhotoSlot
        key={primary?.url || "primary"}
        photo={primary}
        label={label}
        uploading={uploadingSlot === "primary"}
        onFile={(file) => addPhoto("primary", file)}
        onRemove={() => removePhoto(primary)}
        faceCheck={faceMode}
        needConsent={faceMode}
        onConfirm={() => confirmLikeness(primary)}
        confirming={confirming === primary?.url}
        overlay={mode === "edit" && sentArea ? sentArea.strokes : null}
        t={t}
      />,
    ];
    modeExtras.forEach((photo) => {
      slots.push(
        <PhotoSlot
          key={photo.url}
          photo={photo}
          label={label}
          onFile={() => {}}
          onRemove={() => removePhoto(photo)}
          faceCheck={faceMode}
          needConsent={faceMode}
          onConfirm={() => confirmLikeness(photo)}
          confirming={confirming === photo.url}
          t={t}
        />,
      );
    });
    if (primary && modeExtras.length < maxExtras) {
      slots.push(
        <PhotoSlot
          key="extra"
          photo={null}
          label={mode === "edit" ? t("imageEdit.photos.addReference") : t("imageEdit.photos.addAnother")}
          uploading={uploadingSlot === "extra"}
          onFile={(file) => addPhoto("extra", file)}
          t={t}
        />,
      );
    }
    return slots;
  };

  const resultSize = result?.mode === "crop"
    ? t("imageEdit.result.size", { width: result.width, height: result.height }) : null;
  const resultSources = result?.sources?.length ? result.sources : photos.map((p) => p.url);

  // The panels were outlined boxes on the old two-column page; in a card frame they are plain sections.
  const cardBodySx = { p: 1, "& > .MuiPaper-outlined": { border: "none", backgroundColor: "transparent", backgroundImage: "none", p: 0.5 } };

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
      {mode !== "crop" && <GpuGateBanner needsGpu="imageEdit" />}
      {capsError && <Alert severity="error">{t("imageEdit.capabilitiesFailed", { message: capsError })}</Alert>}
      {!caps && !capsError && <LinearProgress aria-label={t("imageEdit.loading")} />}

      <ToggleButtonGroup
        exclusive
        value={mode}
        onChange={(_e, value) => value && setMode(value)}
        size="small"
        sx={{ flexWrap: "wrap" }}
      >
        {MODES.map((m) => (
          <ToggleButton key={m} value={m} sx={{ textTransform: "none", px: 2 }}>
            {t(`imageEdit.modes.${m}`)}
            {caps && !caps.modes?.[m]?.available && (
              <Chip size="small" label={t("imageEdit.unavailable")} sx={{ ml: 1, height: 18 }} />
            )}
          </ToggleButton>
        ))}
      </ToggleButtonGroup>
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
      {/* Three cards on the shared board: the photos, how to edit them, and what came out. */}
      <CardWorkspace
        boardKey="image-edit"
        cards={[
          {
            id: "photos",
            title: t("imageEdit.photos.source"),
            layout: { x: 0, y: 0, w: 55, h: 78 },
            body: (
              <Stack spacing={2} sx={cardBodySx}>
            <Paper variant="outlined" sx={{ p: 2, display: "flex", flexDirection: "column", gap: 1.5 }}>
              <Typography variant="subtitle2">
                {mode === "identity" ? t("imageEdit.photos.faces")
                  : mode === "edit" ? t("imageEdit.photos.editSource") : t("imageEdit.photos.source")}
              </Typography>
              {mode === "identity" && !restage && (
                <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.photos.facesHelp")}</Typography>
              )}
              {mode === "crop" && cropRect ? (
                <PhotoCropper photo={primary} rect={cropRect} shape={cropShape} minSide={modeCaps.min_side}
                  onChange={setCropRect} onRemove={() => removePhoto(primary)} t={t} />
              ) : (
                <Grid container spacing={1}>
                  {photoSlots().map((slot) => (
                    <Grid key={slot.key} size={{ xs: 12, sm: photos.length > 0 ? 6 : 12 }}>{slot}</Grid>
                  ))}
                </Grid>
              )}
              {mode === "edit" && primary && takesArea && (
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
              {mode === "edit" && primary && !takesArea && paintedArea && (
                <Typography variant="caption" sx={{ color: "warning.main" }}>{t("imageEdit.area.notThisModel")}</Typography>
              )}
              {mode === "edit" && maxExtras > 0 && primary && (
                <Typography variant="caption" sx={{ color: "text.secondary" }}>
                  {t("imageEdit.photos.references")}: {t("imageEdit.photos.referencesHelp")}
                </Typography>
              )}
              {mode === "identity" && (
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
              )}
              {mode === "identity" && !restage && (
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

            {mode === "identity" && withOthers && !restage && (
              <Paper variant="outlined" sx={{ p: 2, display: "flex", flexDirection: "column", gap: 1.5 }}>
                <Typography variant="subtitle2">{t("imageEdit.people.second")}</Typography>
                <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.people.secondHelp")}</Typography>
                <Grid container spacing={1}>
                  {person2.map((photo) => (
                    <Grid key={photo.url} size={{ xs: 12, sm: 6 }}>
                      <PhotoSlot
                        photo={photo}
                        label={t("imageEdit.people.second")}
                        onFile={() => {}}
                        onRemove={() => removePhoto(photo)}
                        faceCheck
                        needConsent
                        onConfirm={() => confirmLikeness(photo)}
                        confirming={confirming === photo.url}
                        t={t}
                      />
                    </Grid>
                  ))}
                  {person2.length < 2 && (
                    <Grid size={{ xs: 12, sm: person2.length ? 6 : 12 }}>
                      <PhotoSlot
                        photo={null}
                        label={person2.length ? t("imageEdit.photos.addAnother") : t("imageEdit.people.addSecond")}
                        uploading={uploadingSlot === "person2"}
                        onFile={(file) => addPhoto("person2", file)}
                        t={t}
                      />
                    </Grid>
                  )}
                </Grid>
              </Paper>
            )}

              </Stack>
            ),
          },
          {
            id: "settings",
            title: t("imageEdit.settings.title"),
            layout: { x: 55, y: 0, w: 55, h: 78 },
            body: (
              <Stack spacing={2} sx={cardBodySx}>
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
            {blocker && caps && modeCaps.available && !(mode === "expand" && plan?.problem) && (
              <Typography variant="caption" sx={{ color: "text.secondary" }}>{blocker}</Typography>
            )}
              </Stack>
            ),
          },
          {
            id: "result",
            title: t("imageEdit.result.title"),
            layout: { x: 110, y: 0, w: 65, h: 78 },
            body: (
              <Box sx={cardBodySx}>
          <Paper variant="outlined" sx={{ p: 2, display: "flex", flexDirection: "column", gap: 1.5, minHeight: 320 }}>
            <EditQueue runs={runs} onCancel={cancel} onRetry={retry} onAdjust={loadRun}
              onDelete={(r) => removeRun(r).catch((err) => setError(err.message))} onClear={clearUnfinished} t={t} />
            {scene && (
              <Box sx={{ display: "flex", flexDirection: "column", gap: 1.5 }}>
                <Typography variant="subtitle2">{t("imageEdit.scene.title")}</Typography>
                {scene.faces.length === 0 ? (
                  <Alert severity="warning">{t("imageEdit.scene.noFaces")}</Alert>
                ) : (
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
                    <SceneChooser scene={scene} assign={assign} onPick={pickFace} t={t} />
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
            {!result && !scene && !hasActive && (
              <Typography variant="body2" sx={{ color: "text.secondary" }}>{t("imageEdit.result.empty")}</Typography>
            )}
            {result && !scene && (
              <>
                <Grid container spacing={1} sx={{ alignItems: "flex-start" }}>
                  <Grid size={4}>
                    <Typography variant="caption" sx={{ color: "text.secondary" }}>
                      {resultSources.length > 1 ? t("imageEdit.result.beforeMany") : t("imageEdit.result.before")}
                    </Typography>
                    <Stack spacing={0.5}>
                      {resultSources.map((url) => (
                        <Box key={url} component="img" src={guardedMediaSrc(url)} alt=""
                          sx={{ width: "100%", borderRadius: 1, display: "block" }} />
                      ))}
                    </Stack>
                  </Grid>
                  <Grid size={8}>
                    <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.result.after")}</Typography>
                    <Box
                      component="img"
                      src={guardedMediaSrc(result.url)}
                      alt={result.prompt}
                      onClick={() => setLightbox(result)}
                      sx={{ width: "100%", borderRadius: 1, display: "block", cursor: "zoom-in",
                        ...(result.mode === "background" && !result.background ? CHECKERBOARD : {}) }}
                    />
                  </Grid>
                </Grid>
                {result.mode === "identity" && <LikenessReport likeness={result.likeness} t={t} />}
                {restageMissed && (
                  <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.likeness.retryPulidHelp")}</Typography>
                )}
                {result.joinNotes.map((note) => (
                  <Typography key={note} variant="caption" sx={{ color: "warning.main" }}>{t(`imageEdit.result.joinNotes.${note}`)}</Typography>
                ))}
                {(resultSize || result.seed != null || result.loras?.length > 0 || result.masked) && (
                  <Typography variant="caption" sx={{ color: "text.secondary" }}>
                    {[
                      resultSize,
                      result.seed != null && t("imageEdit.result.seed", { seed: result.seed }),
                      result.loras?.length > 0 && t("imageEdit.result.loras", { names: result.loras.join(", ") }),
                      result.masked && t("imageEdit.result.masked"),
                    ].filter(Boolean).join(" · ")}
                  </Typography>
                )}
                <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
                  {restageMissed && (
                    <Button size="small" variant="outlined" startIcon={<FaceIcon />}
                      onClick={() => { setIdentityEngine("pulid"); setRetryWithPulid(true); }}>
                      {t("imageEdit.likeness.retryPulid")}
                    </Button>
                  )}
                  <Button size="small" startIcon={<OpenIcon />} onClick={() => setLightbox(result)}>
                    {t("imageEdit.result.open")}
                  </Button>
                  <Button size="small" startIcon={<DownloadIcon />} component="a" href={result.url}
                    download={result.url.split("/").pop()}>
                    {t("imageEdit.result.download")}
                  </Button>
                  <Button size="small" startIcon={<EditIcon />} disabled={submitting} onClick={() => editResult(result)}>
                    {t("imageEdit.result.useAsPhoto")}
                  </Button>
                  <Button size="small" startIcon={<TuneIcon />}
                    onClick={() => loadRun(runs.find((r) => r.id === result.id))}>
                    {t("imageEdit.history.adjust")}
                  </Button>
                  {result.mode === mode && mode !== "crop" && (
                    <Button size="small" startIcon={<ReplayIcon />} disabled={Boolean(blocker) || submitting}
                      onClick={() => run()}>
                      {t("imageEdit.result.again")}
                    </Button>
                  )}
                  {result.mode === mode && seeded && result.seed != null && (
                    <Button size="small" onClick={() => { setNewSeedEachRun(false); setSeed(result.seed); }}>
                      {t("imageEdit.result.reuseSeed", { seed: result.seed })}
                    </Button>
                  )}
                </Stack>
              </>
            )}
          </Paper>

          <EditHistory runs={runs} selectedId={scene ? null : selectedId} onSelect={selectRun}
            onAdjust={loadRun} onDelete={removeRun} t={t} />
              </Box>
            ),
          },
        ]}
      />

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
