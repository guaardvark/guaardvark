// frontend/src/components/modals/OllamaModelsModal.jsx
// Manage Chat Models: a curated list of Ollama models (tracked catalog, never
// fetched at runtime), the models already in the local Ollama, and a search
// for any other model: a name, words, or an ollama.com / huggingface.co link.
// Ollama names are looked up in Ollama's library first (OllamaLookupDialog);
// Hugging Face names are not. Installs go through the local Ollama's pull; the
// shared download store follows them, so the dialog can close mid-download and
// the bottom bar shows the progress. Check for updates and the search ask
// Ollama's library only when pressed.
import React, { useState, useEffect, useCallback, useRef } from "react";
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Button,
  List,
  ListItem,
  ListItemText,
  ListItemIcon,
  Typography,
  CircularProgress,
  Box,
  Chip,
  LinearProgress,
  TextField,
  Tooltip,
} from "@mui/material";
import ChatIcon from "@mui/icons-material/ChatBubbleOutlined";
import ImageSearchIcon from "@mui/icons-material/ImageSearch";
import CodeIcon from "@mui/icons-material/Code";
import ManageSearchIcon from "@mui/icons-material/ManageSearch";
import CloudDownloadIcon from "@mui/icons-material/CloudDownload";
import CheckCircleIcon from "@mui/icons-material/CheckCircle";
import MemoryIcon from "@mui/icons-material/Memory";
import axios from "axios";

import { ActionButton, ConfirmActionDialog } from "../settings/ui";
import { translate, useUiTranslation } from "../../i18n";
import {
  CommercialBlockChip,
  CommercialBlockNote,
  isCommercialBlocked,
  useCommercialAckRefresh,
} from "../models/CommercialBlock";
import { useDownloadStatus, useModelDownloadsStore, useModelsChanged } from "../../stores/useModelDownloadsStore";
import { offerNetworkAccess } from "../../api/networkAccess";
import OllamaLookupDialog from "./OllamaLookupDialog";

const IDLE_DOWNLOAD = {
  is_downloading: false,
  current_model: null,
  progress: 0,
  status: "idle",
  speed_mbps: 0,
  downloaded_gb: 0,
  total_gb: 0,
};

const GROUP_ORDER = ["chat", "vision", "coding", "embedding"];
const GROUP_ICONS = { chat: ChatIcon, vision: ImageSearchIcon, coding: CodeIcon, embedding: ManageSearchIcon };

// "21 GB", "10.7 GB": one decimal, none when it is whole.
const gbLabel = (gb) => `${Number((gb || 0).toFixed(1))} GB`;

// 262144 -> "256K", 1048576 -> "1M", 2048 -> "2K".
const contextLabel = (tokens) => {
  if (!tokens) return "";
  if (tokens >= 1024 * 1024) return `${Math.round(tokens / (1024 * 1024))}M`;
  if (tokens >= 1024) return `${Math.round(tokens / 1024)}K`;
  return String(tokens);
};

// A fit that runs slower than the card allows (split) or not at all (too_big)
// asks before installing.
const ASK_FIRST = new Set(["split", "too_big"]);

const errorText = (err, fallback) => {
  const reason = err?.response?.data?.error;
  return (typeof reason === "string" ? reason : reason?.message) || err?.message || fallback;
};

