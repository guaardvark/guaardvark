// frontend/src/components/images/InfographicGenerator.jsx
// Infographic generator. Two modes:
//   - Structured: guided fields (Title / Scene / Footer / Hashtags / Style / Aspect)
//   - Freeform:   single textarea sent to the model as written
//
// Three cards on the shared board (components/images/infographic): Prompt,
// Settings and Results. Generate, in the page header, queues a batch
// (/api/infographic/batch) on the image batch queue and returns at once, so
// the next one can be composed while it renders. The form stays filled:
// changing one word and sending it again is the usual loop. Results (the
// queue, the open batch, the recent ones) and Adjust & Retry read the batch
// back through /api/batch-image. The page also opens pre-filled from the
// Media page:
//   ?retry=<batch id>                  the batch's form as it was sent
//   ?retry=<batch id>&doc=<document>   that one image: its spec and seed
//   ?doc=<document>                    a single infographic made before batches

import React, { useEffect, useState, useCallback, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Tooltip,
  Typography,
} from '@mui/material';
import AutoAwesomeIcon from '@mui/icons-material/AutoAwesome';
import {
  getInfographicStatus,
  previewInfographic,
  queueInfographicBatch,
} from '../../api/infographicService';
import ScheduleRequestButton from '../jobs/ScheduleRequestButton';
import { CardWorkspace } from '../board';
import PageStatus, { PagePrimaryAction, StatusChip } from '../layout/PageStatus';
import ImageLightbox from './ImageLightbox';
import InfographicPromptCard from './infographic/InfographicPromptCard';
import InfographicSettingsCard from './infographic/InfographicSettingsCard';
import InfographicResultsCard from './infographic/InfographicResultsCard';
import { blockedReason } from './infographic/infographicForm';
import InfographicModelsModal from '../modals/InfographicModelsModal';
import { useSnackbar } from '../common/SnackbarProvider';
import { useModelsChanged } from '../../stores/useModelDownloadsStore';
import useImageBatchQueue, { POLLABLE_STATUSES } from '../../hooks/useImageBatchQueue';
import { createGalleryRefresher } from '../../utils/batchImageQueueWatch';
import { clampQuantity, parseImageSeed } from '../../utils/batchImageSettings';
import { uiLocale, useUiTranslation } from '../../i18n';
import { deleteImageBatch } from '../../api/imageBatchService';
import ResetSettingsButton from '../layout/ResetSettingsButton';
import { useOpeningSettings, useSaveSettings } from '../../hooks/useSavedSettings';
import { clearSavedSettings } from '../../utils/savedSettings';

const API_BASE = import.meta.env.VITE_API_BASE_URL || '/api';
// Recent Infographics a person hid stay hidden in this browser.
const HIDDEN_KEY = 'clearedInfographicBatchIds';
const RESULTS_POLL_MS = 2500;

const ASPECT_RATIOS = { '16:9': 16 / 9, '1:1': 1, '9:16': 9 / 16, '4:5': 4 / 5, '3:2': 3 / 2 };

/** The offered aspect closest to a picture's size (for records that only kept the size). */
const aspectFromSize = (width, height) => {
  if (!width || !height) return '16:9';
  const ratio = width / height;
  return Object.entries(ASPECT_RATIOS)
    .reduce((best, [key, r]) => (Math.abs(r - ratio) < Math.abs(ASPECT_RATIOS[best] - ratio) ? key : best), '16:9');
};

const fileName = (path) => (path || '').replace(/\\/g, '/').split('/').pop();

const imageUrl = (batchId, path, thumbnail = false) =>
  `${API_BASE}/batch-image/image/${batchId}/${encodeURIComponent(fileName(path))}${thumbnail ? '?thumbnail=true' : ''}`;

const resultsOf = (batch) =>
  (batch?.results || [])
    .filter((r) => r.success && r.image_path)
    .map((r) => ({ id: r.prompt_id, path: r.image_path, seed: r.metadata?.seed_used, metadata: r.metadata || {} }));

