// frontend/src/pages/PluginsPage.jsx
/**
 * Plugin Management Page
 * One small card per plugin on the shared board, beside the GPU VRAM card.
 * A card is clicked like a chip to turn its plugin on or off; its gear opens
 * the details, settings and logs.
 */

import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  Box,
  Typography,
  Paper,
  Button,
  Chip,
  Switch,
  FormControlLabel,
  IconButton,
  Tooltip,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TextField,
  CircularProgress,
  Alert,
  Divider,
  Stack,
  Collapse,
  InputAdornment,
} from '@mui/material';
import { alpha, useTheme } from '@mui/material/styles';
import {
  PlayArrow as StartIcon,
  Stop as StopIcon,
  Refresh as RefreshIcon,
  Settings as SettingsIcon,
  CheckCircle as HealthyIcon,
  Error as ErrorIcon,
  HelpOutlineOutlined as UnknownIcon,
  Memory as GpuIcon,
  Extension as PluginIcon,
  Terminal as LogIcon,
  Videocam as CameraOnIcon,
  VideocamOff as CameraOffIcon,
  Visibility as VisibilityIcon,
  VisibilityOff as VisibilityOffIcon,
} from '@mui/icons-material';
import { useSnackbar } from '../components/common/SnackbarProvider';
import PageLayout from '../components/layout/PageLayout';
import { ContextualLoader } from '../components/common/LoadingStates';
import EntityContextMenu from '../components/common/EntityContextMenu';
import useContextMenu from '../hooks/useContextMenu';
import { openSocket } from "../api/sharedSocket";
import {
  listPlugins,
  pluginGateRefusal,
  startPlugin,
  stopPlugin,
  enablePlugin,
  disablePlugin,
  refreshPlugins,
  updatePluginConfig,
  getPluginLogs,
  startVisionCamera,
  stopVisionCamera,
  getVisionCameraStatus,
} from '../api/pluginsService';
import { getGpuStatus } from '../api/gpuService';
import OllamaLifecycleSection from '../components/settings/OllamaLifecycleSection';
import OllamaModelsModal from '../components/modals/OllamaModelsModal';
import ComfyUILifecycleSection from '../components/settings/ComfyUILifecycleSection';
import { ComfyUpdateSection, useComfyUpdate } from '../components/plugins/ComfyUpdate';
import { EmbeddingPathSection, PluginInstallSection } from '../components/plugins/PluginInstall';
import { CardWorkspace } from '../components/board';
import ExtensionCatalogCard from '../components/plugins/ExtensionCatalogCard';
import { getExtensionsCatalog } from '../api/extensionsService';
import { hasStudio } from '../config/profile';
import { useAppStore } from '../stores/useAppStore';
import { translate, useUiTranslation } from '../i18n';

// ── Constants ──────────────────────────────────────────────────────────
const STATUS_CONFIG = {
  running: { color: 'success', icon: HealthyIcon, label: () => translate('plugins.status.running') },
  stopped: { color: 'default', icon: StopIcon, label: () => translate('plugins.status.stopped') },
  starting: { color: 'warning', icon: CircularProgress, label: () => translate('plugins.status.starting') },
  stopping: { color: 'warning', icon: CircularProgress, label: () => translate('plugins.status.stopping') },
  error: { color: 'error', icon: ErrorIcon, label: () => translate('plugins.status.error') },
  disabled: { color: 'default', icon: UnknownIcon, label: () => translate('plugins.status.disabled') },
  unknown: { color: 'default', icon: UnknownIcon, label: () => translate('plugins.status.unknown') },
};

// The message for each plugin action the page sends.
const actionSucceeded = (action) =>
  ({
    start: translate('plugins.page.actionSucceeded.start'),
    stop: translate('plugins.page.actionSucceeded.stop'),
    enable: translate('plugins.page.actionSucceeded.enable'),
    disable: translate('plugins.page.actionSucceeded.disable'),
  })[action];

const actionFailed = (action) =>
  ({
    start: translate('plugins.page.actionFailed.start'),
    stop: translate('plugins.page.actionFailed.stop'),
    enable: translate('plugins.page.actionFailed.enable'),
    disable: translate('plugins.page.actionFailed.disable'),
  })[action];

// The board is 175 columns wide: six equal cards to a row. It is BOARD_ROWS
// tall, a row of cards more than fifteen plugins and the GPU card fill, so
// the cards stay small and there is room to move them.
const CARDS_PER_ROW = 6;
const CARD_COLS = 29;
const CARD_ROWS = 15;
const BOARD_ROWS = 60;
// A plugin card reads well down to this width; under it the cards are stacked.
const MIN_CARD_PX = 200;

const PLUGIN_COLORS = {
  ollama: '#7c4dff',
  comfyui: '#00c853',
  gpu_embedding: '#ff6d00',
};

// A plugin is "GPU-heavy", and so mutually exclusive with the other heavy
// ones, when the backend says so: `gpu_exclusive` in the listing comes from
// GPU_EXCLUSIVE_PLUGIN_IDS in backend/plugins/plugin_manager.py, the same set
// the operation gate and the route orchestrator use. A local copy drifted
// from it (a VRAM threshold flagged plugins the gate did not).
const isGpuHeavy = (plugin) => Boolean(plugin?.gpu_exclusive);

