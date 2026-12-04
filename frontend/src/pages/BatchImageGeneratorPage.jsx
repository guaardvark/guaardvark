// frontend/src/pages/BatchImageGeneratorPage.jsx
// Batch Image Generator - Mass image generation with progress tracking
// Integrates with unified progress system and real-time updates

import React, { useState, useCallback, useEffect, useRef, useMemo } from 'react';
import {
  Box,
  Typography,
  Button,
  Alert,
  Paper,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Tooltip,
  useTheme,
  useMediaQuery,
} from '@mui/material';
import {
  CloudDownload,
  PlayArrow,
} from '@mui/icons-material';

import { useImageProcesses } from '../contexts/UnifiedProgressContext';
import { useSearchParams } from 'react-router-dom';
import PageLayout from '../components/layout/PageLayout';
import PageStatus, { PagePrimaryAction, StatusChip } from '../components/layout/PageStatus';
import { usePageHasHeader } from '../components/layout/pageHeaderSlot';
import { useSnackbar } from '../components/common/SnackbarProvider';
import { useModelsChanged } from '../stores/useModelDownloadsStore';
import ResetSettingsButton from '../components/layout/ResetSettingsButton';
import { clearSavedSettings, readSavedSettings, savedValue, writeSavedSettings } from '../utils/savedSettings';
import { CardWorkspace } from '../components/board';
import ImageLightbox from '../components/images/ImageLightbox';
import useImageBatchQueue, { POLLABLE_STATUSES, TERMINAL_BATCH_STATUSES } from '../hooks/useImageBatchQueue';
import useJobsGate from '../hooks/useJobsGate';
import { formatUiError } from '../utils/uiError';
import { CommercialAckAction, licenseAckFrom, useCommercialAckRefresh } from '../components/models/CommercialBlock';
import { handleResponse } from '../api/apiClient';
import { deleteImageBatch } from '../api/imageBatchService';
import {
  COMFY_STILLS_FAMILIES,
  DEFAULT_MAX_WORKERS,
  ZIMAGE_GUIDANCE,
  ZIMAGE_PRESET_STEPS,
  ZIMAGE_STEPS,
  parseImageSeed,
  IMAGE_MAX_SEED,
  buildFinalPrompts,
  controlsModelFor,
  ignoresNegativeAndAnatomy,
  imageModelOption,
  isZimageModel,
  loraFamilyFor,
  modelFamily,
  modelInstallNeed,
  paramsForModel,
  promptStyleFor,
  qualityPresetsForModel,
  stepsChangeOf,
  stripCopyCounter,
  syncSamplingControls,
} from '../utils/batchImageSettings';
import lazyWithReload from '../utils/lazyWithReload';
import { withTriggerWords } from '../utils/loraTriggerWords';
import {
  batchToResume,
  createGalleryRefresher,
  imageProcessEvents,
  overlayLiveCounts,
} from '../utils/batchImageQueueWatch';
import { uiLocale, useUiTranslation } from '../i18n';
import ScheduleButton from '../components/jobs/ScheduleButton';
import { createScheduledBatch, WHEN } from '../api/nightShiftService';

// Recent Batches cards drawn at first and per Show more.
import useStableCallbacks from '../hooks/useStableCallbacks';
import { API_BASE, HISTORY_PAGE, encodeFilename } from '../components/images/imageGenPage';
import usePageFileDrop from '../hooks/usePageFileDrop';
import RecipeDropOverlay from '../components/share/RecipeDropOverlay';
import { firstRecipeAmong, takeStashedRecipe } from '../api/embeddedRecipeService';
import { matchModelId, splitLoras } from '../utils/embeddedRecipe';
import ImagePromptCard from "../components/images/cards/ImagePromptCard";
import ImageSettingsCard from "../components/images/cards/ImageSettingsCard";
import ImageLibraryCard from "../components/images/cards/ImageLibraryCard";

const ImageModelsModal = lazyWithReload(() => import('../components/modals/ImageModelsModal'));

const getFilenameFromPath = (path) => {
  if (!path) return null;
  return path.replace(/\\/g, '/').split('/').pop();
};

const mapBatchResultsToImages = (batchStatus) => {
  if (!batchStatus?.results) return [];
  return batchStatus.results
    .filter(r => r.success && r.image_path)
    .map(r => ({
      id: r.prompt_id,
      path: r.image_path,
      thumbnail: r.thumbnail_path,
      imageFilename: getFilenameFromPath(r.image_path),
      thumbnailFilename: getFilenameFromPath(r.thumbnail_path),
      // original_prompt is what the person typed; rewritten_prompt is the chat
      // model's version when one replaced it before rendering (details only).
      prompt: r.metadata?.original_prompt || '',
      rewrittenPrompt: r.metadata?.rewritten_prompt || '',
      metadata: r.metadata,
      batchId: batchStatus.batch_id,
    }));
};

const INPUT_MODES = ['single', 'bulk', 'csv', 'blueprint'];
// Recent Batches reloads at most this often while a batch is landing images.
const GALLERY_REFRESH_MS = 1500;

const debugLog = (...args) => {
  if (import.meta.env.DEV) {
    console.debug(...args);
  }
};

// Pull a renderable message out of an API error envelope or a fetch failure.
const errorMessageFrom = (payload, fallback) => formatUiError(payload) || fallback;

// Ready-made arrangements of the page's cards (175 columns, 100 rows; the board
// stretches the rows to the screen's height). The first is the default.
const IMAGE_GEN_LAYOUTS = [
  {
    // Prompt over settings on the left; results take the rest.
    id: "compose",
    labelKey: "layout.board.layouts.compose",
    layout: {
      prompt: { x: 0, y: 0, w: 80, h: 56 },
      settings: { x: 0, y: 56, w: 80, h: 44 },
      results: { x: 80, y: 0, w: 95, h: 100 },
    },
  },
  {
    id: "columns",
    labelKey: "layout.board.layouts.columns",
    layout: {
      prompt: { x: 0, y: 0, w: 62, h: 100 },
      settings: { x: 62, y: 0, w: 52, h: 100 },
      results: { x: 114, y: 0, w: 61, h: 100 },
    },
  },
  {
    // The library across the full width, for browsing what has been made.
    id: "library",
    labelKey: "layout.board.layouts.library",
    layout: {
      prompt: { x: 0, y: 0, w: 90, h: 48 },
      settings: { x: 90, y: 0, w: 85, h: 48 },
      results: { x: 0, y: 48, w: 175, h: 52 },
    },
  },
];
// Arrangement shape; 2 dropped the Queue card (now part of Results) and fills the screen.
const IMAGE_GEN_BOARD_VERSION = 2;

// The settings the page remembers between visits (utils/savedSettings), with
// the value each has on a first visit and after Reset settings.
const SAVED_SETTINGS_PAGE = 'imageGenerator';
const SETTING_DEFAULTS = {
  lookAndFeel: '',
  negativePrompt: '',
  quantity: 1,
  directorEnabled: false,
  directorGuidance: '',
  selectedPreset: 'auto',
  autoEnhance: true,
  enhanceAnatomy: true,
  enhanceFaces: true,
  enhanceHands: true,
};
const PARAM_DEFAULTS = {
  model: 'auto',
  // On Auto, the model the sampling controls below are set for: what Auto
  // renders with here (auto_model of /batch-image/models). Sent with the
  // batch so intake knows the steps were picked for that model.
  sampling_model: null,
  style: 'realistic',
  quality_preset: 'standard',
  // Modern family defaults (zimage / auto) — HF Turbo recipe 9/0, not SD-era 512/20/7.5
  width: 1024,
  height: 1024,
  steps: 9,
  steps_explicit: false,
  guidance: 0.0,
  max_workers: DEFAULT_MAX_WORKERS,
  preserve_order: true,
  generate_thumbnails: true,
  save_metadata: true,
};
const plainObject = (value) => (value && typeof value === 'object' && !Array.isArray(value) ? value : null);

/** The settings to open with: what was saved, each falling back to its default. */
const openingSettings = () => {
  const saved = readSavedSettings(SAVED_SETTINGS_PAGE);
  const settings = {};
  Object.entries(SETTING_DEFAULTS).forEach(([key, fallback]) => {
    settings[key] = savedValue(saved, key, fallback);
  });
  const params = plainObject(saved?.params) || {};
  settings.params = { ...PARAM_DEFAULTS };
  Object.entries(PARAM_DEFAULTS).forEach(([key, fallback]) => {
    settings.params[key] = savedValue(params, key, fallback);
  });
  settings.selectedAdapters = Array.isArray(saved?.selectedAdapters) ? saved.selectedAdapters : [];
  settings.selectedEncoders = plainObject(saved?.selectedEncoders) || {};
  return settings;
};

