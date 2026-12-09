// frontend/src/components/modals/UpscalingModelsModal.jsx
// Install registered upscaling weights (plugin model registry), and the Face
// Enhancement weights where the service can run them. The plugin downloads in
// the background and the shared download store follows it, so this dialog
// closes at any time and shows the progress again when reopened.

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
} from "@mui/material";
import AutoFixHighIcon from "@mui/icons-material/AutoFixHigh";
import CloudDownloadIcon from "@mui/icons-material/CloudDownload";
import CheckCircleIcon from "@mui/icons-material/CheckCircle";
import * as upscalingService from "../../api/upscalingService";
import { translate, useUiTranslation } from "../../i18n";
import {
  CommercialBlockChip,
  CommercialBlockNote,
  isCommercialBlocked,
  useCommercialAckRefresh,
} from "../models/CommercialBlock";
import { useDownloadStatus, useModelDownloadsStore, useModelsChanged } from "../../stores/useModelDownloadsStore";
import { offerNetworkAccess } from "../../api/networkAccess";

const IDLE_DOWNLOAD = {
  is_downloading: false,
  current_model: null,
  status: "idle",
  progress: 0,
  speed_mbps: 0,
  downloaded_mb: 0,
  total_mb: 0,
};

function normalizeModelsPayload(res) {
  const raw = res?.data ?? res;
  if (raw?.downloaded || raw?.available) return raw;
  return { downloaded: [], available: [] };
}

function buildRows(payload) {
  const downloaded = (payload.downloaded || []).map((m) => ({
    name: m.name,
    scale: m.scale,
    size_mb: m.size_mb,
    is_downloaded: true,
    commercial_blocked: m.commercial_blocked,
    commercial_block_reason: m.commercial_block_reason,
  }));
  const available = (payload.available || []).map((m) => ({
    name: m.name,
    scale: m.scale,
    size_mb: m.size_mb,
    is_downloaded: false,
    incomplete: m.incomplete,
    commercial_blocked: m.commercial_blocked,
    commercial_block_reason: m.commercial_block_reason,
  }));
  const rows = [...downloaded, ...available];
  // Offered only where gfpgan loads in the service; elsewhere the weights
  // would sit unused.
  const face = payload.face_enhance;
  if (face?.supported) {
    rows.push({
      name: face.name,
      size_mb: face.installed ? null : face.size_mb,
      is_downloaded: !!face.installed,
      is_face_enhance: true,
      commercial_blocked: face.commercial_blocked,
      commercial_block_reason: face.commercial_block_reason,
    });
  }
  rows.sort((a, b) => a.name.localeCompare(b.name));
  return rows;
}