// ── VRAM Budget Bar ────────────────────────────────────────────────────
const VramBudgetBar = ({ plugins, gpuVram }) => {
  const { t } = useUiTranslation();
  // The GPU query (/api/gpu/memory/status, then gpu:status pushes) is the only
  // source for these numbers. When it has not answered, or the backend
  // reports a failed query (null numbers), the card says "unknown" for the
  // total and for free VRAM instead of assuming a card size or printing 0.
  const totalMb = Number(gpuVram?.total_mb) || 0;
  const vramKnown = totalMb > 0;
  const usedMb = gpuVram?.used_mb || 0;
  const freeMb = vramKnown ? (gpuVram?.free_mb ?? totalMb - usedMb) : null;
  const usedPct = vramKnown ? (usedMb / totalMb) * 100 : 0;

  const activePlugins = plugins.filter(
    (p) => p.status === 'running' && p.vram_estimate_mb > 0
  );

  return (
    <Box sx={{ p: 1.5, display: 'flex', flexDirection: 'column', gap: 1 }}>
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <Typography variant="body2" data-testid="vram-totals" sx={{ fontWeight: 600 }}>
          {vramKnown
            ? t('plugins.vram.totals', {
                used: (usedMb / 1024).toFixed(1),
                total: (totalMb / 1024).toFixed(1),
              })
            : t('plugins.vram.totalUnknown')}
        </Typography>
        {gpuVram?.utilization_percent != null && (
          <Chip
            size="small"
            label={t('plugins.vram.utilization', { percent: gpuVram.utilization_percent })}
            color={gpuVram.utilization_percent > 80 ? 'warning' : 'default'}
            variant="outlined"
          />
        )}
      </Box>

      {/* Live usage bar, with the running plugins' estimates marked on it */}
      {vramKnown && (
        <Box sx={{ height: 14, borderRadius: 1, bgcolor: 'action.hover', overflow: 'hidden', position: 'relative', flexShrink: 0 }}>
          <Box
            sx={{
              width: `${usedPct}%`,
              height: '100%',
              bgcolor: usedPct > 90 ? 'error.main' : usedPct > 70 ? 'warning.main' : 'primary.main',
              transition: 'width 0.5s ease',
            }}
          />
          <Box sx={{ position: 'absolute', top: 0, left: 0, height: '100%', display: 'flex', pointerEvents: 'none' }}>
            {activePlugins.map((p) => (
              <Box
                key={p.id}
                sx={{
                  width: `${(p.vram_estimate_mb / totalMb) * 100}%`,
                  height: '100%',
                  borderRight: '2px solid rgba(255,255,255,0.4)',
                }}
              />
            ))}
          </Box>
        </Box>
      )}

      <Typography variant="caption" sx={{ color: "text.secondary" }}>
        {[
          freeMb != null
            ? t('plugins.vram.free', { size: (freeMb / 1024).toFixed(1) })
            : t('plugins.vram.freeUnknown'),
          gpuVram?.gpu_name,
        ].filter(Boolean).join(' · ')}
      </Typography>
      <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
        {activePlugins.map((p) => (
          <Box key={p.id} sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
            <Box sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: PLUGIN_COLORS[p.id] || '#90a4ae' }} />
            <Typography variant="caption" sx={{ color: "text.secondary" }}>
              {t('plugins.vram.pluginEstimate', {
                name: p.name,
                size: (p.vram_estimate_mb / 1024).toFixed(1),
              })}
            </Typography>
          </Box>
        ))}
      </Stack>

      {usedPct > 90 && (
        <Typography variant="caption" sx={{ color: 'warning.main' }}>
          {t('plugins.vram.nearCapacity')}
        </Typography>
      )}
    </Box>
  );
};

// ── Log Viewer ─────────────────────────────────────────────────────────
const LogViewer = ({ pluginId, open }) => {
  const { t } = useUiTranslation();
  const [logs, setLogs] = useState('');
  const [loading, setLoading] = useState(false);
  const logRef = useRef(null);

  const fetchLogs = useCallback(async () => {
    if (!open) return;
    setLoading(true);
    try {
      const response = await getPluginLogs(pluginId, 200);
      if (response.success) {
        setLogs(response.data.logs || t('plugins.logs.none'));
      }
    } catch {
      setLogs(t('plugins.logs.fetchFailed'));
    } finally {
      setLoading(false);
    }
  }, [pluginId, open]);

  useEffect(() => {
    fetchLogs();
    if (!open) return;
    const interval = setInterval(fetchLogs, 5000);
    return () => clearInterval(interval);
  }, [fetchLogs, open]);

  useEffect(() => {
    if (logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight;
    }
  }, [logs]);

  if (!open) return null;

  return (
    <Box sx={{ mt: 1 }}>
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.5 }}>
        <Typography variant="caption" sx={{ color: "text.secondary" }}>
          {t('plugins.logs.heading')}
        </Typography>
        <IconButton size="small" onClick={fetchLogs} disabled={loading}>
          <RefreshIcon fontSize="small" />
        </IconButton>
      </Box>
      <Box
        ref={logRef}
        sx={{
          maxHeight: 240,
          overflow: 'auto',
          bgcolor: '#1e1e1e',
          color: '#d4d4d4',
          fontFamily: 'monospace',
          fontSize: '0.75rem',
          p: 1.5,
          borderRadius: 1,
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-all',
        }}
      >
        {loading && !logs ? t('plugins.logs.loading') : logs}
      </Box>
    </Box>
  );
};

// ── Plugin settings (inside the details dialog) ───────────────────────
const hasConfigFields = (plugin) =>
  plugin.id === 'discord' ||
  ['service_url', 'timeout', 'fallback_enabled'].some((key) => plugin.config?.[key] !== undefined);