const BatchImageGeneratorPage = ({ embedded = false }) => {
  const { t, language } = useUiTranslation();
  const theme = useTheme();
  const [searchParams, setSearchParams] = useSearchParams();
  const isXs = useMediaQuery(theme.breakpoints.down('sm'));
  const isSm = useMediaQuery(theme.breakpoints.between('sm', 'md'));

  // Calculate responsive columns for ImageList
  const imageListCols = isXs ? 2 : isSm ? 3 : 4;

  // State management
  const [inputMode, setInputMode] = useState('single'); // 'single' (default, whole text as one prompt), 'bulk', 'csv', or 'blueprint'
  const [batchItems, setBatchItems] = useState(''); // Bulk textarea input like FileGenerationPage
  const [opening] = useState(openingSettings);
  const [lookAndFeel, setLookAndFeel] = useState(opening.lookAndFeel); // Style/aesthetic to apply to all prompts
  const [negativePrompt, setNegativePrompt] = useState(opening.negativePrompt);
  const [csvFile, setCsvFile] = useState(null);
  const [blueprintFile, setBlueprintFile] = useState(null);
  const [quantity, setQuantity] = useState(opening.quantity); // Number of images to generate
  const [activeBatch, setActiveBatch] = useState(null);
  const [batchHistory, setBatchHistory] = useState([]);
  const [clearedBatchIds, setClearedBatchIds] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem('clearedImageBatchIds') || '[]');
    } catch (e) {
      return [];
    }
  });
  const [generatedImages, setGeneratedImages] = useState([]);
  const [lightboxImage, setLightboxImage] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  // Set with an error that Commercial-safe models can lift once a licence is confirmed.
  const [licenceAsk, setLicenceAsk] = useState(null);
  const [success, setSuccess] = useState('');
  // Confirmations go to the app's toast, so they do not push the cards down.
  const toast = useSnackbar();
  useEffect(() => {
    if (!success) return;
    toast?.showMessage(success, 'success');
    setSuccess('');
  }, [success, toast]);
  // Typed seed; blank gives every image its own seed.
  const [seedText, setSeedText] = useState('');
  const [imageModelsModalOpen, setImageModelsModalOpen] = useState(false);
  // Set by an Install button: Manage models opens on that row and starts it.
  const [installModelId, setInstallModelId] = useState(null);
  const [showPromptPreview, setShowPromptPreview] = useState(false);
  // Where the offline generator renders ("cuda", "mps", "cpu"); from /batch-image/status.
  // On a CUDA card the worker renders one picture at a time whatever Max Workers
  // says (batch_image_generator: one pipeline on one card), so the page shows that.
  const [generatorDevice, setGeneratorDevice] = useState(null);
  // Why Recent Batches could not be loaded; shown instead of "No image batches found".
  const [historyError, setHistoryError] = useState(null);
  const { gpuBusy, blockReason, blockDetail } = useJobsGate({ submitMode: 'queue' });

  // Director intelligence (new) — expand high-level concept via media_director (same as MV)
  const [directorEnabled, setDirectorEnabled] = useState(opening.directorEnabled);
  const [directorGuidance, setDirectorGuidance] = useState(opening.directorGuidance);
  const [isExpanding, setIsExpanding] = useState(false);

  // Content type + quality enhancement state
  const [selectedPreset, setSelectedPreset] = useState(opening.selectedPreset); // 'auto' = auto-detect
  const [autoEnhance, setAutoEnhance] = useState(opening.autoEnhance);
  const [enhanceAnatomy, setEnhanceAnatomy] = useState(opening.enhanceAnatomy);
  const [enhanceFaces, setEnhanceFaces] = useState(opening.enhanceFaces);
  const [enhanceHands, setEnhanceHands] = useState(opening.enhanceHands);
  // Character casting: selected subject ids whose LoRA + trigger get applied.
  const [castSubjectIds, setCastSubjectIds] = useState([]);

  // Pre-cast a character when arriving from the Cast Library "Generate" button
  // (/batch-images?character=<id>).
  useEffect(() => {
    const cid = searchParams.get('character');
    if (cid) setCastSubjectIds([parseInt(cid, 10)]);
  }, [searchParams]);

  // ?mode=bulk (or single, csv, blueprint) opens that input mode.
  const modeParam = searchParams.get('mode');
  useEffect(() => {
    if (INPUT_MODES.includes(modeParam)) setInputMode(modeParam);
  }, [modeParam]);

  // Generation parameters
  const [params, setParams] = useState(opening.params);

  // Refs
  const fileInputRef = useRef(null);
  const blueprintFileInputRef = useRef(null);
  const pollingRef = useRef(null);
  // Tracks which batch polling is for; survives interval teardown so in-flight fetches
  // still apply (pollingRef is cleared on cleanup and must not gate result application).
  const pollingBatchIdRef = useRef(null);

  // Image-generation progress only: other jobs' events do not re-render the page.
  const imageProcesses = useImageProcesses();

  // Style options
  const styleOptions = useMemo(() => [
    { value: 'realistic', label: t('imagesBatch.styles.realistic') },
    { value: 'artistic', label: t('imagesBatch.styles.artistic') },
    { value: 'cartoon', label: t('imagesBatch.styles.cartoon') },
    { value: 'sketch', label: t('imagesBatch.styles.sketch') },
    { value: 'infographic', label: t('imagesBatch.styles.infographic') },
    { value: 'technical', label: t('imagesBatch.styles.technical') }
  ], [language]);

  // What Auto renders with today and how that model reads a prompt ('natural'
  // or 'tags'), from /batch-image/models: the same selection the batch uses.
  const [autoPromptStyle, setAutoPromptStyle] = useState(null);
  const [autoModel, setAutoModel] = useState(null);
  // How Auto picks: 'settings' (every prompt renders with autoModel) or
  // 'router' (per prompt; autoRouterModels has more than one entry when prompts
  // can land on different models here).
  const [autoSource, setAutoSource] = useState(null);
  const [autoRouterModels, setAutoRouterModels] = useState([]);
  // Only the API's rows are state; the options, Auto included, are built at
  // render so their labels and notes follow the interface language.
  const [fetchedModelRows, setFetchedModelRows] = useState([]);
  const nameOfModel = (id) => {
    const row = fetchedModelRows.find((m) => m.id === id);
    return row ? (row.name || row.label || id) : id;
  };
  // Model options — fetched from the backend (/batch-image/models) so the list
  // never drifts from the canonical catalog. "Auto" renders with the Stills model
  // chosen in Settings > Generation; with none chosen it routes per prompt. Its
  // label names the model once the list says which.
  const autoVaries = autoSource === 'router' && autoRouterModels.length > 1;
  const AUTO_MODEL_OPTION = {
    value: 'auto',
    label: autoModel && !autoVaries
      ? t('imagesBatch.models.autoLabelModel', { model: nameOfModel(autoModel) })
      : t('imagesBatch.models.autoLabel'),
    description: t('imagesBatch.models.autoDescription'),
  };
  const modelOptions = useMemo(
    () => [AUTO_MODEL_OPTION, ...fetchedModelRows.map(imageModelOption)],
    [fetchedModelRows, language, autoModel, autoVaries],
  );
  // User LoRAs from Manage Image Models: rows from the same models call, and the
  // ids switched on for this run. Sent as adapters; the backend resolves files.
  const [userAdapters, setUserAdapters] = useState([]);
  // LoRAs added in Manage Image Models whose file is not on disk yet.
  const [notInstalledAdapterCount, setNotInstalledAdapterCount] = useState(0);
  const [selectedAdapters, setSelectedAdapters] = useState(opening.selectedAdapters);
  // User text encoders (Manage Image Models) and the one picked per slot for
  // this run, {slot: id}; an unpicked slot uses the shipped encoder.
  const [userEncoders, setUserEncoders] = useState([]);
  const [selectedEncoders, setSelectedEncoders] = useState(opening.selectedEncoders);
  // Models the backend filtered out (gated, unreachable). Listed read-only with the
  // reason — picking one used to mean a failed run or, worse, silent SD 1.5 output.
  const [unavailableModels, setUnavailableModels] = useState([]);
  // The model list has been asked for and answered (or failed); settings are
  // saved only after that, so a restored model is checked against it first.
  const [modelsChecked, setModelsChecked] = useState(false);

  // The model the sampling controls are for: the picked one, or on Auto the
  // model Auto renders with here, so presets, steps, guidance, sizes and the
  // family notes are that model's, as if it had been picked.
  const controlsModel = controlsModelFor(params.model, params.sampling_model);

  // Z-Image guard: guidance MUST be 0 (the model is CFG-free) and steps must follow
  // its own recipe. Without this, switching in from another family left that family's
  // settings applied - e.g. Realistic Vision "High" (30 steps / guidance 8.0), which
  // the Z-Image preset list cannot correct because it has no 'high' entry, so
  // qualityPresets.find() returns undefined and re-applying silently no-ops.
  // Keyed on model + preset only, so the steps slider stays usable afterwards.
  useEffect(() => {
    if (!isZimageModel(controlsModel)) return;
    setParams(prev => {
      if (!isZimageModel(controlsModelFor(prev.model, prev.sampling_model))) return prev;
      const wantedSteps = ZIMAGE_PRESET_STEPS[prev.quality_preset] ?? ZIMAGE_STEPS;
      // A typed step count is the person's choice, restored ones included.
      if (prev.steps_explicit && prev.guidance === ZIMAGE_GUIDANCE) return prev;
      if (prev.guidance === ZIMAGE_GUIDANCE && prev.steps === wantedSteps) return prev;
      return { ...prev, guidance: ZIMAGE_GUIDANCE, steps: wantedSteps, steps_explicit: false };
    });
  }, [controlsModel, params.quality_preset]);

  // `quiet`: a re-read in the background keeps the list it has when it fails.
  const loadImageModels = useCallback(async ({ quiet = false } = {}) => {
    try {
      const response = await fetch(`${API_BASE}/batch-image/models`);
      const data = await handleResponse(response, { quiet: true });
      if (data.success && data.data?.models) {
        setFetchedModelRows(data.data.models);
        if (data.data.auto_prompt_style) setAutoPromptStyle(data.data.auto_prompt_style);
        setAutoModel(data.data.auto_model || null);
        setAutoSource(data.data.auto_source || null);
        setAutoRouterModels(Array.isArray(data.data.auto_models) ? data.data.auto_models : []);
        setUnavailableModels(data.data.unavailable_models || []);
        // A LoRA or encoder Commercial-safe models refuses is not offered; Manage models says why.
        setUserAdapters((data.data.adapters || []).filter((a) => a.is_downloaded && !a.commercial_blocked));
        setNotInstalledAdapterCount((data.data.adapters || []).filter((a) => !a.is_downloaded).length);
        setUserEncoders((data.data.encoders || []).filter((e) => e.is_downloaded && !e.commercial_blocked));
      }
    } catch (e) {
      debugLog('Failed to load image models', e);
      if (quiet) return;
      // Only "Auto" is left to pick from; say why instead of a near-empty list.
      setError(t('imagesBatch.errors.modelsLoadFailed', { error: formatUiError(e) || t('imagesBatch.errors.requestFailed') }));
    } finally {
      setModelsChecked(true);
    }
  }, []);
  useCommercialAckRefresh(loadImageModels);
  // A model download can finish after its dialog closed.
  useModelsChanged('image', loadImageModels);

  useEffect(() => {
    loadImageModels();
  }, [loadImageModels]);

  // Settings > Generation can move Auto to another model while this page stays
  // open (another tab or window). Reading the list again when the page is shown
  // lets the sync effect set Auto's controls for that model before a batch is
  // sent; intake still corrects a batch sent from a page that missed it.
  useEffect(() => {
    let last = Date.now();
    const onShown = () => {
      if (document.visibilityState !== 'visible' || Date.now() - last < 5000) return;
      last = Date.now();
      loadImageModels({ quiet: true });
    };
    document.addEventListener('visibilitychange', onShown);
    window.addEventListener('focus', onShown);
    return () => {
      document.removeEventListener('visibilitychange', onShown);
      window.removeEventListener('focus', onShown);
    };
  }, [loadImageModels]);

  // Up to this size the selected model is measured to fit this machine's card (backend registry "high_res").
  const highResOkPixels = useMemo(
    () => (fetchedModelRows.find((m) => m.id === controlsModel) || {}).high_res_ok_pixels || null,
    [fetchedModelRows, controlsModel],
  );

  // LoRAs that stack on the model this render uses; Auto is read as the model
  // it renders with here (autoModel), of any LoRA family.
  // Picks for another family stay in selectedAdapters, so switching back
  // restores them, but they are neither shown as on nor sent.
  // `family` is the picked model's ('auto' on Auto), which text encoders need;
  // the sampling controls follow `controlsFamily`.
  const family = modelFamily(params.model);
  const controlsFamily = modelFamily(controlsModel);
  const loraFamily = loraFamilyFor(params.model, autoModel);
  const applicableAdapters = useMemo(
    () => userAdapters.filter((a) => (a.applies_to || []).includes(loraFamily)),
    [userAdapters, loraFamily],
  );
  // Installed text encoders for the selected model's family, grouped by slot.
  // Auto offers none: the backend matches encoders to an explicit model only
  // (user_image_models.resolve_user_encoders refuses them on 'auto').
  const encoderSlots = useMemo(() => {
    const bySlot = {};
    for (const e of userEncoders) {
      if (!(e.applies_to || []).includes(family)) continue;
      if (!bySlot[e.slot]) bySlot[e.slot] = { slot: e.slot, label: e.slot_label, encoders: [] };
      bySlot[e.slot].encoders.push(e);
    }
    return Object.values(bySlot);
  }, [userEncoders, family]);
  const pickedEncoderIds = encoderSlots
    .map((group) => selectedEncoders[group.slot])
    .filter((id) => id && encoderSlots.some((group) => group.encoders.some((e) => e.id === id)));

  // Quality presets — family-aware (see utils/batchImageSettings for the tables).
  const isFlux = controlsFamily === 'flux';
  const isQwenImage21 = controlsFamily === 'qwen-image-21';
  const isMossImage = controlsFamily === 'moss-image';
  const isFlux3Klein = controlsFamily === 'flux3-klein';
  const isH3Still = controlsFamily === 'minimax-h3-t2i';
  // Stills rendered by a ComfyUI graph: one picture at a time, 1K native, and a
  // guidance scale that is not SD-era CFG.
  const comfyStills = COMFY_STILLS_FAMILIES.has(controlsFamily);
  const isZimage = isZimageModel(controlsModel);
  const unusedNegAnat = ignoresNegativeAndAnatomy(controlsModel);
  // A prose model (Z-Image, and Auto while it resolves to one) reads tag
  // suffixes as scene content, so the backend never applies the content type
  // to it (offline_image_generator.enhance_prompt_for_quality, natural branch).
  const prosePrompts = promptStyleFor(params.model, modelOptions, autoPromptStyle) === 'natural';
  const modelLabel = modelOptions.find(m => m.value === params.model)?.label || params.model;
  const autoModelLabel = autoModel ? nameOfModel(autoModel) : null;
  const isModernDit = controlsFamily === 'auto' || controlsFamily === 'zimage' || controlsFamily.startsWith('krea');
  const qualityPresets = qualityPresetsForModel(controlsModel);
  // A selected character renders with its base model's steps and guidance (the
  // backend ignores the page's values), so those controls are locked while one is
  // picked. Every mode but CSV sends the cast.
  const castLocked = castSubjectIds.length > 0 && inputMode !== 'csv';
  const castLockedNote = t('imagesBatch.cast.lockedNote');
  // Why the LoRA picks do not reach this render: a CSV upload sends only the
  // generation params, and a cast character renders with its own LoRA (the
  // backend does not stack user LoRAs on it).
  const adaptersUnused = inputMode === 'csv' ? 'csv' : castLocked ? 'cast' : null;
  // What the sampling controls on Auto are for, in words: the model Auto
  // renders with and why, or that prompts can land on different models (then
  // the controls are the usual pick's, and say so). LoRAs that reach the render
  // pin every prompt to autoModel; a cast character sets its own sampling.
  const lorasPinAuto = !adaptersUnused && selectedAdapters.some((id) => applicableAdapters.some((a) => a.id === id));
  let autoControlsNote = null;
  if (params.model === 'auto' && autoModelLabel && !castLocked && inputMode !== 'blueprint') {
    if (autoVaries && !lorasPinAuto) {
      autoControlsNote = t('imagesBatch.advanced.autoControls.varies', {
        model: autoModelLabel,
        others: autoRouterModels.slice(1).map(nameOfModel).join(', '),
      });
    } else {
      autoControlsNote = t(
        autoSource === 'settings' ? 'imagesBatch.advanced.autoControls.settings' : 'imagesBatch.advanced.autoControls.router',
        { model: autoModelLabel },
      );
    }
  }
  // The prompt field trigger words go into: the single prompt, or every line in bulk.
  const triggerTarget = inputMode === 'single' || inputMode === 'bulk' ? inputMode : null;
  // The worker renders one picture at a time on a CUDA card (one pipeline, one
  // card), so Max Workers only applies elsewhere; the chip shows the real count.
  const oneAtATime = generatorDevice === 'cuda' || comfyStills;
  const effectiveWorkers = oneAtATime ? 1 : params.max_workers;
  const oneAtATimeNote = comfyStills && generatorDevice !== 'cuda'
    ? t('imagesBatch.workers.oneAtATimeModel', { model: isFlux ? 'FLUX' : isMossImage ? 'MOSS-Image' : isFlux3Klein ? 'FLUX 3 Klein' : isH3Still ? 'MiniMax H3' : 'Qwen-Image 2.1' })
    : t('imagesBatch.workers.oneAtATimeGpu');

  // Generating never downloads a model. A picked model that is not installed
  // holds Start until Install finishes. A character renders with its own base
  // model and blueprints use none, so neither waits on the picker.
  const installNeed = useMemo(
    () => ((inputMode === 'blueprint' || castLocked) ? null : modelInstallNeed(modelOptions, params.model)),
    [inputMode, castLocked, modelOptions, params.model],
  );
  const installBlocksStart = !!installNeed?.blocks;
  // Manage models; given a model id, it opens on that row and starts Install.
  const openModels = (installId = null) => {
    setInstallModelId(installId);
    setImageModelsModalOpen(true);
  };
  const installName = installNeed?.option.name;
  const installSizeGb = installNeed?.option.sizeGb;
  const installButton = useMemo(() => installNeed && (
    <Button
      color="inherit"
      size="small"
      startIcon={<CloudDownload />}
      onClick={() => openModels(installNeed.option.value)}
      sx={{ textTransform: 'none', whiteSpace: 'nowrap' }}
    >
      {t('imagesBatch.install.button')}
    </Button>
  ), [installNeed, language]);

  // Dimension presets — base + model-family 2K / Flux~2MP packs (filtered below)
  const dimensionPresetsBase = [
    // SD 1.5 / Standard presets
    { label: t('imagesBatch.dimensions.square', { width: 512, height: 512 }), width: 512, height: 512, pack: 'legacy' },
    { label: t('imagesBatch.dimensions.portrait', { width: 512, height: 768 }), width: 512, height: 768, pack: 'legacy' },
    { label: t('imagesBatch.dimensions.landscape', { width: 768, height: 512 }), width: 768, height: 512, pack: 'legacy' },
    { label: t('imagesBatch.dimensions.largeSquare', { width: 768, height: 768 }), width: 768, height: 768, pack: 'legacy' },
    { label: t('imagesBatch.dimensions.hdPortrait', { width: 512, height: 1024 }), width: 512, height: 1024, pack: 'legacy' },
    { label: t('imagesBatch.dimensions.hdLandscape', { width: 1024, height: 512 }), width: 1024, height: 512, pack: 'legacy' },
    // 1K / SDXL-class (default daily driver for modern models)
    { label: t('imagesBatch.dimensions.oneKSquare', { width: 1024, height: 1024 }), width: 1024, height: 1024, pack: '1k' },
    { label: t('imagesBatch.dimensions.oneKPortrait', { width: 832, height: 1216 }), width: 832, height: 1216, pack: '1k' },
    { label: t('imagesBatch.dimensions.oneKLandscape', { width: 1216, height: 832 }), width: 1216, height: 832, pack: '1k' },
    { label: t('imagesBatch.dimensions.oneKWide', { width: 1344, height: 768 }), width: 1344, height: 768, pack: '1k' },
    { label: t('imagesBatch.dimensions.oneKTall', { width: 768, height: 1344 }), width: 768, height: 1344, pack: '1k' },
    // Z-Image / Krea 2K pack (area ≤ ~2048²; long side up to 2688)
    { label: t('imagesBatch.dimensions.twoKSquare', { width: 2048, height: 2048 }), width: 2048, height: 2048, pack: '2k' },
    { label: t('imagesBatch.dimensions.twoKLandscapeWide', { width: 2688, height: 1472 }), width: 2688, height: 1472, pack: '2k' },
    { label: t('imagesBatch.dimensions.twoKUltrawide', { width: 2688, height: 1152 }), width: 2688, height: 1152, pack: '2k' },
    { label: t('imagesBatch.dimensions.twoKPortraitTall', { width: 1472, height: 2688 }), width: 1472, height: 2688, pack: '2k' },
    { label: t('imagesBatch.dimensions.twoKLandscapeClassic', { width: 2496, height: 1664 }), width: 2496, height: 1664, pack: '2k' },
    { label: t('imagesBatch.dimensions.twoKPortraitClassic', { width: 1664, height: 2496 }), width: 1664, height: 2496, pack: '2k' },
    // FLUX.1-dev max (~2.0 MP design range — NOT 2048²)
    { label: t('imagesBatch.dimensions.fluxSquare', { width: 1408, height: 1408 }), width: 1408, height: 1408, pack: 'flux2mp' },
    { label: t('imagesBatch.dimensions.fluxWide', { width: 1920, height: 1088 }), width: 1920, height: 1088, pack: 'flux2mp' },
    { label: t('imagesBatch.dimensions.fluxTall', { width: 1088, height: 1920 }), width: 1088, height: 1920, pack: 'flux2mp' },
    { label: t('imagesBatch.dimensions.fluxLandscape', { width: 1728, height: 1152 }), width: 1728, height: 1152, pack: 'flux2mp' },
    { label: t('imagesBatch.dimensions.fluxPortrait', { width: 1152, height: 1728 }), width: 1152, height: 1728, pack: 'flux2mp' },
    // Qwen-Image 2.1 2K pack: the official ComfyUI template notes native 2K
    // (2048x2048) output and sides in multiples of 32; no side above 2048.
    { label: t('imagesBatch.dimensions.qwenSquare', { width: 2048, height: 2048 }), width: 2048, height: 2048, pack: 'qwen2k' },
    { label: t('imagesBatch.dimensions.qwenWide', { width: 2048, height: 1152 }), width: 2048, height: 1152, pack: 'qwen2k' },
    { label: t('imagesBatch.dimensions.qwenTall', { width: 1152, height: 2048 }), width: 1152, height: 2048, pack: 'qwen2k' },
    { label: t('imagesBatch.dimensions.qwenLandscape', { width: 2048, height: 1376 }), width: 2048, height: 1376, pack: 'qwen2k' },
    { label: t('imagesBatch.dimensions.qwenPortrait', { width: 1376, height: 2048 }), width: 1376, height: 2048, pack: 'qwen2k' },
    // MOSS-Image 2 MP pack: the model's user guide recommends 1 to 2 MP and
    // sides in multiples of 16 (media_model_registry, moss-image family row).
    { label: t('imagesBatch.dimensions.mossSquare', { width: 1408, height: 1408 }), width: 1408, height: 1408, pack: 'moss2mp' },
    { label: t('imagesBatch.dimensions.mossWide', { width: 1920, height: 1088 }), width: 1920, height: 1088, pack: 'moss2mp' },
    { label: t('imagesBatch.dimensions.mossTall', { width: 1088, height: 1920 }), width: 1088, height: 1920, pack: 'moss2mp' },
    { label: t('imagesBatch.dimensions.mossLandscape', { width: 1728, height: 1152 }), width: 1728, height: 1152, pack: 'moss2mp' },
    { label: t('imagesBatch.dimensions.mossPortrait', { width: 1152, height: 1728 }), width: 1152, height: 1728, pack: 'moss2mp' },
  ];

  const dimensionPresetsForModel = (modelValue) => {
    const fam = modelFamily(modelValue);
    const flux = fam === 'flux';
    const qwen = fam === 'qwen-image-21';
    const moss = fam === 'moss-image';
    const modernDit = fam === 'auto' || fam === 'zimage' || fam.startsWith('krea');
    const legacySd = fam === 'sd';
    return dimensionPresetsBase.filter((p) => {
      // Draft 512/768 sizes available for Turbo/Krea as well as classic SD / auto
      if (p.pack === 'legacy') return legacySd || modernDit;
      if (p.pack === '1k') return !legacySd;
      if (p.pack === '2k') return modernDit && !flux;
      if (p.pack === 'flux2mp') return flux;
      if (p.pack === 'qwen2k') return qwen;
      if (p.pack === 'moss2mp') return moss;
      return true;
    });
  };

  const dimensionPresets = useMemo(
    () => dimensionPresetsForModel(controlsModel),
    // controlsModel only — forModel is pure over modelValue (language: the labels)
    [controlsModel, language],
  );

  // Content detection runs server-side at render time (auto_enhance /
  // content_preset are sent with the batch). The page no longer calls
  // /analyze-prompt on every keystroke: the result was never rendered.

  // NEW: Director expand (uses /batch-image/expand-concept; populates batchItems with plan shots for review/launch)
  const handleDirectorExpand = async () => {
    let idea = '';
    if (inputMode === 'single') {
      idea = (batchItems || lookAndFeel || '').trim();
    } else {
      idea = (batchItems || lookAndFeel || '').split('\n').find(l => l.trim()) || lookAndFeel;
    }
    if (!idea) {
      setError(t('imagesBatch.director.needIdea'));
      return;
    }
    setIsExpanding(true);
    setError('');
    try {
      const resp = await fetch(`${API_BASE}/batch-image/expand-concept`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          idea,
          n: Math.max(1, Math.min(quantity || 4, 12)),
          look_and_feel: lookAndFeel,
          user_treatment: '',
          director_guidance: directorGuidance || undefined,
        })
      });
      let j = null;
      try {
        j = await resp.json();
      } catch (e) {
        j = null;
      }
      if (!resp.ok) {
        throw new Error(errorMessageFrom(j, `HTTP ${resp.status}`));
      }
      const plan = j?.data?.plan || j?.plan;
      const shots = (plan && plan.shots) || [];
      if (shots.length) {
        const lines = shots.map(s => (s.prompt || '').trim()).filter(Boolean);
        setBatchItems(lines.join('\n'));
        setInputMode('bulk'); // Director produces multiple -> switch to bulk
        setSuccess(t('imagesBatch.director.expanded', { count: lines.length }));
      } else {
        setError(t('imagesBatch.director.noShots'));
      }
    } catch (e) {
      setError(t('imagesBatch.director.failed', { error: e.message || e }));
    } finally {
      setIsExpanding(false);
    }
  };

  const checkServiceStatus = useCallback(async () => {
    try {
      const response = await fetch(`${API_BASE}/batch-image/status`);

      // Check if response is ok before parsing JSON
      if (!response.ok) {
        setError(t('imagesBatch.service.statusFailedHttp', { status: response.status }));
        return;
      }

      const contentType = response.headers.get('content-type');
      if (!contentType || !contentType.includes('application/json')) {
        setError(t('imagesBatch.service.statusNotJson'));
        return;
      }

      const data = await response.json();

      if (!data.success) {
        setError(t('imagesBatch.service.unavailable'));
      }
      const device = data.data?.image_generator?.device;
      if (typeof device === 'string') setGeneratorDevice(device);
    } catch (err) {
      setError(t('imagesBatch.service.statusFailed'));
    }
  }, []);

  // Handle preset selection. Content presets shape the prompt (suffix + negatives)
  // and nothing else — picking one no longer rewrites steps/guidance/size, which the
  // model's own recipe owns. See the note on content_presets in offline_image_generator.
  const handlePresetChange = useCallback((presetName) => {
    setSelectedPreset(presetName);
  }, []);

  const loadBatchHistory = useCallback(async () => {
    try {
      const response = await fetch(`${API_BASE}/batch-image/list`);

      if (!response.ok) {
        console.error(`Failed to load batch history: HTTP ${response.status}`);
        setHistoryError(t('imagesBatch.errors.backendHttp', { status: response.status }));
        return;
      }

      const contentType = response.headers.get('content-type');
      if (!contentType || !contentType.includes('application/json')) {
        console.error('Response is not JSON:', contentType);
        setHistoryError(t('imagesBatch.errors.noBatchData'));
        return;
      }

      const data = await response.json();
      setHistoryError(null);

      if (data.success) {
        let storedCleared = [];
        try {
          storedCleared = JSON.parse(localStorage.getItem('clearedImageBatchIds') || '[]');
        } catch (e) {
          storedCleared = [];
        }
        const rawBatches = data.data.batches || [];
        // Infographic batches share the queue but are listed on their own page.
        const filtered = rawBatches.filter(
          (b) => !storedCleared.includes(b.batch_id) && (b.kind || 'image') === 'image',
        );
        setBatchHistory(filtered);
      }
    } catch (err) {
      console.error('Failed to load batch history:', err);
      setHistoryError(formatUiError(err) || t('imagesBatch.errors.requestFailed'));
    }
  }, []);

  // Follows every image batch, not only the one on screen: a batch finishing behind
  // the open one, or queued from chat, still reaches Recent Batches, and ImagesPage
  // (listening for images-updated) re-reads the library once a batch finishes.
  const galleryRefresherRef = useRef(null);
  if (!galleryRefresherRef.current) {
    galleryRefresherRef.current = createGalleryRefresher({
      reload: loadBatchHistory,
      notifyLibrary: () => window.dispatchEvent(new Event('images-updated')),
      delayMs: GALLERY_REFRESH_MS,
    });
  }
  useEffect(() => () => galleryRefresherRef.current.cancel(), []);

  // Live queue panel (mirrors Video Gen): stacked batches drain one at a time.
  // `activeBatch` is never cleared once a batch finishes, so it keeps the slow
  // poll alive (a batch queued from elsewhere still shows up) and the fast one
  // only while it runs.
  const activeBatchRunning = !!activeBatch && POLLABLE_STATUSES.has(activeBatch.status);
  const { queue, fetchQueue, clearCompleted: handleClearCompletedQueue } = useImageBatchQueue({
    onRows: (rows) => galleryRefresherRef.current.observeQueue(rows),
    onStalled: (err) => setError(t('imagesBatch.errors.queueStalled', { error: formatUiError(err) || t('imagesBatch.errors.requestFailed') })),
    keepWatching: activeBatchRunning,
    watchIdle: !!activeBatch,
  });

  const handleClearBatchList = useCallback(() => {
    const allIds = batchHistory.map((b) => b.batch_id);
    const updatedCleared = Array.from(new Set([...clearedBatchIds, ...allIds]));
    setClearedBatchIds(updatedCleared);
    try {
      localStorage.setItem('clearedImageBatchIds', JSON.stringify(updatedCleared));
    } catch (e) {
      console.error('Failed to save cleared batches to localStorage:', e);
    }
    setBatchHistory([]);
    setSuccess(t('imagesBatch.history.cleared'));
  }, [batchHistory, clearedBatchIds]);

  const hideBatch = useCallback((batchId) => {
    const updatedCleared = Array.from(new Set([...clearedBatchIds, batchId]));
    setClearedBatchIds(updatedCleared);
    try {
      localStorage.setItem('clearedImageBatchIds', JSON.stringify(updatedCleared));
    } catch (e) {
      console.error('Failed to save cleared batches to localStorage:', e);
    }
    setBatchHistory((prev) => prev.filter((b) => b.batch_id !== batchId));
  }, [clearedBatchIds]);

  // The row X: removes the batch from disk, then from the list. A batch that
  // is already gone leaves the list too.
  const deleteBatch = useCallback(async (batchId) => {
    const leave = () => {
      setBatchHistory((prev) => prev.filter((b) => b.batch_id !== batchId));
      if (activeBatch?.batch_id === batchId) {
        setActiveBatch(null);
        setGeneratedImages([]);
      }
    };
    let result;
    try {
      result = await deleteImageBatch(batchId);
    } catch (err) {
      if (err?.status !== 404) throw err;
      leave();
      toast?.showMessage(err.message, 'info');
      return;
    }
    leave();
    window.dispatchEvent(new Event('images-updated'));
    toast?.showMessage(
      t('images.batchCard.deleted', {
        name: result.display_name || batchId,
        images: t('images.shared.imageCount', { count: result.images ?? 0 }),
      }),
      'success',
    );
  }, [activeBatch, toast]);

  const formatImageDate = useCallback((dStr) => {
    if (!dStr) return '';
    try {
      const d = new Date(dStr);
      if (isNaN(d.getTime())) return dStr;
      return d.toLocaleDateString(uiLocale(), { month: 'short', day: 'numeric' }) + ' ' + d.toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit' });
    } catch (e) {
      return dStr;
    }
  }, []);

  // Load service status and history on mount (the queue hook loads itself).
  useEffect(() => {
    checkServiceStatus();
    loadBatchHistory();
  }, [loadBatchHistory]);

  const loadBatchById = useCallback(async (batchId) => {
    try {
      const response = await fetch(`${API_BASE}/batch-image/status/${batchId}?include_results=true`);

      if (!response.ok) {
        setError(t('imagesBatch.errors.loadBatchFailedHttp', { status: response.status }));
        return;
      }

      const contentType = response.headers.get('content-type');
      if (!contentType || !contentType.includes('application/json')) {
        setError(t('imagesBatch.errors.batchNotJson'));
        return;
      }

      const data = await response.json();

      if (data.success) {
        const batchStatus = data.data;
        setActiveBatch(batchStatus);
        // Replace, don't merge: a batch with no successful images must not keep
        // the previous batch's thumbnails on screen under its own header.
        setGeneratedImages(mapBatchResultsToImages(batchStatus));

        // Polling for a still-running batch is started by the activeBatch effect.
      }
    } catch (err) {
      setError(t('imagesBatch.errors.loadBatchFailed', { error: err.message }));
    }
  }, []);

  const stopPolling = useCallback(() => {
    pollingBatchIdRef.current = null;
    if (pollingRef.current) {
      clearInterval(pollingRef.current);
      pollingRef.current = null;
    }
  }, []);

  const startPolling = useCallback((batchId) => {
    stopPolling();
    pollingBatchIdRef.current = batchId;

    pollingRef.current = setInterval(async () => {
      try {
        const response = await fetch(`${API_BASE}/batch-image/status/${batchId}?include_results=true`);

        if (!response.ok) {
          console.error('Polling error: HTTP', response.status);
          if (response.status === 404) {
            stopPolling();
            setError(t('imagesBatch.errors.batchNotFound'));
          }
          return;
        }

        const data = await response.json();

        if (data.success) {
          const batchStatus = data.data;

          // Ignore stale responses after cancel/complete or batch switch
          if (pollingBatchIdRef.current !== batchId || batchStatus.batch_id !== batchId) {
            return;
          }

          setActiveBatch(batchStatus);
          setGeneratedImages(mapBatchResultsToImages(batchStatus));

          // The queue panel has its own interval (2.5s while anything runs);
          // refresh it here only on the terminal transition so the two pollers
          // don't double the request rate for the life of the batch.
          if (TERMINAL_BATCH_STATUSES.has(batchStatus.status)) {
            stopPolling();
            setSuccess(t('imagesBatch.messages.batchFinished', { status: batchStatus.status }));
            loadBatchHistory();
            fetchQueue();
          }
        }
      } catch (err) {
        console.error('Polling error:', err);
        // Don't stop polling on network errors, just log them
      }
    }, 2000);
  }, [stopPolling, fetchQueue, loadBatchHistory]);

  // Load specific batch if batch_id is in URL params (from ContentLibraryPage)
  useEffect(() => {
    const batchId = searchParams.get('batch');
    if (batchId) {
      loadBatchById(batchId);
    }
  }, [searchParams]);

  // Start/stop polling only when batch id or terminal status changes — not on every
  // progress tick (socket + poll both update activeBatch and used to restart polling,
  // clearing pollingRef and discarding in-flight status responses).
  const activeBatchId = activeBatch?.batch_id;
  const activeBatchStatus = activeBatch?.status;
  useEffect(() => {
    if (activeBatchId && POLLABLE_STATUSES.has(activeBatchStatus)) {
      startPolling(activeBatchId);
    } else {
      stopPolling();
    }

    return () => {
      stopPolling();
    };
  }, [activeBatchId, activeBatchStatus, startPolling, stopPolling]);

  // Keep generatedImages in sync with activeBatch.results (single source of truth for live batch).
  // This prevents stale/mismatched state during rapid polling updates.
  useEffect(() => {
    if (activeBatch && activeBatch.results && activeBatch.results.length > 0) {
      const synced = mapBatchResultsToImages(activeBatch);
      const syncedKey = synced.map((img) => img.id).join(',');
      const currentKey = generatedImages.map((img) => img.id).join(',');
      if (syncedKey !== currentKey) {
        setGeneratedImages(synced);
      }
    }
  }, [activeBatch]);

  // Monitor progress system for batch updates
  const completionHandledRef = useRef(null);
  useEffect(() => {
    const batchProcesses = imageProcesses.filter((process) => process.additional_data?.batch_id);

    if (batchProcesses.length > 0 && activeBatch) {
      const batchProcess = batchProcesses.find(
        p => p.additional_data.batch_id === activeBatch.batch_id
      );

      if (batchProcess) {
        // Update active batch with progress info from SocketIO
        setActiveBatch(prev => prev ? {
          ...prev,
          status: TERMINAL_BATCH_STATUSES.has(prev.status) ? prev.status : 'running',
          completed_images: batchProcess.additional_data.completed || prev.completed_images,
          progress_percentage: batchProcess.progress || prev.progress_percentage
        } : null);

        // On completion/error/cancel, do an immediate final poll to get all results
        if (['complete', 'end', 'error', 'cancelled'].includes(batchProcess.status) &&
            completionHandledRef.current !== activeBatch.batch_id) {
          completionHandledRef.current = activeBatch.batch_id;
          loadBatchById(activeBatch.batch_id);
          loadBatchHistory();
        }
      }
    }
  }, [imageProcesses, activeBatch?.batch_id, loadBatchById]);

  // Every image batch's progress events, not only the open batch's: a finish
  // refreshes Recent Batches and the library, and a batch the queue does not list
  // yet (started from chat or MCP while this page idled) gets the queue re-read.
  const finishedBatchesRef = useRef(new Set());
  const queueReadForRef = useRef(new Set());
  useEffect(() => {
    const refresher = galleryRefresherRef.current;
    const { finished, unknown } = imageProcessEvents(
      imageProcesses, finishedBatchesRef.current, refresher.knownBatchIds(),
    );
    finished.forEach((id) => finishedBatchesRef.current.add(id));
    const unread = unknown.filter((id) => !queueReadForRef.current.has(id));
    unread.forEach((id) => queueReadForRef.current.add(id));
    if (finished.length) refresher.schedule({ library: true });
    if (finished.length || unread.length) fetchQueue();
  }, [imageProcesses, fetchQueue]);

  // With no batch open, show the running one live (after a tab switch remounts the
  // page, or when one starts from elsewhere). A ?batch= link picks its own.
  const resumeRequestedRef = useRef(null);
  useEffect(() => {
    if (activeBatch || searchParams.get('batch')) return;
    const batchId = batchToResume(queue);
    if (!batchId || resumeRequestedRef.current === batchId) return;
    resumeRequestedRef.current = batchId;
    loadBatchById(batchId);
  }, [queue, activeBatch, searchParams, loadBatchById]);

  const liveBatchHistory = useMemo(() => overlayLiveCounts(batchHistory, queue), [batchHistory, queue]);
  const promptFlushRef = useRef(null);
  // Recent Batches draws a page of cards at a time; every card loads a preview.
  const [historyShown, setHistoryShown] = useState(HISTORY_PAGE);

  // The exact prompt list that Start Generation submits (single or bulk mode).
  const finalPrompts = useMemo(
    () => buildFinalPrompts({ inputMode, batchItems, lookAndFeel, quantity }),
    [inputMode, batchItems, lookAndFeel, quantity],
  );
  // Distinct prompts before the quantity multiplier — what the counters show.
  const uniquePromptCount = useMemo(
    () => buildFinalPrompts({ inputMode, batchItems, lookAndFeel: '', quantity: 1 }).length,
    [inputMode, batchItems],
  );

  // Handle quality preset changes
  const handleQualityPresetChange = (presetValue) => {
    const preset = qualityPresets.find(p => p.value === presetValue);
    if (preset) {
      setParams(prev => {
        const next = {
          ...prev,
          quality_preset: presetValue,
          steps: preset.steps,
          steps_explicit: false,
          guidance: preset.guidance,
        };
        // Z-Image High 2K = official sampling at 2K (the real quality lever for
        // Turbo). Only the EXPLICIT 'high-2k' preset touches the canvas, and
        // leaving it restores 1K — otherwise a "Fast" draft kept running at 2048²,
        // which is the 16GB OOM the preset was split out to avoid.
        const prevControls = controlsModelFor(prev.model, prev.sampling_model);
        const zimageFamily = isZimageModel(prevControls) || modelFamily(prevControls) === 'auto';
        if (zimageFamily && presetValue === 'high-2k') {
          next.width = 2048;
          next.height = 2048;
        } else if (prev.quality_preset === 'high-2k' && prev.width === 2048 && prev.height === 2048) {
          next.width = 1024;
          next.height = 1024;
        }
        return next;
      });
    }
  };

  // A LoRA's "Add to prompt": its trigger words go in front of the prompt (each
  // line in bulk mode) where missing from it and from Look & Feel. Only this
  // click changes the prompt.
  const addTriggerWords = (words) => {
    if (!triggerTarget) return;
    const current = promptFlushRef.current ? promptFlushRef.current() : batchItems;
    const next = withTriggerWords(current, words, triggerTarget, lookAndFeel);
    if (next !== current) setBatchItems(next);
  };

  // Handle model changes. Auto's controls are set for the model Auto renders
  // with here, as if that model had been picked.
  const handleModelChange = (modelValue) => {
    setParams((prev) => paramsForModel(prev, modelValue, modelValue === 'auto' ? autoModel : modelValue));
  };

  // Keep the controls set for the model that renders: on Auto, when the model
  // list names (or changes) what Auto renders with, and after saved settings or
  // a Regenerate bring values set for another model or a preset its family
  // does not offer. Typed steps and a size the family offers stay.
  useEffect(() => {
    setParams((prev) => syncSamplingControls(prev, autoModel, {
      listed: modelsChecked,
      sizeOffered: (width, height, model) => dimensionPresetsForModel(model)
        .some((p) => p.width === width && p.height === height),
    }));
  }, [params.model, params.sampling_model, params.quality_preset, autoModel, modelsChecked]);

  // A restored model the registry no longer lists goes back to Auto, with
  // Auto's size, steps and guidance.
  useEffect(() => {
    if (fetchedModelRows.length === 0 || params.model === 'auto') return;
    if (!fetchedModelRows.some((m) => m.id === params.model)) handleModelChange('auto');
  }, [fetchedModelRows, params.model]);

  // Remember the settings for the next visit.
  useEffect(() => {
    if (!modelsChecked) return;
    writeSavedSettings(SAVED_SETTINGS_PAGE, {
      lookAndFeel, negativePrompt, quantity, directorEnabled, directorGuidance, selectedPreset,
      autoEnhance, enhanceAnatomy, enhanceFaces, enhanceHands, params, selectedAdapters, selectedEncoders,
    });
  }, [modelsChecked, lookAndFeel, negativePrompt, quantity, directorEnabled, directorGuidance,
    selectedPreset, autoEnhance, enhanceAnatomy, enhanceFaces, enhanceHands, params,
    selectedAdapters, selectedEncoders]);

  // Reset settings: back to a first visit's values. The prompt, any file and
  // the cast stay.
  const resetSettings = () => {
    clearSavedSettings(SAVED_SETTINGS_PAGE);
    setLookAndFeel(SETTING_DEFAULTS.lookAndFeel);
    setNegativePrompt(SETTING_DEFAULTS.negativePrompt);
    setQuantity(SETTING_DEFAULTS.quantity);
    setDirectorEnabled(SETTING_DEFAULTS.directorEnabled);
    setDirectorGuidance(SETTING_DEFAULTS.directorGuidance);
    setSelectedPreset(SETTING_DEFAULTS.selectedPreset);
    setAutoEnhance(SETTING_DEFAULTS.autoEnhance);
    setEnhanceAnatomy(SETTING_DEFAULTS.enhanceAnatomy);
    setEnhanceFaces(SETTING_DEFAULTS.enhanceFaces);
    setEnhanceHands(SETTING_DEFAULTS.enhanceHands);
    setParams({ ...PARAM_DEFAULTS });
    setSelectedAdapters([]);
    setSelectedEncoders({});
    toast?.showMessage(t('layout.savedSettings.resetDone'), 'success');
  };

  // Browsers report CSVs as text/csv, application/vnd.ms-excel, or nothing at
  // all depending on the OS's file associations, so the extension is the
  // reliable signal (the backend re-validates by extension too).
  const isCsvFile = (file) =>
    !!file && (file.type === 'text/csv' || (file.name || '').toLowerCase().endsWith('.csv'));

  const handleFileUpload = (event) => {
    const file = event.target.files[0];
    if (isCsvFile(file)) {
      setCsvFile(file);
      setError('');
    } else {
      setError(t('imagesBatch.csv.invalidFile'));
      setCsvFile(null);
    }
  };

  const handleBlueprintFileUpload = (event) => {
    const file = event.target.files[0];
    if (isCsvFile(file)) {
      setBlueprintFile(file);
      setError('');
    } else {
      setError(t('imagesBatch.blueprint.invalidFile'));
      setBlueprintFile(null);
    }
  };

  const downloadTemplate = async () => {
    try {
      const response = await fetch(`${API_BASE}/batch-image/template`);

      if (!response.ok) {
        setError(t('imagesBatch.csv.templateFailedHttp', { status: response.status }));
        return;
      }

      const contentType = response.headers.get('content-type');
      if (contentType && !contentType.includes('text/csv') && !contentType.includes('application/octet-stream')) {
        setError(t('imagesBatch.csv.templateNotCsv'));
        return;
      }

      const blob = await response.blob();

      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'batch_generation_template.csv';
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
    } catch (err) {
      setError(t('imagesBatch.csv.templateFailed', { error: err.message }));
    }
  };

  // `schedule` ({ when, at }) saves a typed-prompt batch for the night shift
  // or a time instead of starting it; the body is the one that would be sent now.
  const startGeneration = () => submitBatch(null);
  const scheduleGeneration = (schedule) => submitBatch(schedule);

  const submitBatch = async (schedule) => {
    // The prompt box hands its text over after a pause; take what is typed now.
    const typed = promptFlushRef.current ? promptFlushRef.current() : batchItems;
    setLoading(true);
    setError('');
    if (!schedule) setGeneratedImages([]);
    setSuccess('');

    try {
      let response;

      if (schedule && (inputMode === 'blueprint' || inputMode === 'csv')) {
        setError(t('jobs.nightShift.notForFiles'));
        setLoading(false);
        return;
      }

      if (inputMode === 'blueprint') {
        if (!blueprintFile) {
          setError(t('imagesBatch.blueprint.noFile'));
          setLoading(false);
          return;
        }

        const formData = new FormData();
        formData.append('file', blueprintFile);

        response = await fetch(`${API_BASE}/batch-image/generate/blueprints`, {
          method: 'POST',
          body: formData
        });
      } else if (inputMode === 'csv' && csvFile) {
        // CSV upload
        const formData = new FormData();
        formData.append('file', csvFile);

        // Add parameters
        // sampling_model is left out: rows bring their own steps and models,
        // which intake must not read as set for Auto's model.
        Object.entries(params).forEach(([key, value]) => {
          if (value === null || value === undefined || key === 'sampling_model') return;
          formData.append(key, value.toString());
        });

        response = await fetch(`${API_BASE}/batch-image/generate/csv`, {
          method: 'POST',
          body: formData
        });
      } else if (inputMode === 'csv' && !csvFile) {
        setError(t('imagesBatch.csv.noFile'));
        setLoading(false);
        return;
      } else {
        // Single (whole text = one prompt) or bulk (one per line). The same
        // builder feeds the Preview dialog, so what is shown is what is sent.
        // No " (i+1)" numbering: the backend keys images by position
        // (prompt_id=prompt_N) and the text encoder read the counter as content.
        const promptsToGenerate = typed === batchItems
          ? finalPrompts
          : buildFinalPrompts({ inputMode, batchItems: typed, lookAndFeel, quantity });
        if (promptsToGenerate.length === 0) {
          setError(inputMode === 'single' ? t('imagesBatch.errors.noPrompt') : t('imagesBatch.errors.noPrompts'));
          setLoading(false);
          return;
        }

        debugLog('Batch image prompts prepared', { promptCount: promptsToGenerate.length, quantity });

        // User LoRAs switched on below the model select that reach this render:
        // the current model's family only, none under a cast character.
        const sentAdapterIds = castLocked
          ? []
          : selectedAdapters.filter((id) => applicableAdapters.some((a) => a.id === id));
        const uiConfig = {
          inputMode,
          batchItems: typed,
          lookAndFeel,
          negativePrompt,
          quantity,
          params,
          castSubjectIds,
          selectedPreset,
          autoEnhance,
          enhanceAnatomy,
          enhanceFaces,
          enhanceHands,
          directorEnabled,
          directorGuidance,
          seedText,
          // Every pick, kept so a reload restores picks for other families too.
          selectedAdapters,
          // The LoRAs this request sends, which a Media-page Regenerate asks for.
          adapters: sentAdapterIds,
          selectedEncoders,
          // The encoders this request sends (picks for another family are not),
          // so a Regenerate from the Media page asks for the same ones.
          textEncoders: pickedEncoderIds,
        };

        const typedSeed = parseImageSeed(seedText);
        const requestBody = {
          prompts: promptsToGenerate,
          ...params,
          ...(typedSeed != null ? { seed: typedSeed } : {}),
          // Cast characters: backend resolves these to LoRA paths + trigger.
          subject_ids: castSubjectIds,
          adapters: sentAdapterIds.map((id) => ({ id })),
          // Picked LoRAs are not swapped for a cast member the prompt happens to name.
          ...(sentAdapterIds.length ? { auto_cast: false } : {}),
          // Text encoders picked under the model select; none = shipped.
          ...(pickedEncoderIds.length ? { text_encoders: pickedEncoderIds } : {}),
          // Quality enhancement parameters
          content_preset: selectedPreset === 'auto' ? null : selectedPreset,
          auto_enhance: autoEnhance,
          negative_prompt: negativePrompt,
          enhance_anatomy: enhanceAnatomy,
          enhance_faces: enhanceFaces,
          enhance_hands: enhanceHands,
          // Director (shared intelligent pipeline with MusicVideo / chat)
          director_mode: !!directorEnabled,
          director_guidance: directorGuidance || undefined,
          ui_config: uiConfig,
        };
        if (schedule) {
          const firstLine = String(promptsToGenerate[0] || '').split('\n')[0].slice(0, 80);
          try {
            await createScheduledBatch(
              { type: 'image_batch', variant: 'prompts', name: t('imagesBatch.scheduledName', { prompt: firstLine }), request: requestBody },
              schedule,
            );
            setSuccess(
              schedule.when === WHEN.AT
                ? t('jobs.nightShift.addedAt', { time: new Date(schedule.at).toLocaleString(uiLocale()) })
                : t('jobs.nightShift.added'),
            );
          } catch (e) {
            setError(t('jobs.nightShift.addFailed', { error: e.message }));
          }
          setLoading(false);
          return;
        }
        response = await fetch(`${API_BASE}/batch-image/generate/prompts`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(requestBody),
        });
      }

      // Check if response is ok before parsing JSON
      if (!response.ok) {
        let errorMessage = t('imagesBatch.errors.startFailedHttp', { status: response.status, statusText: response.statusText });
        let ack = null;
        try {
          const payload = await response.json();
          errorMessage = errorMessageFrom(payload, errorMessage);
          ack = licenseAckFrom(payload);
        } catch (e) {
          // Non-JSON body: keep the HTTP status text.
        }
        setError(errorMessage);
        // A licence the person can confirm: the alert offers it and sends this request again.
        setLicenceAsk(ack ? { ack, forError: errorMessage, retry: () => submitBatch(schedule) } : null);
        setLoading(false);
        return;
      }

      const contentType = response.headers.get('content-type');
      if (!contentType || !contentType.includes('application/json')) {
        const text = await response.text();
        setError(t('imagesBatch.errors.startNotJson', { response: text.substring(0, 200) }));
        setLoading(false);
        return;
      }

      const data = await response.json();

      if (data.success) {
        const batchId = data.data?.batch_id;
        if (!batchId) {
          setError(t('imagesBatch.errors.noBatchId'));
          setLoading(false);
          return;
        }

        const initialStatus = data.data?.status || 'queued';
        setActiveBatch({
          batch_id: batchId,
          status: initialStatus,
          total_images: data.data?.prompt_count || data.data?.total_images || 0,
          completed_images: 0,
          failed_images: 0,
          progress_percentage: 0,
        });
        const queuedMessage = inputMode === 'blueprint'
          ? (data.data?.message || t('imagesBatch.messages.blueprintQueued'))
          : t('imagesBatch.messages.queued');
        // What intake changed or left out of this batch (a LoRA or text
        // encoder not used, a corrected value), said with the confirmation.
        const startWarnings = (data.data?.validation?.warnings || []).filter(Boolean);
        if (startWarnings.length) toast?.showMessage([queuedMessage, ...startWarnings].join(' '), 'info');
        else setSuccess(queuedMessage);
        // Free the form so the next job can be composed immediately (like Video Gen).
        if (inputMode === 'single' || inputMode === 'bulk') {
          setBatchItems('');
        }
        fetchQueue();
        loadBatchHistory();
      } else {
        setError(errorMessageFrom(data, t('imagesBatch.errors.startFailedPlain')));
      }
    } catch (err) {
      console.error('Generation error:', err);
      setError(t('imagesBatch.errors.startFailed', { error: err.message || String(err) }));
    } finally {
      setLoading(false);
    }
  };

  // POST /cancel for one batch; returns true on success and surfaces the
  // server's message otherwise. Shared by the Cancel button and the queue rows.
  const requestCancel = useCallback(async (batchId) => {
    try {
      const response = await fetch(`${API_BASE}/batch-image/cancel/${batchId}`, { method: 'POST' });
      let data = null;
      try {
        data = await response.json();
      } catch (e) {
        data = null;
      }
      if (!response.ok || !data?.success) {
        setError(errorMessageFrom(data, t('imagesBatch.errors.cancelFailedHttp', { status: response.status })));
        return false;
      }
      return true;
    } catch (err) {
      setError(t('imagesBatch.errors.cancelFailed', { error: err.message }));
      return false;
    }
  }, []);

  const cancelGeneration = async () => {
    if (!activeBatch) return;
    const ok = await requestCancel(activeBatch.batch_id);
    if (!ok) return;
    setSuccess(t('imagesBatch.messages.cancelled'));
    stopPolling();
    setActiveBatch(prev => prev ? { ...prev, status: 'cancelled' } : null);
    fetchQueue();
    restoreUnstartedJob(activeBatch.batch_id);
  };

  // Stable identity: this is handed to every batch history card, which is memoised.
  // Only state setters and module constants are referenced, so [] deps are sound.
  // With `documentId` (the Media page's Adjust & Retry on one image), the
  // batch's settings load and that image's prompt and seed replace the batch's.
  const handleAdjustRetry = useCallback(async (batchId, documentId = null) => {
    try {
      const res = await fetch(`${API_BASE}/batch-image/status/${batchId}?include_results=true`);
      if (!res.ok) { setError(t('imagesBatch.retry.loadFailedHttp', { status: res.status })); return; }
      const data = await res.json();
      const statusObj = data?.data || data;
      const rd = statusObj?.retry_data;
      const name = statusObj?.display_name || batchId.slice(0, 8);

      if (!rd) { setError(t('imagesBatch.retry.noSettings')); return; }

      const cfg = rd.params?.ui_config;
      if (cfg) {
        if (cfg.inputMode) setInputMode(cfg.inputMode);
        if (typeof cfg.batchItems === 'string') setBatchItems(cfg.batchItems);
        if (typeof cfg.lookAndFeel === 'string') setLookAndFeel(cfg.lookAndFeel);
        if (typeof cfg.negativePrompt === 'string') setNegativePrompt(cfg.negativePrompt);
        if (typeof cfg.quantity === 'number') setQuantity(cfg.quantity);
        if (cfg.params && typeof cfg.params === 'object') {
          // A batch saved before the page kept sampling_model reads as set for
          // Auto's own table, so its values re-sync to what Auto renders with now.
          setParams((prev) => ({ ...prev, sampling_model: null, ...cfg.params }));
        }
        if (Array.isArray(cfg.castSubjectIds)) setCastSubjectIds(cfg.castSubjectIds);
        if (cfg.selectedPreset) setSelectedPreset(cfg.selectedPreset);
        if (typeof cfg.autoEnhance === 'boolean') setAutoEnhance(cfg.autoEnhance);
        if (typeof cfg.enhanceAnatomy === 'boolean') setEnhanceAnatomy(cfg.enhanceAnatomy);
        if (typeof cfg.enhanceFaces === 'boolean') setEnhanceFaces(cfg.enhanceFaces);
        if (typeof cfg.enhanceHands === 'boolean') setEnhanceHands(cfg.enhanceHands);
        if (typeof cfg.directorEnabled === 'boolean') setDirectorEnabled(cfg.directorEnabled);
        if (typeof cfg.directorGuidance === 'string') setDirectorGuidance(cfg.directorGuidance);
        setSeedText(typeof cfg.seedText === 'string' ? cfg.seedText : '');
        if (Array.isArray(cfg.selectedAdapters)) setSelectedAdapters(cfg.selectedAdapters);
        setSelectedEncoders(
          cfg.selectedEncoders && typeof cfg.selectedEncoders === 'object' ? cfg.selectedEncoders : {},
        );
        setSuccess(t('imagesBatch.retry.loadedSettings', { name }));
      } else if (Array.isArray(rd.prompts)) {
        // rd.prompts is the EXPANDED list - one entry per generated image. A batch of
        // 1 prompt x quantity 7 comes back as 7 identical lines, so pasting it straight
        // back multiplied the prompt on every retry (reported 2026-08-05).
        //
        // If every unique prompt repeats the same number of times, that count IS the
        // original quantity: N copies at qty 1 generates exactly the same images as
        // 1 copy at qty N, so collapsing is lossless rather than a guess. Uneven
        // counts (A x3, B x2) can't be expressed with one quantity, so those keep the
        // literal expanded list.
        // Strip the legacy " (i+1)" counter FIRST — with it attached every copy
        // looked unique, so the collapse below never fired and the suffixed list
        // was pasted straight back in to be suffixed again.
        const rehydrated = rd.prompts.map(stripCopyCounter);
        const promptCounts = new Map();
        rehydrated.forEach((pr) => promptCounts.set(pr, (promptCounts.get(pr) || 0) + 1));
        const uniquePrompts = [...promptCounts.keys()];
        const repeats = [...promptCounts.values()];
        const evenlyRepeated = repeats.length > 0 && repeats.every((r) => r === repeats[0]);

        if (evenlyRepeated && repeats[0] > 1) {
          setBatchItems(uniquePrompts.join('\n'));
          setQuantity(repeats[0]);
        } else {
          setBatchItems(rehydrated.join('\n'));
        }
        // Single prompt belongs in the single-prompt field, not the bulk textarea.
        setInputMode(uniquePrompts.length > 1 ? 'bulk' : 'single');
        if (rd.params) {
          const p = rd.params;
          setParams((prev) => ({
            ...prev,
            model: p.model || prev.model,
            style: p.style || prev.style,
            width: p.width || prev.width,
            height: p.height || prev.height,
            steps: p.steps || prev.steps,
            steps_explicit: false,
            guidance: p.guidance !== undefined ? p.guidance : prev.guidance,
            // Batches do not record the model the page set its controls for.
            // On Auto the sync effect sets them for what Auto renders with now:
            // the old steps were sent for whatever Auto rendered with then.
            sampling_model: null,
          }));
        }
        setSuccess(
          uniquePrompts.length === rd.prompts.length
            ? t('imagesBatch.retry.loadedPrompts', { name })
            : t('imagesBatch.retry.loadedPromptsQty', { name, count: uniquePrompts.length, quantity: repeats[0] })
        );
      }
      if (documentId) {
        const docRes = await fetch(`${API_BASE}/files/document/${documentId}`);
        const docData = await docRes.json().catch(() => ({}));
        const meta = (docData?.data || docData)?.metadata || {};
        if (docRes.ok && meta.original_prompt) {
          // The filed prompt carries the batch's Look & Feel, which the form
          // keeps in its own field and appends again on Generate.
          const look = (rd.params?.ui_config?.lookAndFeel || '').trim();
          const typed = look && meta.original_prompt.endsWith(`, ${look}`)
            ? meta.original_prompt.slice(0, -(look.length + 2))
            : meta.original_prompt;
          setInputMode('single');
          setBatchItems(typed);
          setQuantity(1);
          setSeedText(meta.seed_used != null ? String(meta.seed_used) : '');
          setSuccess(t('imagesBatch.retry.loadedImage', { name }));
        }
      }
      setError('');
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } catch (e) {
      setError(t('imagesBatch.retry.loadFailed', { error: e.message }));
    }
  }, []);

  // Load the settings a picture made here carries inside it
  // (backend/utils/embedded_recipe.py), the way Adjust & Retry loads a batch's.
  // The latest lists are read through a ref so the drop handler stays stable.
  const recipeContextRef = useRef({});
  recipeContextRef.current = { rows: fetchedModelRows, adapters: userAdapters };
  const applyEmbeddedRecipe = useCallback((recipe) => {
    if (!recipe || recipe.kind !== 'image') return false;
    const ctx = recipeContextRef.current;
    const modelId = matchModelId(recipe.model, ctx.rows);
    const notes = [];
    if (recipe.model && !modelId) notes.push(t('share.recipe.modelUnknown', { model: recipe.model }));

    setInputMode('single');
    setBatchItems(recipe.prompt || '');
    setQuantity(1);
    // The prompt in the file already carries the Look & Feel it rendered with.
    setLookAndFeel('');
    setNegativePrompt(recipe.negative_prompt || '');
    setSeedText(recipe.seed != null && recipe.seed <= IMAGE_MAX_SEED ? String(recipe.seed) : '');
    setParams((prev) => {
      // Switch model first, so its own defaults are in place under the file's values.
      const base = modelId && modelId !== prev.model ? paramsForModel(prev, modelId, null) : prev;
      const steps = recipe.steps || base.steps;
      return {
        ...base,
        style: recipe.style || base.style,
        width: recipe.width || base.width,
        height: recipe.height || base.height,
        steps,
        // Steps that differ from the model's preset were this picture's own.
        steps_explicit: steps !== base.steps ? true : base.steps_explicit,
        guidance: recipe.guidance ?? base.guidance,
      };
    });
    const { found, missing } = splitLoras(recipe, ctx.adapters);
    setSelectedAdapters(found.map((l) => l.name));
    if (missing.length) notes.push(t('share.recipe.lorasMissing', { names: missing.map((l) => l.name).join(', ') }));

    // A model that is not installed shows the page's own Install notice.
    setError('');
    setSuccess([t('share.recipe.loaded'), ...notes].join(' '));
    window.scrollTo({ top: 0, behavior: 'smooth' });
    return true;
  }, [t]);

  const handleDroppedFiles = useCallback(async (files) => {
    const hit = await firstRecipeAmong(files);
    if (hit && applyEmbeddedRecipe(hit.recipe)) return;
    setError(hit ? t('share.recipe.videoOnImagePage') : t('share.recipe.noneInFile'));
  }, [applyEmbeddedRecipe, t]);

  const pageDrop = usePageFileDrop({ onFiles: handleDroppedFiles });

  // A recipe handed over from another page (the chat's "Open in Image Gen"),
  // loaded once the model list is known so its model can be matched.
  useEffect(() => {
    if (!modelsChecked) return;
    const recipe = takeStashedRecipe('image');
    if (recipe) applyEmbeddedRecipe(recipe);
  }, [modelsChecked, applyEmbeddedRecipe]);

  // Adjust & Retry from the Media page: ?retry=<batch>[&doc=<image>], loaded
  // once, then dropped from the address so a reload does not load it again.
  useEffect(() => {
    const retry = searchParams.get('retry');
    if (!retry) return;
    handleAdjustRetry(retry, searchParams.get('doc'));
    const next = new URLSearchParams(searchParams);
    next.delete('retry');
    next.delete('doc');
    setSearchParams(next, { replace: true });
  }, [searchParams, setSearchParams, handleAdjustRetry]);

  // ?models=1 (a refused Regenerate's install button) opens Manage models,
  // then is dropped from the address so a reload does not open it again.
  useEffect(() => {
    if (!searchParams.get('models')) return;
    setInstallModelId(null);
    setImageModelsModalOpen(true);
    const next = new URLSearchParams(searchParams);
    next.delete('models');
    setSearchParams(next, { replace: true });
  }, [searchParams, setSearchParams]);

  // Queuing empties the form, so a job cancelled before it made any image
  // hands its prompt and settings back the way Adjust & Retry does. A prompt
  // already typed for the next job is left alone.
  const restoreUnstartedJob = async (batchId) => {
    const typed = promptFlushRef.current ? promptFlushRef.current() : batchItems;
    if (typed.trim()) return;
    try {
      const res = await fetch(`${API_BASE}/batch-image/status/${batchId}`);
      if (!res.ok) return;
      const job = (await res.json())?.data;
      if (!job?.retry_data || job.completed_images || job.failed_images) return;
    } catch {
      return;
    }
    handleAdjustRetry(batchId);
  };

  const cancelQueuedJob = async (batchId) => {
    const ok = await requestCancel(batchId);
    if (ok) restoreUnstartedJob(batchId);
    return ok;
  };

  const downloadResults = useCallback(async (batchId) => {
    try {
      const response = await fetch(`${API_BASE}/batch-image/download/${batchId}`);

      if (!response.ok) {
        setError(t('imagesBatch.download.failedHttp', { status: response.status }));
        return;
      }

      const contentType = response.headers.get('content-type');
      if (contentType && !contentType.includes('application/zip') && !contentType.includes('application/octet-stream')) {
        setError(t('imagesBatch.download.notZip'));
        return;
      }

      const blob = await response.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `batch_${batchId}_results.zip`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
    } catch (err) {
      setError(t('imagesBatch.download.failed', { error: err.message }));
    }
  }, []);

  const buildBatchImageUrl = useCallback((image, batchId) => {
    if (!batchId || !image?.imageFilename) return '';
    return `${API_BASE}/batch-image/image/${batchId}/${encodeFilename(image.imageFilename)}`;
  }, []);

  const openLightboxAt = useCallback((images, index) => {
    const img = images[index];
    if (!img) return;
    const batchId = img.batchId || activeBatch?.batch_id;
    const url = buildBatchImageUrl(img, batchId);
    if (!url) return;
    setLightboxImage({
      url,
      name: img.prompt || img.imageFilename || '',
      rewrittenPrompt: img.rewrittenPrompt || '',
      seed: img.metadata?.seed_used ?? null,
      // Steps a floor or Auto's model changed from what was asked for.
      stepsChange: stepsChangeOf(img.metadata),
      fileIndex: index,
    });
  }, [activeBatch?.batch_id, buildBatchImageUrl]);

  const openImageViewer = useCallback((image) => {
    const idx = generatedImages.findIndex(img => img.id === image.id);
    openLightboxAt(generatedImages, idx >= 0 ? idx : 0);
  }, [generatedImages, openLightboxAt]);

  const openHistoryBatchGallery = useCallback(async (batch, startIndex = 0) => {
    if (!batch?.batch_id) return;
    try {
      const response = await fetch(`${API_BASE}/batch-image/status/${batch.batch_id}?include_results=true`);
      if (!response.ok) {
        setError(t('imagesBatch.errors.loadBatchFailedHttp', { status: response.status }));
        return;
      }
      const data = await response.json();
      if (!data.success) return;

      const batchStatus = data.data;
      const images = mapBatchResultsToImages(batchStatus);
      setActiveBatch(batchStatus);
      setGeneratedImages(images);

      const idx = Math.max(0, Math.min(startIndex, images.length - 1));
      if (images.length > 0) {
        openLightboxAt(images, idx);
      }
    } catch (err) {
      setError(t('imagesBatch.errors.loadBatchFailed', { error: err.message }));
    }
  }, [openLightboxAt]);

  const closeLightbox = useCallback(() => setLightboxImage(null), []);

  const handleLightboxPrev = useCallback(() => {
    if (!lightboxImage || lightboxImage.fileIndex <= 0) return;
    openLightboxAt(generatedImages, lightboxImage.fileIndex - 1);
  }, [lightboxImage, generatedImages, openLightboxAt]);

  const handleLightboxNext = useCallback(() => {
    if (!lightboxImage || lightboxImage.fileIndex >= generatedImages.length - 1) return;
    openLightboxAt(generatedImages, lightboxImage.fileIndex + 1);
  }, [lightboxImage, generatedImages, openLightboxAt]);

  const handleLightboxDownload = useCallback(() => {
    if (!lightboxImage) return;
    const img = generatedImages[lightboxImage.fileIndex];
    if (!img) return;
    const batchId = img.batchId || activeBatch?.batch_id;
    const link = document.createElement('a');
    link.href = buildBatchImageUrl(img, batchId);
    link.download = img.imageFilename || 'image.png';
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  }, [lightboxImage, generatedImages, activeBatch?.batch_id, buildBatchImageUrl]);

  // The cards are memoized, so they are handed functions that keep their
  // identity; each call still runs this render's version.
  const actions = useStableCallbacks({
    addTriggerWords,
    cancelGeneration,
    deleteBatch,
    downloadResults,
    downloadTemplate,
    fetchQueue,
    formatImageDate,
    handleAdjustRetry,
    handleBlueprintFileUpload,
    handleClearBatchList,
    handleClearCompletedQueue,
    handleDirectorExpand,
    handleFileUpload,
    handleModelChange,
    handlePresetChange,
    handleQualityPresetChange,
    hideBatch,
    loadBatchById,
    loadBatchHistory,
    openHistoryBatchGallery,
    openImageViewer,
    openModels,
    requestCancel: cancelQueuedJob,
    cancelQueued: async (batchId) => {
      const ok = await cancelQueuedJob(batchId);
      fetchQueue();
      if (ok && activeBatch?.batch_id === batchId) {
        setActiveBatch((prev) => (prev ? { ...prev, status: 'cancelled' } : prev));
      }
    },
    startGeneration,
    scheduleGeneration,
  });

  const activeInQueue = queue.filter((q) => POLLABLE_STATUSES.has(q.status)).length;
  // Start sits in the header; a page shown without a header keeps it in the Prompt card.
  const headerHasStart = usePageHasHeader();

  return (
    <PageLayout
      title={embedded ? undefined : t('imagesBatch.page.title')}
      variant={embedded ? "fullscreen" : "standard"}
      noPadding={embedded}
      actions={
        batchHistory.length > 0 ? (
          <Button
            size="small"
            variant="outlined"
            color="inherit"
            onClick={handleClearBatchList}
            sx={{ textTransform: 'none', borderRadius: 1 }}
          >
            {t('imagesBatch.history.clear')}
          </Button>
        ) : null
      }
    >

      <RecipeDropOverlay
        active={pageDrop.isDragActive}
        label={t('share.recipe.dropImageLabel')}
        hint={t('share.recipe.dropImageHint')}
      />

      {/* Error/Success Messages */}
      {error && (
        <Alert
          severity="error"
          sx={{ mb: 3 }}
          onClose={() => setError('')}
          action={licenceAsk && licenceAsk.forError === error ? (
            <CommercialAckAction
              ack={licenceAsk.ack}
              retry={() => { setError(''); setLicenceAsk(null); licenceAsk.retry(); }}
            />
          ) : undefined}
        >
          {error}
        </Alert>
      )}

      {/* The page is four cards on the shared board: what to make, how to make
          it, what is rendering, and what has been made. */}
      <PageStatus>
        <StatusChip label={t('layout.board.status.model')} value={modelLabel} onClick={() => openModels()} />
        <StatusChip label={t('layout.board.status.size')} value={`${params.width}×${params.height}`} />
        <StatusChip label={t('layout.board.status.steps')} value={String(params.steps)} />
        <StatusChip
          label={t('layout.board.status.queue')}
          value={activeInQueue ? t('layout.board.status.active', { count: activeInQueue }) : t('layout.board.status.idle')}
          tone={activeInQueue ? 'warn' : 'ok'}
        />
      </PageStatus>
      <ResetSettingsButton onReset={resetSettings} disabled={loading} />
      <PagePrimaryAction>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        {/* The span takes the tooltip while the button is disabled. */}
        <Tooltip arrow title={installBlocksStart ? t('imagesBatch.install.startOff', { model: installName }) : ''}>
        <span>
        <Button
          variant="contained"
          size="small"
          onClick={actions.startGeneration}
          disabled={loading || installBlocksStart}
          startIcon={<PlayArrow />}
          sx={{ textTransform: 'none', borderRadius: 1, fontWeight: 600, whiteSpace: 'nowrap' }}
        >
          {loading
            ? t('imagesBatch.actions.queuing')
            : activeInQueue
              ? t('imagesBatch.actions.addToQueue')
              : t('imagesBatch.actions.start')}
        </Button>
        </span>
        </Tooltip>
        <ScheduleButton
          onSchedule={actions.scheduleGeneration}
          disabled={loading || installBlocksStart || inputMode === 'blueprint' || inputMode === 'csv'}
          tooltip={inputMode === 'blueprint' || inputMode === 'csv' ? t('jobs.nightShift.notForFiles') : ''}
        />
        </Box>
      </PagePrimaryAction>
      <CardWorkspace
        boardKey="image-gen"
        version={IMAGE_GEN_BOARD_VERSION}
        presets={IMAGE_GEN_LAYOUTS.map((preset) => ({ ...preset, label: t(preset.labelKey) }))}
        cards={[
          {
            id: "prompt",
            title: t("layout.board.cards.prompt"),
            layout: IMAGE_GEN_LAYOUTS[0].layout.prompt,
            body: (
              <ImagePromptCard
                activeBatch={activeBatch}
                autoModelLabel={autoModelLabel}
                batchItems={batchItems}
                blockDetail={blockDetail}
                blockReason={blockReason}
                blueprintFile={blueprintFile}
                blueprintFileInputRef={blueprintFileInputRef}
                cancelGeneration={actions.cancelGeneration}
                castSubjectIds={castSubjectIds}
                csvFile={csvFile}
                directorGuidance={directorGuidance}
                downloadTemplate={actions.downloadTemplate}
                enhanceAnatomy={enhanceAnatomy}
                family={family}
                fileInputRef={fileInputRef}
                finalPrompts={finalPrompts}
                gpuBusy={gpuBusy}
                handleBlueprintFileUpload={actions.handleBlueprintFileUpload}
                handleDirectorExpand={actions.handleDirectorExpand}
                handleFileUpload={actions.handleFileUpload}
                handlePresetChange={actions.handlePresetChange}
                inputMode={inputMode}
                installBlocksStart={installBlocksStart}
                installButton={installButton}
                installName={installName}
                installNeed={installNeed}
                isExpanding={isExpanding}
                loading={loading}
                lookAndFeel={lookAndFeel}
                modelLabel={modelLabel}
                negativePrompt={negativePrompt}
                params={params}
                promptFlushRef={promptFlushRef}
                prosePrompts={prosePrompts}
                queue={queue}
                selectedPreset={selectedPreset}
                setBatchItems={setBatchItems}
                setCastSubjectIds={setCastSubjectIds}
                setEnhanceAnatomy={setEnhanceAnatomy}
                setInputMode={setInputMode}
                setLookAndFeel={setLookAndFeel}
                setNegativePrompt={setNegativePrompt}
                setShowPromptPreview={setShowPromptPreview}
                showStart={!headerHasStart}
                startGeneration={actions.startGeneration}
                uniquePromptCount={uniquePromptCount}
                unusedNegAnat={unusedNegAnat}
              />
            ),
          },
          {
            id: "settings",
            title: t("layout.board.cards.settings"),
            layout: IMAGE_GEN_LAYOUTS[0].layout.settings,
            body: (
              <ImageSettingsCard
                adaptersUnused={adaptersUnused}
                addTriggerWords={actions.addTriggerWords}
                applicableAdapters={applicableAdapters}
                notInstalledAdapterCount={notInstalledAdapterCount}
                otherModelAdapterCount={userAdapters.length - applicableAdapters.length}
                autoEnhance={autoEnhance}
                autoControlsNote={autoControlsNote}
                autoModelLabel={autoModelLabel}
                batchItems={batchItems}
                castLocked={castLocked}
                castLockedNote={castLockedNote}
                comfyStills={comfyStills}
                dimensionPresets={dimensionPresets}
                directorEnabled={directorEnabled}
                effectiveWorkers={effectiveWorkers}
                encoderSlots={encoderSlots}
                family={controlsFamily}
                handleModelChange={actions.handleModelChange}
                handleQualityPresetChange={actions.handleQualityPresetChange}
                highResOkPixels={highResOkPixels}
                inputMode={inputMode}
                installBlocksStart={installBlocksStart}
                installButton={installButton}
                installName={installName}
                installNeed={installNeed}
                installSizeGb={installSizeGb}
                isFlux={isFlux}
                isFlux3Klein={isFlux3Klein}
                isH3Still={isH3Still}
                isModernDit={isModernDit}
                isMossImage={isMossImage}
                isQwenImage21={isQwenImage21}
                isZimage={isZimage}
                lookAndFeel={lookAndFeel}
                modelLabel={modelLabel}
                modelOptions={modelOptions}
                oneAtATime={oneAtATime}
                oneAtATimeNote={oneAtATimeNote}
                openModels={actions.openModels}
                params={params}
                prosePrompts={prosePrompts}
                qualityPresets={qualityPresets}
                quantity={quantity}
                seedText={seedText}
                selectedAdapters={selectedAdapters}
                selectedEncoders={selectedEncoders}
                setAutoEnhance={setAutoEnhance}
                setDirectorEnabled={setDirectorEnabled}
                setParams={setParams}
                setQuantity={setQuantity}
                setSeedText={setSeedText}
                setSelectedAdapters={setSelectedAdapters}
                setSelectedEncoders={setSelectedEncoders}
                styleOptions={styleOptions}
                triggerTarget={triggerTarget}
                unavailableModels={unavailableModels}
                unusedNegAnat={unusedNegAnat}
              />
            ),
          },
          {
            id: "results",
            title: t("layout.board.cards.results"),
            layout: IMAGE_GEN_LAYOUTS[0].layout.results,
            body: (
              <ImageLibraryCard
                activeBatch={activeBatch}
                batchHistory={batchHistory}
                cancelQueued={actions.cancelQueued}
                deleteBatch={actions.deleteBatch}
                downloadResults={actions.downloadResults}
                formatImageDate={actions.formatImageDate}
                generatedImages={generatedImages}
                handleAdjustRetry={actions.handleAdjustRetry}
                handleClearBatchList={actions.handleClearBatchList}
                handleClearCompletedQueue={actions.handleClearCompletedQueue}
                hideBatch={actions.hideBatch}
                historyError={historyError}
                historyShown={historyShown}
                imageListCols={imageListCols}
                liveBatchHistory={liveBatchHistory}
                loadBatchById={actions.loadBatchById}
                loadBatchHistory={actions.loadBatchHistory}
                modelName={nameOfModel}
                openHistoryBatchGallery={actions.openHistoryBatchGallery}
                openImageViewer={actions.openImageViewer}
                queue={queue}
                setHistoryShown={setHistoryShown}
              />
            ),
          },
        ]}
      />

      {/* Full-screen batch image gallery (prev/next keyboard + arrows) */}
      {lightboxImage && (
        <ImageLightbox
          imageUrl={lightboxImage.url}
          imageName={lightboxImage.name}
          caption={[
            lightboxImage.stepsChange && t('imagesBatch.lightbox.stepsChanged', {
              count: lightboxImage.stepsChange.steps,
              requested: lightboxImage.stepsChange.requested,
            }),
            lightboxImage.rewrittenPrompt && t('imagesBatch.lightbox.sentToModel', { prompt: lightboxImage.rewrittenPrompt }),
          ].filter(Boolean).join(' · ')}
          seed={lightboxImage.seed}
          onUseSeed={(s) => {
            setSeedText(String(s));
            setSuccess(t('imagesBatch.lightbox.seedUsed', { seed: s }));
          }}
          onClose={closeLightbox}
          onPrev={handleLightboxPrev}
          onNext={handleLightboxNext}
          onDownload={handleLightboxDownload}
          hasPrev={lightboxImage.fileIndex > 0}
          hasNext={lightboxImage.fileIndex < generatedImages.length - 1}
        />
      )}

      {/* Prompt Preview Dialog */}
      <Dialog
        open={showPromptPreview}
        onClose={() => setShowPromptPreview(false)}
        maxWidth="md"
        fullWidth
      >
        <DialogTitle>
          {quantity > 1
            ? t('imagesBatch.preview.titleQuantity', { count: uniquePromptCount, quantity })
            : t('imagesBatch.preview.title', { count: uniquePromptCount })}
        </DialogTitle>
        <DialogContent>
          <Typography variant="body2" sx={{ color: "text.secondary", mb: 2 }}>
            {t('imagesBatch.preview.intro')}
          </Typography>
          <Box sx={{ maxHeight: 400, overflow: 'auto' }}>
            {/* Same list startGeneration submits (Look & Feel appended, quantity applied). */}
            {finalPrompts.map((prompt, index) => (
              <Paper
                key={index}
                variant="outlined"
                sx={{
                  p: 2,
                  mb: 1,
                  backgroundColor: 'background.default',
                  border: '1px solid',
                  borderColor: 'divider'
                }}
              >
                <Typography variant="body2" sx={{ fontFamily: 'monospace', whiteSpace: 'pre-wrap' }}>
                  <strong>{index + 1}.</strong> {prompt}
                </Typography>
              </Paper>
            ))}
          </Box>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setShowPromptPreview(false)}>{t('imagesBatch.preview.close')}</Button>
        </DialogActions>
      </Dialog>
      <React.Suspense fallback={null}>
        <ImageModelsModal
          open={imageModelsModalOpen}
          installModelId={installModelId}
          onClose={() => {
            setImageModelsModalOpen(false);
            setInstallModelId(null);
            loadImageModels();
          }}
          showMessage={(msg, severity) => {
            if (severity === "error") setError(msg);
            else setSuccess(msg);
          }}
        />
      </React.Suspense>
    </PageLayout>
  );
};

export default BatchImageGeneratorPage;