// installModelName: opened from a page's Install button. That row's install
// starts once the list has loaded, as if the person had clicked Install on it.
// What a finished install changes on the page is the page's to follow
// (useModelsChanged("upscale")), since the dialog may be closed by then.
const UpscalingModelsModal = ({ open, onClose, showMessage, installModelName }) => {
  const { t } = useUiTranslation();
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const downloadStatus = useDownloadStatus("upscale", IDLE_DOWNLOAD);
  const refreshDownload = useModelDownloadsStore((s) => s.refresh);
  const markStarted = useModelDownloadsStore((s) => s.markStarted);
  const installStartedRef = useRef(false);

  const isDownloading = Boolean(downloadStatus.is_downloading);

  const fetchModels = useCallback(async () => {
    try {
      setLoading(true);
      const res = await upscalingService.getModels();
      const payload = normalizeModelsPayload(res);
      setRows(buildRows(payload));
      setError(null);
    } catch (err) {
      setError(err.message || translate("models.upscalingModels.errorFetching"));
    } finally {
      setLoading(false);
    }
  }, []);
  // A license confirmed in a row opens up every row under it.
  useCommercialAckRefresh(fetchModels);

  useEffect(() => {
    if (open) {
      fetchModels();
      refreshDownload("upscale");
    } else {
      setRows([]);
      setError(null);
      installStartedRef.current = false;
    }
  }, [open, fetchModels, refreshDownload]);

  // A download ended (the store toasts how): show the new install state.
  useModelsChanged("upscale", () => {
    if (open) fetchModels();
  });

  const handleDownload = async (row) => {
    try {
      const res = await upscalingService.downloadModel(row.name);
      if (res?.data?.already_installed) {
        await fetchModels();
        return;
      }
      showMessage?.(t("models.shared.startedDownloadingDots", { name: row.name }), "info");
      markStarted(
        "upscale",
        {
          ...IDLE_DOWNLOAD,
          is_downloading: true,
          current_model: row.name,
          status: "starting",
          total_mb: row.size_mb || 0,
        },
        row.name,
      );
    } catch (err) {
      if (offerNetworkAccess(err, () => handleDownload(row))) return;
      const msg =
        err?.data?.error?.message ||
        err?.data?.message ||
        err?.message ||
        t("models.upscalingModels.downloadFailed");
      // 409: another install is running (or Face Enhancement cannot run here).
      showMessage?.(msg, err?.status === 409 ? "warning" : "error");
      if (err?.status === 409) refreshDownload("upscale");
    }
  };

  useEffect(() => {
    if (!open || !installModelName || loading || installStartedRef.current) return;
    const row = rows.find((r) => r.name === installModelName);
    if (!row) return;
    installStartedRef.current = true;
    if (!row.is_downloaded && !isDownloading && !isCommercialBlocked(row)) handleDownload(row);
  }, [open, installModelName, loading, rows, isDownloading]);

  return (
    <Dialog open={open} onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle>{t("models.upscalingModels.title")}</DialogTitle>
      <DialogContent dividers>
        {isDownloading && (
          <Typography variant="caption" component="p" sx={{ color: "text.secondary", mb: 1 }}>
            {t("models.shared.continuesInBackground")}
          </Typography>
        )}
        {error && (
          <Box sx={{ mb: 2 }}>
            <Typography color="error">{error}</Typography>
          </Box>
        )}

        {loading ? (
          <Box sx={{ display: "flex", justifyContent: "center", p: 3 }}>
            <CircularProgress />
          </Box>
        ) : (
          <List disablePadding>
            {rows.map((model) => {
              const isThis = isDownloading && downloadStatus.current_model === model.name;
              return (
                <ListItem key={model.name} divider sx={{ py: 1.5 }}>
                  <ListItemIcon>
                    <AutoFixHighIcon color={model.is_downloaded ? "primary" : "action"} />
                  </ListItemIcon>
                  <ListItemText
                    primary={
                      <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
                        <Typography variant="body1" sx={{ fontWeight: 500 }}>
                          {model.name}
                        </Typography>
                        <Chip
                          label={
                            model.is_face_enhance
                              ? t("models.upscalingModels.faceEnhance")
                              : model.scale != null
                                ? `${model.scale}x`
                                : "—"
                          }
                          size="small"
                          variant="outlined"
                        />
                        {model.size_mb != null && (
                          <Chip label={`${model.size_mb} MB`} size="small" variant="outlined" />
                        )}
                      </Box>
                    }
                    secondary={
                      isCommercialBlocked(model) ? (
                        <CommercialBlockNote row={model} sx={{ mt: 0 }} />
                      ) : model.is_face_enhance ? (
                        model.is_downloaded
                          ? t("models.upscalingModels.faceEnhanceReady")
                          : t("models.upscalingModels.faceEnhanceNotInstalled")
                      ) : model.is_downloaded ? (
                        t("models.upscalingModels.ready")
                      ) : model.incomplete ? (
                        <Typography variant="body2" component="span" title={model.incomplete} sx={{ color: "warning.main" }}>
                          {t("models.shared.filesIncomplete", { count: 1 })}
                        </Typography>
                      ) : (
                        t("models.upscalingModels.notInstalled")
                      )
                    }
                  />

                  <Box sx={{ ml: 2, minWidth: 130, textAlign: "right" }}>
                    {isThis ? (
                      <Box sx={{ width: 130 }}>
                        <Typography variant="caption" noWrap>
                          {downloadStatus.status === "starting"
                            ? t("models.shared.startingDots")
                            : t("models.shared.progressSpeed", {
                                progress: downloadStatus.progress || 0,
                                speed: downloadStatus.speed_mbps || 0,
                              })}
                        </Typography>
                        <LinearProgress
                          variant={downloadStatus.progress > 0 ? "determinate" : "indeterminate"}
                          value={downloadStatus.progress || 0}
                          sx={{ mt: 0.5 }}
                        />
                        <Typography variant="caption" sx={{ color: "text.secondary" }}>
                          {(Number(downloadStatus.downloaded_mb) || 0).toFixed(0)} /{" "}
                          {(Number(downloadStatus.total_mb) || 0).toFixed(0)} MB
                        </Typography>
                      </Box>
                    ) : model.is_downloaded ? (
                      <Box sx={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 0.5 }}>
                        <Chip
                          icon={<CheckCircleIcon />}
                          label={t("models.shared.installed")}
                          color="success"
                          size="small"
                          variant="outlined"
                        />
                        <CommercialBlockChip row={model} />
                      </Box>
                    ) : isCommercialBlocked(model) ? (
                      <CommercialBlockChip row={model} />
                    ) : (
                      <Button
                        variant="outlined"
                        size="small"
                        startIcon={<CloudDownloadIcon />}
                        onClick={() => handleDownload(model)}
                        disabled={isDownloading}
                      >
                        {t("dialogs.shared.install")}
                      </Button>
                    )}
                  </Box>
                </ListItem>
              );
            })}
            {rows.length === 0 && !loading && (
              <Typography variant="body2" color="textSecondary" align="center" sx={{ py: 3 }}>
                {t("models.upscalingModels.noModels")}
              </Typography>
            )}
          </List>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{t("dialogs.shared.close")}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default UpscalingModelsModal;