const PluginConfigFields = ({ plugin, onSave }) => {
  const { t } = useUiTranslation();
  const [config, setConfig] = useState({ ...(plugin.config || {}) });
  const [saving, setSaving] = useState(false);
  const [botToken, setBotToken] = useState('');
  const [showToken, setShowToken] = useState(false);

  const handleSave = async () => {
    setSaving(true);
    try {
      const payload = { ...config };
      if (plugin.id === 'discord' && botToken.trim()) {
        payload.bot_token = botToken.trim();
      }
      await onSave(plugin.id, payload);
      setBotToken('');
    } finally {
      setSaving(false);
    }
  };

  const tokenStatus = plugin.secrets?.bot_token;
  const tokenHelper = tokenStatus?.configured
    ? t('plugins.config.tokenConfigured', { hint: tokenStatus.hint || '••••' })
    : t('plugins.config.tokenNotConfigured');

  return (
    <Stack spacing={2} data-testid={`plugin-config-${plugin.id}`}>
      {plugin.id === 'discord' && (
        <TextField
          label={t('plugins.config.botToken')}
          type={showToken ? 'text' : 'password'}
          value={botToken}
          onChange={(e) => setBotToken(e.target.value)}
          fullWidth
          size="small"
          autoComplete="off"
          placeholder={tokenStatus?.configured ? '••••••••••••••••' : ''}
          helperText={tokenHelper}
          slotProps={{
            input: {
              endAdornment: (
                <InputAdornment position="end">
                  <IconButton
                    aria-label={showToken ? t('plugins.config.hideToken') : t('plugins.config.showToken')}
                    onClick={() => setShowToken((v) => !v)}
                    edge="end"
                    size="small"
                  >
                    {showToken ? <VisibilityOffIcon /> : <VisibilityIcon />}
                  </IconButton>
                </InputAdornment>
              ),
            }
          }}
        />
      )}
      {plugin.config?.service_url !== undefined && (
        <TextField
          label={t('plugins.config.serviceUrl')}
          value={config.service_url || ''}
          onChange={(e) => setConfig({ ...config, service_url: e.target.value })}
          fullWidth
          size="small"
        />
      )}
      {plugin.config?.timeout !== undefined && (
        <TextField
          label={t('plugins.config.timeout')}
          type="number"
          value={config.timeout || 30}
          onChange={(e) => setConfig({ ...config, timeout: parseInt(e.target.value) || 30 })}
          fullWidth
          size="small"
        />
      )}
      {plugin.config?.fallback_enabled !== undefined && (
        <FormControlLabel
          control={
            <Switch
              checked={config.fallback_enabled ?? true}
              onChange={(e) => setConfig({ ...config, fallback_enabled: e.target.checked })}
            />
          }
          label={t('plugins.config.cpuFallback')}
        />
      )}
      <Box>
        <Button onClick={handleSave} variant="outlined" size="small" disabled={saving}>
          {saving ? <CircularProgress size={16} /> : t('plugins.config.save')}
        </Button>
      </Box>
    </Stack>
  );
};

// ── Plugin details dialog ──────────────────────────────────────────────
const StatusChip = ({ plugin }) => {
  const statusConfig = STATUS_CONFIG[plugin.status] || STATUS_CONFIG.unknown;
  const StatusIcon = statusConfig.icon;
  return (
    <Chip
      size="small"
      label={statusConfig.label()}
      color={statusConfig.color}
      icon={
        plugin.status === 'starting' || plugin.status === 'stopping' ? (
          <CircularProgress size={12} color="inherit" />
        ) : (
          <StatusIcon fontSize="small" />
        )
      }
    />
  );
};