const readHidden = () => {
  try {
    return JSON.parse(localStorage.getItem(HIDDEN_KEY) || '[]');
  } catch (e) {
    return [];
  }
};

/** Save a same-origin file without leaving the page. */
const saveFile = (url, name) => {
  const a = document.createElement('a');
  a.href = url;
  a.download = name || '';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
};

const fetchJson = async (url) => {
  const res = await fetch(url);
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data.success === false) throw new Error(data.error || data.message || `HTTP ${res.status}`);
  return data.data ?? data;
};

// The settings the tab remembers between visits (utils/savedSettings), with
// the value each has on a first visit and after Reset settings.
const SAVED_SETTINGS_PAGE = 'infographic';
const SETTING_DEFAULTS = { mode: 'structured', style: 'editorial', aspect: '16:9', model: '', quantity: 1 };

// Ready-made arrangements of the page's cards (175 columns, 100 rows; the board
// stretches the rows to the screen's height). The first is the default.
const BOARD_VERSION = 2;
const LAYOUTS = [
  {
    // Prompt over settings on the left; results take the rest.
    id: 'compose',
    labelKey: 'layout.board.layouts.compose',
    layout: {
      prompt: { x: 0, y: 0, w: 80, h: 66 },
      settings: { x: 0, y: 66, w: 80, h: 34 },
      results: { x: 80, y: 0, w: 95, h: 100 },
    },
  },
  {
    id: 'columns',
    labelKey: 'layout.board.layouts.columns',
    layout: {
      prompt: { x: 0, y: 0, w: 66, h: 100 },
      settings: { x: 66, y: 0, w: 48, h: 100 },
      results: { x: 114, y: 0, w: 61, h: 100 },
    },
  },
  {
    // The pictures across the full width, for browsing what has been made.
    id: 'library',
    labelKey: 'layout.board.layouts.library',
    layout: {
      prompt: { x: 0, y: 0, w: 100, h: 50 },
      settings: { x: 100, y: 0, w: 75, h: 50 },
      results: { x: 0, y: 50, w: 175, h: 50 },
    },
  },
];