const OllamaModelsModal = ({ open, onClose, showMessage, onModelsChanged }) => {
  const { t } = useUiTranslation();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const downloadStatus = useDownloadStatus("ollama", IDLE_DOWNLOAD);
  const refreshDownload = useModelDownloadsStore((s) => s.refresh);
  const markStarted = useModelDownloadsStore((s) => s.markStarted);
  const [fitTarget, setFitTarget] = useState(null);
  const [removeTarget, setRemoveTarget] = useState(null);
  const [removeBusy, setRemoveBusy] = useState(false);
  // "Add your own": the text typed; a Hugging Face name it was read as (not
  // looked up, so Install is offered here); the text the lookup dialog shows.
  const [customText, setCustomText] = useState("");
  const [customName, setCustomName] = useState(null);
  const [customError, setCustomError] = useState(null);
  const [checking, setChecking] = useState(false);
  const [lookupQuery, setLookupQuery] = useState(null);
  // Check for updates: running, and the line that says how it went.
  const [updateBusy, setUpdateBusy] = useState(false);
  const [updateResult, setUpdateResult] = useState(null);

  // The parent's showMessage/onModelsChanged are fresh closures each render;
  // refs keep the fetch callbacks stable.
  const showMessageRef = useRef(showMessage);
  const onChangedRef = useRef(onModelsChanged);
  useEffect(() => {
    showMessageRef.current = showMessage;
    onChangedRef.current = onModelsChanged;
  }, [showMessage, onModelsChanged]);

  const fetchModels = useCallback(async () => {
    try {
      setLoading(true);
      const res = await axios.get("/api/ollama-models");
      if (res.data?.success) {
        setData(res.data.data);
        setError(null);
      } else {
        setError(translate("models.ollamaModels.failedToLoad"));
      }
    } catch (err) {
      setError(errorText(err, translate("models.ollamaModels.failedToLoad")));
    } finally {
      setLoading(false);
    }
  }, []);
  // A license confirmed in a row opens up every row under it.
  useCommercialAckRefresh(fetchModels);

  useEffect(() => {
    if (open) {
      fetchModels();
      refreshDownload("ollama");
    } else {
      setData(null);
      setError(null);
      setCustomText("");
      setCustomName(null);
      setCustomError(null);
      setLookupQuery(null);
      setUpdateResult(null);
    }
  }, [open, fetchModels, refreshDownload]);

  // A pull ended (the store toasts how). Reload the list here and tell the
  // page so its chat model picker shows the new model.
  useModelsChanged("ollama", () => {
    if (open) fetchModels();
    onChangedRef.current?.();
  });

  const isDownloading = downloadStatus.is_downloading;
  const currentModel = downloadStatus.current_model;
  const machine = data?.machine || {};
  const online = data?.ollama?.online !== false;
  const cardGb = machine.total_vram_mb > 0 ? Math.round(machine.total_vram_mb / 1024) : 0;

  const startPull = async (name, { update = false, sizeGb = 0, label } = {}) => {
    try {
      const res = await axios.post("/api/ollama-models/pull", { model: name, update });
      const body = res.data || {};
      if (body.success && body.data?.already_installed) {
        showMessageRef.current?.(t("models.ollamaModels.alreadyInstalled", { name: body.data.model }), "info");
        fetchModels();
      } else if (body.success) {
        const pulled = body.data?.model || name;
        showMessageRef.current?.(t("models.shared.startedDownloadingDots", { name: label || pulled }), "info");
        markStarted(
          "ollama",
          { ...IDLE_DOWNLOAD, is_downloading: true, current_model: pulled, status: "starting", total_gb: sizeGb },
          label || pulled,
        );
        return true;
      } else {
        showMessageRef.current?.(body.error?.message || t("models.shared.failedToStartDownload"), "error");
      }
    } catch (err) {
      if (offerNetworkAccess(err, () => startPull(name, { update, sizeGb, label }))) return false;
      const status = err?.response?.status;
      showMessageRef.current?.(
        errorText(err, t("models.shared.errorStartingDownload")),
        status === 409 ? "warning" : "error",
      );
    }
    return false;
  };

  // Only on this button: the registry is never asked on its own.
  const checkForUpdates = async () => {
    setUpdateBusy(true);
    setUpdateResult(null);
    try {
      const res = await axios.post("/api/ollama-models/check-updates");
      const failed = res.data?.data?.errors || [];
      // Rows of failed models are carried over from the last check; count only fresh answers.
      const failedNames = new Set(failed.map((e) => e.name));
      const checked = (res.data?.data?.models || []).filter((m) => !failedNames.has(m.name));
      const found = checked.filter((m) => m.update_available).length;
      let text;
      if (!checked.length && failed.length) {
        text = t("models.ollamaModels.checkFailed", { reason: failed[0].error });
      } else {
        text = found ? t("models.ollamaModels.updatesFound", { count: found }) : t("models.ollamaModels.upToDate");
        if (failed.length) text = `${text}. ${t("models.ollamaModels.someNotChecked", { count: failed.length })}`;
        if (res.data?.data?.installed_unreadable && !found) text = t("models.ollamaModels.installedUnreadable");
      }
      setUpdateResult({ text, error: !checked.length && failed.length > 0 });
      fetchModels();
    } catch (err) {
      if (!offerNetworkAccess(err, checkForUpdates)) {
        setUpdateResult({
          text: t("models.ollamaModels.checkFailed", { reason: errorText(err, t("models.ollamaModels.checkNoAnswer")) }),
          error: true,
        });
      }
    } finally {
      setUpdateBusy(false);
    }
  };

  const requestInstall = (row, update = false) => {
    if (row.needs_newer_ollama || isCommercialBlocked(row)) return;
    if (!update && ASK_FIRST.has(row.fit)) {
      setFitTarget(row);
    } else {
      startPull(row.name, { update, sizeGb: row.size_gb });
    }
  };

  // Words open the search at once. A name or link is read here first, with no
  // network: one that is not a name is refused, a Hugging Face name gets
  // Install beside the field, and an Ollama name opens the lookup.
  const searchCustom = async () => {
    const text = customText.trim();
    if (!text) return;
    setCustomError(null);
    setCustomName(null);
    if (/\s/.test(text) && !/^ollama\s+(run|pull)\s+\S+$/i.test(text)) {
      setLookupQuery(text);
      return;
    }
    setChecking(true);
    try {
      const res = await axios.post("/api/ollama-models/normalize", { model: text });
      const name = res.data?.data?.model || null;
      if (name && name.startsWith("hf.co/")) setCustomName(name);
      else if (name) setLookupQuery(text);
    } catch (err) {
      setCustomError(errorText(err, t("models.ollamaModels.custom.invalid")));
    } finally {
      setChecking(false);
    }
  };

  // Install from the lookup: the found tag, with the same fit question as a
  // pick. The field is cleared only once the download starts, so a cancelled
  // question keeps the text.
  const installFound = async (tag) => {
    const row = { name: tag.name, fit: tag.fit, need_gb: tag.need_gb, size_gb: tag.size_gb, fromLookup: true };
    if (ASK_FIRST.has(row.fit)) {
      setFitTarget(row);
      return;
    }
    if (await startPull(row.name, { sizeGb: row.size_gb })) setCustomText("");
  };

  const installCustom = async () => {
    if (!customName) return;
    const started = await startPull(customName);
    if (started) {
      setCustomText("");
      setCustomName(null);
    }
  };

  const handleRemove = async () => {
    if (!removeTarget) return;
    setRemoveBusy(true);
    try {
      const res = await axios.post("/api/ollama-models/delete", { model: removeTarget.installed_name || removeTarget.name });
      if (res.data?.success) {
        showMessageRef.current?.(t("models.ollamaModels.deleted", { name: res.data.data.model }), "success");
        setRemoveTarget(null);
        fetchModels();
        onChangedRef.current?.();
      } else {
        showMessageRef.current?.(res.data?.error?.message || t("models.shared.couldNotRemove"), "error");
      }
    } catch (err) {
      showMessageRef.current?.(errorText(err, t("models.shared.couldNotRemove")), "error");
    } finally {
      setRemoveBusy(false);
    }
  };

  // After the last byte Ollama checks the files and writes the model; no speed applies then.
  const progressLabel = () => {
    const phase = downloadStatus.status;
    if (phase === "starting") return t("models.shared.startingDots");
    if (phase === "verifying") return t("models.ollamaModels.phase.verifying");
    if (phase === "installing") return t("models.ollamaModels.phase.installing");
    return t("models.shared.progressSpeed", { progress: downloadStatus.progress, speed: downloadStatus.speed_mbps });
  };

  const fitChip = (row) => {
    if (!row.need_gb) return null;
    let color = "default";
    let title = t("models.ollamaModels.fit.gpu", { card: cardGb });
    if (row.fit === "split") {
      color = "warning";
      title = t("models.ollamaModels.fit.split", { card: cardGb });
    } else if (row.fit === "too_big") {
      color = "warning";
      title = t("models.ollamaModels.fit.tooBig", { ram: gbLabel(machine.total_ram_gb) });
    } else if (row.fit === "cpu") {
      title = t("models.ollamaModels.fit.cpu", { ram: gbLabel(machine.total_ram_gb) });
    }
    return (
      <Chip
        icon={<MemoryIcon />}
        label={t("models.ollamaModels.needs", { size: gbLabel(row.need_gb) })}
        title={title}
        size="small"
        variant="outlined"
        color={color}
      />
    );
  };

  const deleteButton = (row) => {
    const tooltip = row.in_use
      ? t(row.in_use === "embedding" ? "models.ollamaModels.inUseEmbedding" : "models.ollamaModels.inUseChat")
      : online ? "" : t("models.ollamaModels.offlineShort");
    return (
      <ActionButton
        kind="destructive"
        onClick={() => setRemoveTarget(row)}
        disabled={Boolean(row.in_use) || !online || (isDownloading && currentModel === row.installed_name)}
        tooltip={tooltip}
      >
        {t("models.ollamaModels.delete")}
      </ActionButton>
    );
  };

  const renderRow = (row) => {
    const isThis = isDownloading && currentModel && (currentModel === row.name || currentModel === row.installed_name);
    const Icon = GROUP_ICONS[row.group] || ChatIcon;
    const ctx = contextLabel(row.context_length);
    // This Ollama cannot run the listed build, so Install and Update stay off:
    // the pull would fail or download a model that will not load.
    const newerOllamaText = row.needs_newer_ollama
      ? t("models.ollamaModels.needsNewerOllama", { need: row.requires_ollama, have: data?.ollama?.version || "?" })
      : "";
    return (
      <ListItem key={row.name} divider sx={{ py: 1.25, alignItems: "flex-start" }}>
        <ListItemIcon sx={{ mt: 0.5 }}>
          <Icon color={row.installed ? "primary" : "action"} />
        </ListItemIcon>
        <ListItemText
          primary={
            <Box sx={{ display: "flex", alignItems: "center", gap: 0.75, flexWrap: "wrap" }}>
              <Typography variant="body1" sx={{ fontWeight: 500, fontFamily: "monospace", fontSize: "0.9rem" }}>
                {row.name}
              </Typography>
              {row.size_gb > 0 && <Chip label={gbLabel(row.size_gb)} size="small" variant="outlined" />}
              {fitChip(row)}
              {row.parameter_size && (
                <Chip
                  label={[row.parameter_size, row.quantization].filter(Boolean).join(" · ")}
                  size="small"
                  variant="outlined"
                  sx={{ height: 20, fontSize: "0.65rem" }}
                />
              )}
              {ctx && (
                <Chip
                  label={t("models.ollamaModels.context", { size: ctx })}
                  size="small"
                  variant="outlined"
                  sx={{ height: 20, fontSize: "0.65rem" }}
                />
              )}
              {row.license && (
                <Chip label={row.license} size="small" variant="outlined" sx={{ height: 20, fontSize: "0.65rem" }} />
              )}
              {row.in_use && (
                <Chip
                  label={t(row.in_use === "embedding" ? "models.ollamaModels.inUseEmbeddingChip" : "models.ollamaModels.inUseChatChip")}
                  size="small"
                  color="primary"
                  sx={{ height: 20, fontSize: "0.65rem" }}
                />
              )}
            </Box>
          }
          secondary={
            <>
              {row.good_at}
              {row.needs_newer_ollama && (
                <Typography component="span" variant="caption" sx={{ display: "block", color: "warning.main" }}>
                  {newerOllamaText}
                </Typography>
              )}
              <CommercialBlockNote row={row} sx={{ mt: 0 }} />
            </>
          }
        />
        <Box sx={{ ml: 2, minWidth: 120, textAlign: "right", display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 0.5 }}>
          {isThis ? (
            <Box sx={{ width: 130 }}>
              <Typography variant="caption" noWrap>
                {progressLabel()}
              </Typography>
              <LinearProgress
                variant={downloadStatus.progress > 0 ? "determinate" : "indeterminate"}
                value={downloadStatus.progress}
                sx={{ mt: 0.5 }}
              />
              {downloadStatus.total_gb > 0 && (
                <Typography variant="caption" sx={{ color: "text.secondary" }}>
                  {Number(downloadStatus.downloaded_gb || 0).toFixed(1)} / {Number(downloadStatus.total_gb).toFixed(1)} GB
                </Typography>
              )}
            </Box>
          ) : row.installed ? (
            <>
              <Chip icon={<CheckCircleIcon />} label={t("models.shared.installed")} color="success" size="small" variant="outlined" />
              <CommercialBlockChip row={row} />
              {row.update_available && !isCommercialBlocked(row) && (
                <ActionButton
                  onClick={() => requestInstall(row, true)}
                  disabled={isDownloading || !online || row.needs_newer_ollama}
                  tooltip={newerOllamaText || t("models.ollamaModels.updateTooltip")}
                >
                  {t("models.ollamaModels.update")}
                </ActionButton>
              )}
              {deleteButton(row)}
            </>
          ) : !online ? (
            // Without Ollama there is no telling which models are installed.
            <Chip label={t("models.ollamaModels.installStateUnknown")} size="small" variant="outlined" title={t("models.ollamaModels.offline")} />
          ) : isCommercialBlocked(row) ? (
            <CommercialBlockChip row={row} />
          ) : (
            <Tooltip title={newerOllamaText}>
              <span>
                <Button
                  variant="outlined"
                  size="small"
                  startIcon={<CloudDownloadIcon />}
                  onClick={() => requestInstall(row)}
                  disabled={isDownloading || !online || row.needs_newer_ollama}
                >
                  {t("dialogs.shared.install")}
                </Button>
              </span>
            </Tooltip>
          )}
        </Box>
      </ListItem>
    );
  };

  const rows = data?.models || [];
  const others = data?.installed_other || [];
  const customIsDownloading = isDownloading && currentModel && !rows.some((r) => r.name === currentModel);

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>{t("models.ollamaModels.title")}</DialogTitle>
      <DialogContent dividers>
        <Typography variant="body2" sx={{ color: "text.secondary", mb: 1 }}>
          {t("models.ollamaModels.intro")}
        </Typography>
        {isDownloading && (
          <Typography variant="caption" component="p" sx={{ color: "text.secondary", mb: 1 }}>
            {t("models.shared.continuesInBackground")}
          </Typography>
        )}
        {data && !online && (
          <Box sx={{ mb: 2, p: 1.5, border: 1, borderColor: "warning.main", borderRadius: 1 }}>
            <Typography variant="body2" sx={{ color: "warning.main" }}>
              {t("models.ollamaModels.offline")}
            </Typography>
          </Box>
        )}
        {error && (
          <Typography color="error" sx={{ mb: 2 }}>
            {error}
          </Typography>
        )}

        {/* Add your own: words, a name or a link; Install only for what the lookup found. */}
        <Box sx={{ mb: 2, p: 1.5, border: 1, borderColor: "divider", borderRadius: 1 }}>
          <Typography variant="subtitle2" sx={{ mb: 1 }}>
            {t("models.ollamaModels.custom.title")}
          </Typography>
          <Box sx={{ display: "flex", gap: 1, alignItems: "flex-start", flexWrap: "wrap" }}>
            <TextField
              size="small"
              sx={{ flex: "1 1 320px" }}
              label={t("models.ollamaModels.custom.label")}
              placeholder="qwen3.5 · coding · hf.co/user/repo:Q4_K_M · https://ollama.com/library/…"
              value={customText}
              onChange={(e) => {
                setCustomText(e.target.value);
                setCustomName(null);
                setCustomError(null);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  searchCustom();
                }
              }}
              error={Boolean(customError)}
              helperText={
                customError ||
                (customName
                  ? t("models.ollamaModels.custom.hfNotChecked", { name: customName })
                  : t("models.ollamaModels.custom.help"))
              }
              slotProps={{ htmlInput: { maxLength: 300, spellCheck: false, "data-testid": "ollama-custom-model" } }}
            />
            {customName ? (
              <Button
                variant="outlined"
                size="small"
                startIcon={<CloudDownloadIcon />}
                onClick={installCustom}
                disabled={isDownloading || !online}
                sx={{ mt: 0.5 }}
              >
                {t("dialogs.shared.install")}
              </Button>
            ) : (
              <ActionButton onClick={searchCustom} loading={checking} disabled={!customText.trim()} sx={{ mt: 0.5 }}>
                {t("models.ollamaModels.custom.search")}
              </ActionButton>
            )}
          </Box>
          {customIsDownloading && (
            <Box sx={{ mt: 1 }}>
              <Typography variant="caption">
                {t("models.ollamaModels.custom.downloading", { name: currentModel })}{" "}
                {progressLabel()}
              </Typography>
              <LinearProgress
                variant={downloadStatus.progress > 0 ? "determinate" : "indeterminate"}
                value={downloadStatus.progress}
                sx={{ mt: 0.5 }}
              />
            </Box>
          )}
        </Box>

        {loading && !data ? (
          <Box sx={{ display: "flex", justifyContent: "center", p: 3 }}>
            <CircularProgress />
          </Box>
        ) : (
          <List disablePadding>
            {GROUP_ORDER.map((group) => {
              const inGroup = rows.filter((r) => r.group === group);
              if (!inGroup.length) return null;
              return (
                <React.Fragment key={group}>
                  <Typography variant="overline" sx={{ color: "text.secondary", px: 2, pt: 1.5, display: "block" }}>
                    {t(`models.ollamaModels.groups.${group}`)}
                  </Typography>
                  {inGroup.map(renderRow)}
                </React.Fragment>
              );
            })}
            {others.length > 0 && (
              <>
                <Typography variant="overline" sx={{ color: "text.secondary", px: 2, pt: 1.5, display: "block" }}>
                  {t("models.ollamaModels.groups.installedOther")}
                </Typography>
                {others.map(renderRow)}
              </>
            )}
          </List>
        )}
        {data?.catalog_refreshed_at && (
          <Typography variant="caption" component="p" sx={{ color: "text.secondary", mt: 1.5 }}>
            {t("models.ollamaModels.catalogDate", { date: data.catalog_refreshed_at })}
          </Typography>
        )}
      </DialogContent>
      <DialogActions>
        {updateResult && (
          <Typography
            variant="caption"
            role="status"
            sx={{ mr: "auto", pl: 1, color: updateResult.error ? "error.main" : "text.secondary" }}
          >
            {updateResult.text}
          </Typography>
        )}
        <ActionButton
          onClick={checkForUpdates}
          loading={updateBusy}
          disabled={loading}
          tooltip={t("models.ollamaModels.checkUpdatesTooltip")}
        >
          {t("models.ollamaModels.checkUpdates")}
        </ActionButton>
        <Tooltip title={t("models.ollamaModels.refreshTooltip")}>
          <span>
            <ActionButton onClick={fetchModels} disabled={loading}>
              {t("models.ollamaModels.refresh")}
            </ActionButton>
          </span>
        </Tooltip>
        <Button onClick={onClose}>{t("dialogs.shared.close")}</Button>
      </DialogActions>

      <OllamaLookupDialog
        open={Boolean(lookupQuery)}
        query={lookupQuery || ""}
        onClose={() => setLookupQuery(null)}
        onInstall={installFound}
        installDisabled={isDownloading || !online}
      />
      <ConfirmActionDialog
        open={Boolean(fitTarget)}
        reversible
        title={t(fitTarget?.fit === "too_big" ? "models.ollamaModels.fitWarn.tooBigTitle" : "models.ollamaModels.fitWarn.splitTitle", {
          name: fitTarget?.name || "",
        })}
        description={t(
          fitTarget?.fit === "too_big"
            ? machine.app_memory_gb
              ? "models.ollamaModels.fitWarn.tooBigApp"
              : machine.wsl
                ? "models.ollamaModels.fitWarn.tooBigWsl"
                : "models.ollamaModels.fitWarn.tooBig"
            : "models.ollamaModels.fitWarn.split",
          { size: machine.app_memory_gb },
        )}
        facts={[
          { label: t("models.ollamaModels.fitWarn.needs"), value: gbLabel(fitTarget?.need_gb) },
          ...(cardGb ? [{ label: t("models.ollamaModels.fitWarn.card"), value: gbLabel(cardGb) }] : []),
          ...(machine.total_ram_gb
            ? [{ label: machine.wsl ? t("models.ollamaModels.fitWarn.ramWsl") : t("models.ollamaModels.fitWarn.ram"), value: gbLabel(machine.total_ram_gb) }]
            : []),
          { label: t("models.ollamaModels.fitWarn.download"), value: gbLabel(fitTarget?.size_gb) },
        ]}
        confirmLabel={t("models.ollamaModels.fitWarn.installAnyway")}
        onClose={() => setFitTarget(null)}
        onConfirm={async () => {
          const target = fitTarget;
          setFitTarget(null);
          if (target && (await startPull(target.name, { sizeGb: target.size_gb })) && target.fromLookup) setCustomText("");
        }}
      />
      <ConfirmActionDialog
        open={Boolean(removeTarget)}
        title={t("models.ollamaModels.deleteTitle", { name: removeTarget?.installed_name || removeTarget?.name || "" })}
        description={t("models.ollamaModels.deleteDescription")}
        facts={removeTarget?.size_gb ? [{ label: t("models.ollamaModels.deleteFrees"), value: gbLabel(removeTarget.size_gb) }] : []}
        keeps={t("models.ollamaModels.deleteKeeps")}
        confirmLabel={t("models.ollamaModels.delete")}
        busy={removeBusy}
        onConfirm={handleRemove}
        onClose={() => !removeBusy && setRemoveTarget(null)}
      />
    </Dialog>
  );
};

export default OllamaModelsModal;