const PluginDetailsDialog = ({ open, onClose, plugin, comfy, lit, toggleDisabled, onToggle, onConfigSave, showMessage }) => {
  const { t } = useUiTranslation();
  const [logsOpen, setLogsOpen] = useState(false);
  // Ollama only: Manage Chat Models.
  const [modelsOpen, setModelsOpen] = useState(false);

  // Camera state (vision_pipeline only)
  const [cameraActive, setCameraActive] = useState(false);
  const [cameraLoading, setCameraLoading] = useState(false);
  const cameraAvailable = plugin.id === 'vision_pipeline' && plugin.status === 'running';

  useEffect(() => {
    if (!open || !cameraAvailable) {
      setCameraActive(false);
      return undefined;
    }
    const fetchStatus = async () => {
      try {
        const resp = await getVisionCameraStatus();
        setCameraActive(resp?.active || false);
      } catch {
        setCameraActive(false);
      }
    };
    fetchStatus();
    const interval = setInterval(fetchStatus, 5000);
    return () => clearInterval(interval);
  }, [open, cameraAvailable]);

  const handleCameraToggle = async () => {
    setCameraLoading(true);
    try {
      if (cameraActive) {
        await stopVisionCamera();
        setCameraActive(false);
        if (showMessage) showMessage(t('plugins.card.cameraStopped'), 'info');
      } else {
        await startVisionCamera(0);
        setCameraActive(true);
        if (showMessage) showMessage(t('plugins.card.cameraStarted'), 'success');
      }
    } catch (err) {
      if (showMessage) showMessage(err.message || t('plugins.card.cameraFailed'), 'error');
    } finally {
      setCameraLoading(false);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="sm" fullWidth data-testid={`plugin-details-${plugin.id}`}>
      <DialogTitle sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <PluginIcon sx={{ color: PLUGIN_COLORS[plugin.id] || '#90a4ae' }} />
        <Box component="span" sx={{ flexGrow: 1 }}>{plugin.name}</Box>
        <StatusChip plugin={plugin} />
      </DialogTitle>
      <DialogContent dividers>
        <Typography variant="body2" sx={{ color: "text.secondary", mb: 2 }}>
          {plugin.description || t('plugins.card.noDescription')}
        </Typography>

        {/* Why the plugin is not (fully) ours to use: another install's copy
            holding the port, a tool its start script could not find. The
            backend sets it (status_message) and clears it on the next start. */}
        {plugin.status_message && (
          <Alert severity="warning" variant="outlined" sx={{ mb: 2 }} data-testid={`plugin-status-message-${plugin.id}`}>
            {plugin.status_message}
          </Alert>
        )}

        {/* A plugin whose manifest allows a long start (config.start_timeout)
            builds its environments on the first one: say so while it starts,
            so a quiet "Starting" is not mistaken for a hang. */}
        {plugin.status === 'starting' && Number(plugin.config?.start_timeout) > 0 && (
          <Alert severity="info" variant="outlined" sx={{ mb: 2 }} data-testid={`plugin-first-start-note-${plugin.id}`}>
            {t('plugins.card.firstStartNote')}
          </Alert>
        )}

        <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap", mb: 2 }}>
          <Chip size="small" label={`v${plugin.version}`} variant="outlined" />
          {comfy.installed && (
            <Chip size="small" label={`ComfyUI ${comfy.installed}`} variant="outlined" />
          )}
          <Chip size="small" label={plugin.type} variant="outlined" />
          {plugin.port && (
            <Chip size="small" label={t('plugins.card.port', { port: plugin.port })} variant="outlined" />
          )}
          {plugin.vram_estimate_mb > 0 && (
            <Chip
              size="small"
              icon={<GpuIcon />}
              label={t('plugins.card.vramEstimate', { size: (plugin.vram_estimate_mb / 1024).toFixed(1) })}
              variant="outlined"
              color={lit ? 'primary' : 'default'}
            />
          )}
        </Stack>

        <ComfyUpdateSection comfy={comfy} />
        <PluginInstallSection plugin={plugin} showMessage={showMessage} />
        <EmbeddingPathSection plugin={plugin} />

        <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: 'wrap', alignItems: 'center' }}>
          <Tooltip
            title={
              (plugin.cooldown_remaining || 0) > 0
                ? t('plugins.card.coolingDownTooltip', { seconds: Math.ceil(plugin.cooldown_remaining) })
                : t('plugins.card.savedTooltip')
            }
            arrow
          >
            <span>
              <Button
                size="small"
                variant="contained"
                color={lit ? 'inherit' : 'success'}
                startIcon={lit ? <StopIcon /> : <StartIcon />}
                onClick={onToggle}
                disabled={toggleDisabled}
              >
                {lit ? t('plugins.card.menu.turnOff') : t('plugins.card.menu.turnOn')}
              </Button>
            </span>
          </Tooltip>
          {cameraAvailable && (
            <Button
              size="small"
              variant="outlined"
              startIcon={cameraLoading ? <CircularProgress size={16} /> : cameraActive ? <CameraOnIcon /> : <CameraOffIcon />}
              onClick={handleCameraToggle}
              disabled={cameraLoading}
            >
              {cameraActive ? t('plugins.card.stopCamera') : t('plugins.card.startCamera')}
            </Button>
          )}
          {plugin.id === 'ollama' && (
            <Button size="small" variant="outlined" onClick={() => setModelsOpen(true)}>
              {t('plugins.card.manageChatModels')}
            </Button>
          )}
          <Button
            size="small"
            startIcon={<LogIcon fontSize="small" />}
            onClick={() => setLogsOpen(!logsOpen)}
          >
            {logsOpen ? t('plugins.card.menu.hideLogs') : t('plugins.card.menu.showLogs')}
          </Button>
        </Stack>

        <Collapse in={logsOpen}>
          <LogViewer pluginId={plugin.id} open={open && logsOpen} />
        </Collapse>

        {/* Ollama and ComfyUI keep their start/stop behavior in .env. */}
        {plugin.id === 'ollama' && (
          <>
            <Divider sx={{ my: 2 }} />
            <OllamaLifecycleSection title={t('plugins.card.lifecycle')} />
            <OllamaModelsModal open={modelsOpen} onClose={() => setModelsOpen(false)} showMessage={showMessage} />
          </>
        )}
        {plugin.id === 'comfyui' && (
          <>
            <Divider sx={{ my: 2 }} />
            <ComfyUILifecycleSection title={t('plugins.card.lifecycle')} onChange={comfy.refresh} />
          </>
        )}

        {hasConfigFields(plugin) && (
          <>
            <Divider sx={{ my: 2 }} />
            <Typography variant="subtitle2" sx={{ mb: 1.5 }}>{t('plugins.card.settings')}</Typography>
            <PluginConfigFields plugin={plugin} onSave={onConfigSave} />
          </>
        )}

        <Divider sx={{ my: 2 }} />
        <Typography variant="body2" sx={{ color: "text.secondary" }}>
          {t('plugins.card.category', { category: plugin.category })}
        </Typography>
        <Typography variant="body2" sx={{ color: "text.secondary" }}>
          {t('plugins.card.id', { id: plugin.id })}
        </Typography>
        {plugin.plugin_dir && (
          <Typography variant="body2" sx={{ color: "text.secondary", wordBreak: 'break-all' }}>
            {t('plugins.card.path', { path: plugin.plugin_dir })}
          </Typography>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{t('plugins.card.close')}</Button>
      </DialogActions>
    </Dialog>
  );
};

// ── Plugin Card ────────────────────────────────────────────────────────
// The body of one plugin's board card. The whole body is the switch: lit while
// the plugin runs, dim when it is stopped, darker when it is turned off.
export const PluginCard = ({ plugin, onAction, onConfigSave, showMessage }) => {
  const { t } = useUiTranslation();
  const theme = useTheme();
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [actionLoading, setActionLoading] = useState(false);
  const cardMenu = useContextMenu();
  // Inert for every plugin but ComfyUI.
  const comfy = useComfyUpdate(plugin, showMessage);

  const accentColor = PLUGIN_COLORS[plugin.id] || theme.palette.success.main;
  const lit = plugin.status === 'running';
  const changing = plugin.status === 'starting' || plugin.status === 'stopping';
  const coolingDown = (plugin.cooldown_remaining || 0) > 0;
  const toggleDisabled = actionLoading || changing || coolingDown;
  // Its Install has not run (or failed), or ComfyUI is not on this machine:
  // a click opens the details, where Install is, instead of a start that fails.
  const needsInstall =
    Boolean(plugin.install && plugin.install.state !== 'installed') || comfy.installable || Boolean(comfy.repair);
  const statusConfig = STATUS_CONFIG[plugin.status] || STATUS_CONFIG.unknown;

  const toggle = async () => {
    if (toggleDisabled) return;
    setActionLoading(true);
    try {
      // 'disable' stops the service and keeps it off across restarts; 'start'
      // turns a disabled plugin back on first.
      await onAction(plugin.id, lit ? 'disable' : 'start');
    } finally {
      setActionLoading(false);
    }
  };

  const activate = () => {
    if (needsInstall && !lit) setDetailsOpen(true);
    else toggle();
  };

  const hint = coolingDown
    ? t('plugins.card.coolingDownTooltip', { seconds: Math.ceil(plugin.cooldown_remaining) })
    : needsInstall && !lit
      ? t('plugins.card.clickToInstall')
      : lit
        ? t('plugins.card.clickToTurnOff')
        : t('plugins.card.clickToTurnOn');

  const dark = theme.palette.mode === 'dark';
  const offBackground = alpha(theme.palette.common.black, dark ? 0.35 : 0.08);

  return (
    <>
      <Tooltip title={hint} enterDelay={600} placement="top">
        <Box
          role="switch"
          aria-checked={lit}
          aria-label={plugin.name}
          aria-disabled={toggleDisabled}
          tabIndex={0}
          data-testid={`plugin-card-${plugin.id}`}
          onClick={activate}
          onKeyDown={(e) => {
            if (e.target !== e.currentTarget) return;
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              activate();
            }
          }}
          onContextMenu={(e) => cardMenu.open(e)}
          sx={{
            height: '100%',
            p: 1.25,
            display: 'flex',
            flexDirection: 'column',
            gap: 0.75,
            cursor: toggleDisabled ? 'progress' : 'pointer',
            userSelect: 'none',
            overflow: 'hidden',
            bgcolor: lit ? alpha(accentColor, dark ? 0.22 : 0.14) : plugin.enabled ? 'transparent' : offBackground,
            boxShadow: lit ? `inset 0 0 0 1px ${alpha(accentColor, 0.9)}, inset 0 0 18px ${alpha(accentColor, 0.18)}` : 'none',
            transition: 'background-color 0.2s ease, box-shadow 0.2s ease',
            '&:hover': { bgcolor: lit ? alpha(accentColor, dark ? 0.28 : 0.2) : 'action.hover' },
            '&:focus-visible': { outline: `2px solid ${theme.palette.primary.main}`, outlineOffset: -2 },
          }}
        >
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, minHeight: 28 }}>
            {changing || actionLoading ? (
              <CircularProgress size={12} />
            ) : (
              <Box
                sx={{
                  width: 10,
                  height: 10,
                  borderRadius: '50%',
                  flexShrink: 0,
                  bgcolor: lit ? accentColor : plugin.status === 'error' ? 'error.main' : 'action.disabled',
                  boxShadow: lit ? `0 0 8px ${accentColor}` : 'none',
                }}
              />
            )}
            <Typography
              variant="body2"
              data-testid={`plugin-status-${plugin.id}`}
              sx={{ fontWeight: 600, flexGrow: 1, color: lit ? 'text.primary' : plugin.status === 'error' ? 'error.main' : 'text.secondary' }}
            >
              {coolingDown
                ? t('plugins.card.cooling', { state: statusConfig.label(), seconds: Math.ceil(plugin.cooldown_remaining) })
                : statusConfig.label()}
            </Typography>
            {!changing && !actionLoading && (
              <Typography
                component="span"
                data-testid={`plugin-action-${plugin.id}`}
                sx={{
                  fontSize: '0.66rem',
                  fontWeight: 600,
                  letterSpacing: '0.04em',
                  textTransform: 'uppercase',
                  color: lit ? 'text.secondary' : 'primary.main',
                  opacity: coolingDown ? 0.5 : 1,
                }}
              >
                {needsInstall && !lit
                  ? t('plugins.card.actionInstall')
                  : lit
                    ? t('plugins.card.actionStop')
                    : t('plugins.card.actionStart')}
              </Typography>
            )}
            <Tooltip title={t('plugins.card.details')}>
              <IconButton
                size="small"
                aria-label={t('plugins.card.detailsFor', { name: plugin.name })}
                data-testid={`plugin-details-button-${plugin.id}`}
                onClick={(e) => {
                  e.stopPropagation();
                  setDetailsOpen(true);
                }}
              >
                <SettingsIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          </Box>

          <Box sx={{ flex: '1 1 0', minHeight: 0, overflow: 'hidden' }}>
            <Typography
              variant="caption"
              sx={{
                color: lit ? 'text.secondary' : 'text.disabled',
                display: '-webkit-box',
                WebkitLineClamp: 3,
                WebkitBoxOrient: 'vertical',
                overflow: 'hidden',
              }}
            >
              {plugin.description || t('plugins.card.noDescription')}
            </Typography>
          </Box>

          <Stack direction="row" spacing={0.5} useFlexGap sx={{ flexWrap: 'wrap', opacity: lit ? 1 : 0.7 }}>
            {plugin.vram_estimate_mb > 0 && (
              <Chip
                size="small"
                icon={<GpuIcon />}
                label={t('plugins.card.vramEstimate', { size: (plugin.vram_estimate_mb / 1024).toFixed(1) })}
                variant="outlined"
                color={lit ? 'primary' : 'default'}
              />
            )}
            {needsInstall && (
              <Chip size="small" color="warning" variant="outlined" label={t('plugins.card.needsInstall')} />
            )}
            {comfy.available && (
              <Chip size="small" color="info" variant="outlined" label={t('plugins.card.updateAvailable')} />
            )}
            {plugin.status_message && (
              <Chip size="small" color="warning" variant="outlined" label={t('plugins.card.seeDetails')} />
            )}
          </Stack>
        </Box>
      </Tooltip>

      {/* Outside the clickable body: React passes a click inside a dialog up
          to the element it was rendered under. */}
      <PluginDetailsDialog
        open={detailsOpen}
        onClose={() => setDetailsOpen(false)}
        plugin={plugin}
        comfy={comfy}
        lit={lit}
        toggleDisabled={toggleDisabled}
        onToggle={toggle}
        onConfigSave={onConfigSave}
        showMessage={showMessage}
      />
      <EntityContextMenu
        anchorPosition={cardMenu.anchorPosition}
        onClose={cardMenu.close}
        actions={[
          {
            label: lit ? t('plugins.card.menu.turnOff') : t('plugins.card.menu.turnOn'),
            onClick: toggle,
            disabled: toggleDisabled,
          },
          comfy.available && {
            label: t('plugins.card.menu.updateComfy', { version: comfy.check.target }),
            onClick: () => setDetailsOpen(true),
          },
          { label: t('plugins.card.menu.settings'), onClick: () => setDetailsOpen(true), dividerBefore: true },
        ]}
      />
    </>
  );
};