const InfographicGenerator = () => {
  const { t } = useUiTranslation();
  const [searchParams, setSearchParams] = useSearchParams();
  const opening = useOpeningSettings(SAVED_SETTINGS_PAGE, SETTING_DEFAULTS);
  const [mode, setMode] = useState(opening.mode === 'freeform' ? 'freeform' : 'structured'); // structured | freeform

  // Structured fields
  const [title, setTitle] = useState('');
  const [scene, setScene] = useState('');
  const [footer, setFooter] = useState('');
  const [hashtags, setHashtags] = useState('');
  const [callouts, setCallouts] = useState('');
  const [style, setStyle] = useState(opening.style);
  const [aspect, setAspect] = useState(opening.aspect);
  // A restored model is kept by refreshStatus only while it is still installed.
  const [model, setModel] = useState(opening.model);

  // Freeform
  const [rawPrompt, setRawPrompt] = useState('');

  // Batch
  const [quantity, setQuantity] = useState(() => clampQuantity(opening.quantity));
  const [seedText, setSeedText] = useState('');

  // Run state
  const [queuing, setQueuing] = useState(false);
  const [error, setError] = useState('');
  // Confirmations go to the app's toast, so they do not push the cards about.
  const toast = useSnackbar();
  const setNotice = useCallback((text) => { if (text) toast?.showMessage(text, 'success'); }, [toast]);
  const [modelsOpen, setModelsOpen] = useState(false);
  // The prompt preview: null when closed, else {loading} | {error} | the preview.
  const [preview, setPreview] = useState(null);
  const [status, setStatus] = useState(null); // {ready, default_model, models:[...]}
  // Saved once the model list has had its say on a restored model.
  useSaveSettings(SAVED_SETTINGS_PAGE, { mode, style, aspect, model, quantity }, status !== null);
  // Reset settings: back to a first visit's values; the text stays.
  const resetSettings = () => {
    clearSavedSettings(SAVED_SETTINGS_PAGE);
    const installed = (status?.models || []).filter((m) => m.installed).map((m) => m.id);
    setStyle(SETTING_DEFAULTS.style);
    setAspect(SETTING_DEFAULTS.aspect);
    setQuantity(SETTING_DEFAULTS.quantity);
    setModel(installed.includes(status?.default_model) ? status.default_model : installed[0] || '');
    toast?.showMessage(t('layout.savedSettings.resetDone'), 'success');
  };
  // The batch shown under Results: the last one queued here, or one opened from Recent.
  const [currentBatchId, setCurrentBatchId] = useState(null);
  const [currentBatch, setCurrentBatch] = useState(null);
  const [history, setHistory] = useState([]);
  const [lightboxIndex, setLightboxIndex] = useState(null);
  // A model the form was loaded with, kept until the model list has arrived.
  const pendingModelRef = useRef(null);
  const installedIdsRef = useRef([]);

  const refreshStatus = useCallback(async () => {
    try {
      const next = await getInfographicStatus();
      setStatus(next);
      // Keep a choice that is still installed; otherwise follow the default.
      setModel((prev) => {
        const installed = (next.models || []).filter((m) => m.installed).map((m) => m.id);
        const wanted = pendingModelRef.current || prev;
        pendingModelRef.current = null;
        return installed.includes(wanted) ? wanted : (next.default_model || installed[0] || '');
      });
    } catch (e) {
      setStatus({ ready: false, error: e.message });
    }
  }, []);

  const installedModels = (status?.models || []).filter((m) => m.installed);
  const chosenModel = installedModels.find((m) => m.id === model);
  installedIdsRef.current = installedModels.map((m) => m.id);

  useEffect(() => { refreshStatus(); }, [refreshStatus]);
  // A model installed or removed anywhere in the app shows here at once.
  useModelsChanged('image', refreshStatus);

  const loadHistory = useCallback(async () => {
    try {
      const data = await fetchJson(`${API_BASE}/batch-image/list`);
      const hidden = readHidden();
      setHistory((data.batches || []).filter((b) => b.kind === 'infographic' && !hidden.includes(b.batch_id)));
    } catch (e) {
      // History is a convenience; the queue and results still work without it.
    }
  }, []);

  useEffect(() => { loadHistory(); }, [loadHistory]);

  // Recent infographics follow every infographic batch, not only the open one: one
  // finishing behind it, or queued from chat or a schedule, shows up without a click.
  const historyRefresherRef = useRef(null);
  if (!historyRefresherRef.current) {
    historyRefresherRef.current = createGalleryRefresher({
      reload: loadHistory,
      notifyLibrary: () => window.dispatchEvent(new Event('images-updated')),
    });
  }
  useEffect(() => () => historyRefresherRef.current.cancel(), []);

  const currentRunning = !!currentBatch && POLLABLE_STATUSES.has(currentBatch.status);
  const { queue, fetchQueue, clearCompleted } = useImageBatchQueue({
    // Image Gen batches share the queue; only infographics change this list.
    onRows: (rows) => historyRefresherRef.current.observeQueue(rows.filter((q) => q.kind === 'infographic')),
    keepWatching: currentRunning,
    // The slow poll stays on with nothing listed, so a batch queued elsewhere is seen.
    watchIdle: true,
  });

  // Opened while an infographic is already rendering or waiting (queued here
  // before a reload, by a schedule, or from chat): show that one.
  const followedRef = useRef(false);
  useEffect(() => {
    if (followedRef.current || currentBatchId) return;
    const active = queue.find((q) => q.kind === 'infographic' && POLLABLE_STATUSES.has(q.status));
    if (!active) return;
    followedRef.current = true;
    setCurrentBatchId(active.batch_id);
  }, [queue, currentBatchId]);

  // Follow the batch under Results until it finishes, so images appear as they land.
  useEffect(() => {
    if (!currentBatchId) return undefined;
    let alive = true;
    let timer = null;
    const poll = async () => {
      try {
        const batch = await fetchJson(`${API_BASE}/batch-image/status/${currentBatchId}?include_results=true`);
        if (!alive) return;
        setCurrentBatch(batch);
        if (POLLABLE_STATUSES.has(batch.status)) {
          timer = setTimeout(poll, RESULTS_POLL_MS);
        } else {
          loadHistory();
          window.dispatchEvent(new Event('images-updated'));
        }
      } catch (e) {
        if (alive) timer = setTimeout(poll, RESULTS_POLL_MS * 2);
      }
    };
    poll();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [currentBatchId, loadHistory]);

  const formConfig = () => ({
    mode, title, scene, footer, hashtags, callouts, rawPrompt, style, aspect, model, quantity, seedText,
  });

  // Only setters and refs, so these and the loaders below keep one identity.
  const applyModel = useCallback((id) => {
    if (!id) return;
    if (installedIdsRef.current.includes(id)) setModel(id);
    else pendingModelRef.current = id;
  }, []);

  /** Fill the form from a filed spec (InfographicSpec.record on the backend). */
  const applySpec = useCallback((spec = {}) => {
    if (spec.raw_prompt) {
      setMode('freeform');
      setRawPrompt(spec.raw_prompt);
    } else {
      setMode('structured');
      setTitle(spec.title || '');
      setScene(spec.scene || '');
      setFooter(spec.footer || '');
      setHashtags(Array.isArray(spec.hashtags) ? spec.hashtags.map((h) => `#${h}`).join(' ') : (spec.hashtags || ''));
      setCallouts(Array.isArray(spec.callouts) ? spec.callouts.join('\n') : (spec.callouts || ''));
    }
    if (spec.style) setStyle(spec.style);
    if (spec.aspect) setAspect(spec.aspect);
  }, []);

  // Adjust & Retry: the batch's form as it was sent, or one image of it
  // (its spec and seed, quantity 1) when `documentId` names one.
  const handleAdjustRetry = useCallback(async (batchId, documentId = null) => {
    setError('');
    try {
      const batch = await fetchJson(`${API_BASE}/batch-image/status/${batchId}`);
      const rd = batch.retry_data;
      if (!rd) {
        setError(t('images.infographic.retryNoSettings'));
        return;
      }
      const name = batch.display_name || batchId;
      if (documentId) {
        const doc = await fetchJson(`${API_BASE}/files/document/${documentId}`);
        const meta = doc.metadata || {};
        applySpec(meta.infographic || (rd.specs || [])[0]);
        applyModel(rd.params?.model);
        setQuantity(1);
        setSeedText(meta.seed_used != null ? String(meta.seed_used) : '');
        setNotice(t('images.infographic.retryLoadedImage', { name }));
      } else {
        // The filed spec first, then the form as it was typed on top of it,
        // so a snapshot missing a field still loads the spec's value.
        applySpec((rd.specs || [])[0]);
        applyModel(rd.params?.model);
        setQuantity(clampQuantity(rd.params?.quantity));
        setSeedText(rd.params?.seed != null ? String(rd.params.seed) : '');
        const cfg = rd.params?.ui_config;
        if (cfg && typeof cfg === 'object') {
          if (cfg.mode) setMode(cfg.mode === 'freeform' ? 'freeform' : 'structured');
          const fields = [
            ['title', setTitle], ['scene', setScene], ['footer', setFooter], ['hashtags', setHashtags],
            ['callouts', setCallouts], ['rawPrompt', setRawPrompt], ['seedText', setSeedText],
          ];
          fields.forEach(([key, set]) => { if (typeof cfg[key] === 'string') set(cfg[key]); });
          if (cfg.style) setStyle(cfg.style);
          if (cfg.aspect) setAspect(cfg.aspect);
          applyModel(cfg.model);
          if (cfg.quantity != null) setQuantity(clampQuantity(cfg.quantity));
        }
        setNotice(t('images.infographic.retryLoaded', { name }));
      }
    } catch (e) {
      setError(t('images.infographic.retryFailed', { error: e.message }));
    }
  }, [t, applySpec, applyModel, setNotice]);

  // A single infographic from before batches: its record has the spec (or only
  // the prompt it was sent with), the model id, the seed and the size.
  const loadFromDocument = useCallback(async (documentId) => {
    setError('');
    try {
      const doc = await fetchJson(`${API_BASE}/files/document/${documentId}`);
      const meta = doc.metadata || {};
      if (meta.infographic) {
        applySpec(meta.infographic);
      } else {
        applySpec({ raw_prompt: meta.prompt || '', aspect: aspectFromSize(meta.width, meta.height) });
      }
      applyModel(meta.model);
      setQuantity(1);
      setSeedText(meta.seed != null ? String(meta.seed) : '');
      setNotice(t('images.infographic.retryLoaded', { name: doc.filename || documentId }));
    } catch (e) {
      setError(t('images.infographic.retryFailed', { error: e.message }));
    }
  }, [t, applySpec, applyModel, setNotice]);

  // Opened from the Media page: load once, then drop the parameters so a
  // reload or a later visit does not load them again.
  useEffect(() => {
    const retry = searchParams.get('retry');
    const doc = searchParams.get('doc');
    if (!retry && !doc) return;
    if (retry) handleAdjustRetry(retry, doc);
    else loadFromDocument(doc);
    const next = new URLSearchParams(searchParams);
    next.delete('retry');
    next.delete('doc');
    setSearchParams(next, { replace: true });
  }, [searchParams, setSearchParams, handleAdjustRetry, loadFromDocument]);

  // Why Generate is off (shown on the button), or null when it can run.
  const blocked = blockedReason({ mode, scene, rawPrompt, model, hasInstalled: installedModels.length > 0 });
  const canGenerate = !queuing && !blocked;

  // The fields as every request sends them: the form's own, by mode.
  const specFields = () => (mode === 'freeform'
    ? { raw_prompt: rawPrompt, style, aspect, model }
    : { title, scene, footer, hashtags, callouts, style, aspect, model });

  // The request Generate sends now and a scheduled job sends later.
  const batchRequest = () => {
    const fields = specFields();
    const seed = parseImageSeed(seedText);
    return { ...fields, quantity, ...(seed != null ? { seed } : {}), ui_config: formConfig() };
  };

  const scheduledJob = () => ({
    type: 'infographic',
    name: t('images.infographic.scheduledName', {
      title: (mode === 'freeform' ? rawPrompt : title || scene).trim().split('\n')[0].slice(0, 80),
    }),
    request: batchRequest(),
  });

  const handleGenerate = async () => {
    if (!canGenerate) return;
    setError('');
    setQueuing(true);
    try {
      const data = await queueInfographicBatch(batchRequest());
      setNotice(t('images.infographic.queued', { count: data.total_images }));
      followedRef.current = true;
      setCurrentBatch(null);
      setCurrentBatchId(data.batch_id);
      fetchQueue();
    } catch (e) {
      setError(e.message || t('images.infographic.failed'));
    } finally {
      setQueuing(false);
    }
  };

  const handleCancel = useCallback(async (batchId) => {
    try {
      const res = await fetch(`${API_BASE}/batch-image/cancel/${batchId}`, { method: 'POST' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.success) setError(data.error || data.message || `HTTP ${res.status}`);
    } catch (e) {
      setError(e.message);
    }
    fetchQueue();
  }, [fetchQueue]);

  const openBatch = useCallback((batch) => {
    setCurrentBatch(null);
    setCurrentBatchId(batch.batch_id);
  }, []);

  const closeBatch = useCallback(() => {
    // Closing the one that is rendering should not reopen it a poll later.
    followedRef.current = true;
    setCurrentBatch(null);
    setCurrentBatchId(null);
  }, []);

  // The prompt as the model would receive it, from the backend that composes it.
  const openPreview = async () => {
    setPreview({ loading: true });
    try {
      setPreview(await previewInfographic(specFields()));
    } catch (e) {
      setPreview({ error: t('images.infographic.preview.failed', { error: e.message }) });
    }
  };

  // Structured fields give a good first draft; this hands that draft over to
  // be edited freely.
  const editPreviewAsFreeform = () => {
    setRawPrompt(preview.prompt);
    setMode('freeform');
    setPreview(null);
  };

  const hideBatch = useCallback((batchId) => {
    try {
      localStorage.setItem(HIDDEN_KEY, JSON.stringify(Array.from(new Set([...readHidden(), batchId]))));
    } catch (e) {
      // Storage refused: it still leaves this view.
    }
    setHistory((prev) => prev.filter((b) => b.batch_id !== batchId));
    setCurrentBatchId((open) => (open === batchId ? null : open));
  }, []);

  // The row X: removes the batch from disk, then from the list. A batch that
  // is already gone leaves the list too.
  const deleteBatch = useCallback(async (batchId) => {
    const leave = () => {
      setHistory((prev) => prev.filter((b) => b.batch_id !== batchId));
      setCurrentBatchId((open) => (open === batchId ? null : open));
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
  }, [toast, t]);

  const downloadBatch = useCallback((batchId) => {
    saveFile(`${API_BASE}/batch-image/download/${batchId}`, `batch_${batchId}_results.zip`);
  }, []);

  const formatDate = useCallback((value) => {
    if (!value) return '';
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return value;
    return `${d.toLocaleDateString(uiLocale(), { month: 'short', day: 'numeric' })} ${d.toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit' })}`;
  }, []);

  const results = resultsOf(currentBatch);
  const lightboxItem = lightboxIndex != null ? results[lightboxIndex] : null;
  const activeCount = queue.filter((q) => POLLABLE_STATUSES.has(q.status)).length;
  const queueBusy = activeCount > 0;
  const allModels = status?.models || [];
  // The model the open batch was sent with, for its "Rendering with" line.
  const batchModelId = currentBatch?.retry_data?.params?.model;
  const batchModelName = allModels.find((m) => m.id === batchModelId)?.name
    || batchModelId || chosenModel?.name || model;

  const generateLabel = queuing
    ? t('images.infographic.queuing')
    : queueBusy
      ? t('images.infographic.addToQueue')
      : quantity > 1 ? t('images.infographic.generateCount', { count: quantity }) : t('images.shared.generate');

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column' }}>
      <ResetSettingsButton onReset={resetSettings} disabled={queuing} />

      <PageStatus>
        <StatusChip
          label={t('layout.board.status.queue')}
          value={queueBusy ? t('layout.board.status.active', { count: activeCount }) : t('layout.board.status.idle')}
          tone={queueBusy ? 'warn' : 'ok'}
        />
      </PageStatus>
      <PagePrimaryAction>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Tooltip title={blocked ? t(blocked) : t('images.infographic.generateShortcut')}>
            <span>
              <Button
                variant="contained"
                size="small"
                startIcon={queuing ? <CircularProgress size={14} color="inherit" /> : <AutoAwesomeIcon />}
                onClick={handleGenerate}
                disabled={!canGenerate}
                sx={{ textTransform: 'none', borderRadius: 1, fontWeight: 600, whiteSpace: 'nowrap' }}
              >
                {generateLabel}
              </Button>
            </span>
          </Tooltip>
          <ScheduleRequestButton job={scheduledJob} disabled={!canGenerate} />
        </Box>
      </PagePrimaryAction>

      <CardWorkspace
        boardKey="infographic"
        version={BOARD_VERSION}
        presets={LAYOUTS.map((preset) => ({ ...preset, label: t(preset.labelKey) }))}
        cards={[
          {
            id: 'prompt',
            title: t('layout.board.cards.prompt'),
            layout: LAYOUTS[0].layout.prompt,
            body: (
              <InfographicPromptCard
                callouts={callouts}
                error={error}
                footer={footer}
                hashtags={hashtags}
                mode={mode}
                model={model}
                models={allModels}
                onGenerate={handleGenerate}
                onPreview={openPreview}
                rawPrompt={rawPrompt}
                scene={scene}
                setCallouts={setCallouts}
                setError={setError}
                setFooter={setFooter}
                setHashtags={setHashtags}
                setMode={setMode}
                setModel={setModel}
                setRawPrompt={setRawPrompt}
                setScene={setScene}
                setTitle={setTitle}
                title={title}
              />
            ),
          },
          {
            id: 'settings',
            title: t('layout.board.cards.settings'),
            layout: LAYOUTS[0].layout.settings,
            body: (
              <InfographicSettingsCard
                aspect={aspect}
                model={model}
                models={allModels}
                onManageModels={() => setModelsOpen(true)}
                quantity={quantity}
                seedText={seedText}
                setAspect={setAspect}
                setModel={setModel}
                setQuantity={setQuantity}
                setSeedText={setSeedText}
                setStyle={setStyle}
                statusLoaded={status !== null}
                style={style}
              />
            ),
          },
          {
            id: 'results',
            title: t('images.infographic.results'),
            layout: LAYOUTS[0].layout.results,
            body: (
              <InfographicResultsCard
                currentBatch={currentBatch}
                currentBatchId={currentBatchId}
                formatDate={formatDate}
                history={history}
                imageUrl={imageUrl}
                modelName={batchModelName}
                onAdjustRetry={handleAdjustRetry}
                onCancel={handleCancel}
                onClearCompleted={clearCompleted}
                onCloseBatch={closeBatch}
                onDeleteBatch={deleteBatch}
                onDownloadBatch={downloadBatch}
                onHideBatch={hideBatch}
                onOpenBatch={openBatch}
                onOpenImage={setLightboxIndex}
                queue={queue}
                results={results}
              />
            ),
          },
        ]}
      />

      {/* The prompt as the model receives it. */}
      <Dialog open={preview !== null} onClose={() => setPreview(null)} maxWidth="md" fullWidth>
        <DialogTitle>{t('images.infographic.preview.title')}</DialogTitle>
        <DialogContent>
          {preview?.loading && <CircularProgress size={20} />}
          {preview?.error && <Typography variant="body2" color="error">{preview.error}</Typography>}
          {preview?.prompt && (
            <>
              <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', mb: 1 }}>
                {preview.model_name
                  ? t('images.infographic.preview.meta', {
                    model: preview.model_name, width: preview.width, height: preview.height,
                  })
                  : t('images.infographic.noModelShort')}
              </Typography>
              <Typography
                variant="body2"
                sx={{
                  fontFamily: 'monospace', whiteSpace: 'pre-wrap', p: 1.5, border: 1, borderColor: 'divider',
                  borderRadius: 1, bgcolor: 'background.default', maxHeight: 360, overflow: 'auto',
                }}
              >
                {preview.prompt}
              </Typography>
            </>
          )}
        </DialogContent>
        <DialogActions>
          {preview?.prompt && (
            <Button onClick={editPreviewAsFreeform} sx={{ mr: 'auto' }}>
              {t('images.infographic.preview.editFreeform')}
            </Button>
          )}
          <Button onClick={() => setPreview(null)}>{t('dialogs.shared.close')}</Button>
        </DialogActions>
      </Dialog>

      {modelsOpen && (
        <InfographicModelsModal
          open
          onClose={() => { setModelsOpen(false); refreshStatus(); }}
          showMessage={(text, severity) => toast?.showMessage(text, severity)}
        />
      )}

      {lightboxItem && (
        <ImageLightbox
          imageUrl={imageUrl(currentBatchId, lightboxItem.path)}
          imageName={currentBatch?.display_name || fileName(lightboxItem.path)}
          caption={lightboxItem.metadata?.infographic?.title || ''}
          seed={lightboxItem.seed ?? null}
          onUseSeed={(seed) => { setSeedText(String(seed)); setQuantity(1); setLightboxIndex(null); }}
          onClose={() => setLightboxIndex(null)}
          onPrev={() => setLightboxIndex((i) => Math.max(0, i - 1))}
          onNext={() => setLightboxIndex((i) => Math.min(results.length - 1, i + 1))}
          onDownload={() => saveFile(imageUrl(currentBatchId, lightboxItem.path), fileName(lightboxItem.path))}
          hasPrev={lightboxIndex > 0}
          hasNext={lightboxIndex < results.length - 1}
        />
      )}
    </Box>
  );
};

export default InfographicGenerator;