// ── Restart Ollama Dialog ─────────────────────────────────────────────
const RestartOllamaDialog = ({ open, onClose, onConfirm, loading }) => {
  const { t } = useUiTranslation();
  return (
    <Dialog open={open} onClose={loading ? undefined : onClose} maxWidth="xs" fullWidth>
      <DialogTitle>{t('plugins.restartOllama.title')}</DialogTitle>
      <DialogContent>
        <Typography variant="body2" sx={{ color: "text.secondary" }}>
          {t('plugins.restartOllama.body')}
        </Typography>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={loading}>{t('plugins.restartOllama.noThanks')}</Button>
        <Button
          onClick={onConfirm}
          variant="contained"
          disabled={loading}
          startIcon={loading ? <CircularProgress size={16} /> : <StartIcon />}
        >
          {loading ? t('plugins.restartOllama.starting') : t('plugins.restartOllama.start')}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

// ── Page ───────────────────────────────────────────────────────────────
const applyPluginsPayload = (payload, setPlugins, setLoading, setError) => {
  const list = payload?.plugins;
  if (!Array.isArray(list)) return;
  setPlugins(list);
  setLoading(false);
  setError(null);
};

const PluginsPage = () => {
  const { t } = useUiTranslation();
  const [plugins, setPlugins] = useState([]);
  // Catalogued extensions not loaded yet (Mr. McBeak): a card each to install it.
  const [catalog, setCatalog] = useState([]);
  const [gpuVram, setGpuVram] = useState(null);
  // Without the studio and without a card there is no graphics memory to share out.
  const studio = useAppStore((state) => hasStudio(state.profile));
  const showVram = studio || Number(gpuVram?.total_mb) > 0;
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const { showMessage } = useSnackbar();
  const socketRef = useRef(null);
  const cooldownTimerRef = useRef(null);

  // Restart Ollama dialog state (shown after stopping ComfyUI)
  const [showRestartOllama, setShowRestartOllama] = useState(false);
  const [restartOllamaLoading, setRestartOllamaLoading] = useState(false);

  const fetchPlugins = useCallback(async () => {
    try {
      setError(null);
      const response = await listPlugins();
      if (response.success) {
        const list = response.data.plugins || [];
        setPlugins(list);
        // Return the fresh list so callers awaiting a refresh can read it
        // without racing the React state update (which is async and would
        // hand them the pre-refresh array via the closure).
        return list;
      } else {
        setError(response.message || t('plugins.page.loadFailed'));
      }
    } catch (err) {
      setError(err.message || t('plugins.page.loadFailed'));
    } finally {
      setLoading(false);
    }
    return null;
  }, []);

  // One-shot HTTP load + Socket.IO pushes (no polling — keeps logs quiet).
  useEffect(() => {
    fetchPlugins();

    const loadGpuOnce = async () => {
      try {
        const data = await getGpuStatus();
        if (data?.vram) setGpuVram(data.vram);
      } catch { /* gpu card optional */ }
    };
    loadGpuOnce();

    const socket = openSocket();
    socketRef.current = socket;

    socket.on('connect', () => {
      socket.emit('subscribe_plugins');
      socket.emit('subscribe_gpu');
    });

    socket.on('plugins:status', (payload) => {
      applyPluginsPayload(payload, setPlugins, setLoading, setError);
    });

    socket.on('gpu:status', (payload) => {
      if (payload?.vram) setGpuVram(payload.vram);
    });

    return () => {
      socket.disconnect();
      socketRef.current = null;
    };
  }, [fetchPlugins]);

  // Local 1s countdown for gate cooldowns (no HTTP re-fetch).
  useEffect(() => {
    const hasCooldown = plugins.some((p) => (p.cooldown_remaining || 0) > 0);
    if (!hasCooldown) {
      if (cooldownTimerRef.current) {
        clearInterval(cooldownTimerRef.current);
        cooldownTimerRef.current = null;
      }
      return undefined;
    }
    if (cooldownTimerRef.current) return undefined;

    cooldownTimerRef.current = setInterval(() => {
      setPlugins((prev) => {
        const next = prev.map((p) => ({
          ...p,
          cooldown_remaining: Math.max(0, (p.cooldown_remaining || 0) - 1),
        }));
        if (!next.some((p) => (p.cooldown_remaining || 0) > 0) && cooldownTimerRef.current) {
          clearInterval(cooldownTimerRef.current);
          cooldownTimerRef.current = null;
        }
        return next;
      });
    }, 1000);

    return () => {
      if (cooldownTimerRef.current) {
        clearInterval(cooldownTimerRef.current);
        cooldownTimerRef.current = null;
      }
    };
  }, [plugins]);

  // Find a running GPU-heavy plugin that contends for VRAM with the one being
  // started. At most one heavy plugin runs at a time, so the first match is the
  // one to swap out.
  const findGpuConflict = useCallback((pluginId) => {
    const requested = plugins.find((p) => p.id === pluginId);
    if (!isGpuHeavy(requested)) return null;
    return plugins.find(
      (p) => p.id !== pluginId && isGpuHeavy(p) && p.status === 'running'
    );
  }, [plugins]);

  const handlePluginAction = async (pluginId, action) => {
    const settles = action === 'start' || action === 'stop';
    // The operation gate held the start or stop back: a notice with the wait,
    // not an error, and the card counts the cooldown down.
    const showGateRefusal = (gate) => {
      const notice = gate.message || t('plugins.page.coolingDown');
      showMessage(gate.cooldown ? t('plugins.page.gatedWait', { message: notice, seconds: gate.cooldown }) : notice, 'warning');
      if (gate.cooldown) {
        setPlugins((prev) => prev.map((p) => (
          p.id === pluginId ? { ...p, cooldown_remaining: gate.cooldown } : p
        )));
      }
    };
    try {
      let response;
      switch (action) {
        case 'start': {
          // GPU-heavy plugins contend for VRAM (only one really fits on a 16 GB
          // card). Rather than block with a swap modal, give the operator the
          // benefit of the doubt: start what they asked for and drop a temporary
          // heads-up naming the other GPU plugin so they can toggle it off
          // themselves if VRAM runs short.
          const conflict = findGpuConflict(pluginId);
          if (conflict) {
            const requestedName = plugins.find((p) => p.id === pluginId)?.name || pluginId;
            showMessage(
              t('plugins.page.gpuConflict', { other: conflict.name, requested: requestedName }),
              'info'
            );
          }
          // Auto-enable if disabled so start (which rejects disabled plugins)
          // doesn't 400. This is the step the old swap handler skipped.
          if (!plugins.find((p) => p.id === pluginId)?.enabled) {
            await enablePlugin(pluginId);
          }
          // The call returns only once the service answers its health check
          // (a minute for ComfyUI), so show the wait while it runs.
          setPlugins((prev) => prev.map((p) => (
            p.id === pluginId ? { ...p, status: 'starting' } : p
          )));
          response = await startPlugin(pluginId);
          break;
        }
        case 'stop':
          setPlugins((prev) => prev.map((p) => (
            p.id === pluginId ? { ...p, status: 'stopping' } : p
          )));
          response = await stopPlugin(pluginId);
          break;
        case 'enable': response = await enablePlugin(pluginId); break;
        case 'disable': response = await disablePlugin(pluginId); break;
        default: throw new Error(`Unknown action: ${action}`);
      }
      if (response.success) {
        const gate = pluginGateRefusal(response);
        if (gate) {
          showGateRefusal(gate);
          return;
        }
        showMessage(response.message || actionSucceeded(action), 'success');

        // Optimistic update: flip the enabled preference and status immediately so
        // the toggle switch in the UI reflects the change without waiting for the
        // 'plugins:status' socket round-trip. Start and stop need none: they answer
        // after the plugin has settled, and the listing fetched below is final.
        if (action === 'enable' || action === 'disable') {
          const newEnabled = action === 'enable';
          setPlugins((prev) => prev.map((p) =>
            p.id === pluginId
              ? { ...p, enabled: newEnabled, status: newEnabled ? 'stopped' : 'disabled', running: false }
              : p
          ));
        }

        // After ComfyUI goes down, offer to bring Ollama back once socket/HTTP
        // state settles: the route orchestrator stops Ollama to make room for
        // ComfyUI (plugin_bridge GPU swap), which leaves it enabled but not
        // running. The switch and the context menu send 'disable' (which stops
        // the service first); 'stop' is kept for callers that only stop.
        if ((action === 'stop' || action === 'disable') && pluginId === 'comfyui') {
          setTimeout(async () => {
            const list = (await fetchPlugins()) || plugins;
            const ollamaPlugin = list.find((p) => p.id === 'ollama');
            if (ollamaPlugin?.enabled && ollamaPlugin.status !== 'running') {
              setShowRestartOllama(true);
            }
          }, 400);
        }
      } else {
        showMessage(response.message || actionFailed(action), 'error');
      }
    } catch (err) {
      const gate = pluginGateRefusal(err);
      if (gate) {
        showGateRefusal(gate);
      } else {
        showMessage(err.message || actionFailed(action), 'error');
      }
    } finally {
      // Replace the 'starting'/'stopping' shown during the call with the
      // backend's settled status, whether the call worked, failed or was gated.
      if (settles) await fetchPlugins();
    }
  };

  // Handle Restart Ollama confirmation
  const handleRestartOllama = async () => {
    setRestartOllamaLoading(true);
    try {
      // Make sure Ollama is enabled first
      const ollamaPlugin = plugins.find((p) => p.id === 'ollama');
      if (ollamaPlugin && !ollamaPlugin.enabled) {
        await enablePlugin('ollama');
      }
      const response = await startPlugin('ollama');
      if (response.success) {
        showMessage(t('plugins.page.ollamaStarted'), 'success');
      } else {
        showMessage(response.message || t('plugins.page.ollamaStartFailed'), 'error');
      }
    } catch (err) {
      showMessage(err.message || t('plugins.page.ollamaStartFailed'), 'error');
    } finally {
      setRestartOllamaLoading(false);
      setShowRestartOllama(false);
      fetchPlugins();
    }
  };

  const handleRefresh = async () => {
    try {
      const response = await refreshPlugins();
      if (response.success) {
        showMessage(t('plugins.page.found', { count: response.data.count }), 'success');
        fetchPlugins();
      } else {
        showMessage(t('plugins.page.refreshFailed'), 'error');
      }
    } catch (err) {
      showMessage(err.message || t('plugins.page.refreshFailed'), 'error');
    }
  };

  const handleConfigSave = async (pluginId, config) => {
    try {
      const response = await updatePluginConfig(pluginId, config);
      if (response.success) {
        showMessage(response.message || t('plugins.page.configSaved'), 'success');
        fetchPlugins();
      } else {
        showMessage(t('plugins.page.configSaveFailed'), 'error');
      }
    } catch (err) {
      showMessage(err.message || t('plugins.page.configSaveFailed'), 'error');
    }
  };

  const fetchCatalog = useCallback(async () => {
    try {
      const res = await getExtensionsCatalog();
      setCatalog((res?.data?.extensions || []).filter((e) => e.state !== 'installed'));
    } catch {
      setCatalog([]); // an older backend has no catalog: no cards
    }
  }, []);
  useEffect(() => { fetchCatalog(); }, [fetchCatalog]);

  // Every card the same size, the GPU card first.
  const cardPlace = (index) => ({
    x: (index % CARDS_PER_ROW) * CARD_COLS,
    y: Math.floor(index / CARDS_PER_ROW) * CARD_ROWS,
    w: CARD_COLS,
    h: CARD_ROWS,
  });
  const firstPlugin = showVram ? 1 : 0;
  const cards = [
    ...(showVram ? [{
      id: "vram",
      title: t('plugins.vram.title'),
      layout: cardPlace(0),
      body: <VramBudgetBar plugins={plugins} gpuVram={gpuVram} />,
    }] : []),
    ...plugins.map((plugin, index) => ({
      id: `plugin-${plugin.id}`,
      title: plugin.name,
      layout: cardPlace(firstPlugin + index),
      body: (
        <PluginCard
          plugin={showVram ? plugin : { ...plugin, vram_estimate_mb: 0 }}
          onAction={handlePluginAction}
          onConfigSave={handleConfigSave}
          showMessage={showMessage}
        />
      ),
    })),
    ...catalog.map((ext, index) => ({
      id: `extension-${ext.id}`,
      title: t('plugins.extensions.title', { name: ext.name }),
      layout: cardPlace(firstPlugin + plugins.length + index),
      body: <ExtensionCatalogCard extension={ext} showMessage={showMessage} />,
    })),
  ];

  return (
    <PageLayout
      title={t('plugins.page.title')}
      variant="standard"
      actions={
        <Stack direction="row" spacing={1} sx={{ alignItems: 'center' }}>
          <Tooltip title={t('plugins.page.intro')} arrow>
            <IconButton size="small" aria-label={t('plugins.page.help')} data-testid="plugins-help">
              <UnknownIcon fontSize="small" />
            </IconButton>
          </Tooltip>
          <Button
            variant="outlined"
            startIcon={<RefreshIcon />}
            onClick={handleRefresh}
            disabled={loading}
          >
            {t('plugins.page.refresh')}
          </Button>
        </Stack>
      }
    >
      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>
      )}

      {loading && plugins.length === 0 ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 8 }}>
          <ContextualLoader loading message={t('plugins.page.loading')} showProgress={false} inline />
        </Box>
      ) : (
        <>
          {plugins.length === 0 && (
            <Paper sx={{ p: 2, mb: 2, textAlign: 'center' }}>
              <Typography variant="subtitle1" gutterBottom>{t('plugins.page.emptyTitle')}</Typography>
              <Typography variant="body2" sx={{ color: "text.secondary" }}>
                {t('plugins.page.emptyBody')}
              </Typography>
            </Paper>
          )}
          {/* The GPU card and one card per plugin, on the shared board. */}
          <CardWorkspace boardKey="plugins" version={2} cards={cards} rows={BOARD_ROWS} minCardPx={MIN_CARD_PX} />
        </>
      )}

      {/* Restart Ollama Dialog (after ComfyUI stopped) */}
      <RestartOllamaDialog
        open={showRestartOllama}
        onClose={() => setShowRestartOllama(false)}
        onConfirm={handleRestartOllama}
        loading={restartOllamaLoading}
      />
    </PageLayout>
  );
};

export default PluginsPage;
