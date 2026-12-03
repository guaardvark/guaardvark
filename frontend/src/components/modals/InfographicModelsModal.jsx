// frontend/src/components/modals/InfographicModelsModal.jsx
// The models the Infographic tab can render with, and their Install buttons.
// They are Image Models catalog entries, so Install and its progress go
// through the Image Models downloader; this list only narrows it to the
// models the infographic tab offers.

import React, { useState, useEffect, useCallback } from "react";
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
import AutoAwesomeIcon from "@mui/icons-material/AutoAwesome";
import CloudDownloadIcon from "@mui/icons-material/CloudDownload";
import CheckCircleIcon from "@mui/icons-material/CheckCircle";
import axios from "axios";
import { translate, useUiTranslation } from "../../i18n";
import { useDownloadStatus, useModelDownloadsStore, useModelsChanged } from "../../stores/useModelDownloadsStore";
import { offerNetworkAccess } from "../../api/networkAccess";

const IDLE_DOWNLOAD = {
  is_downloading: false,
  current_model: null,
  progress: 0,
  status: "idle",
  speed_mbps: 0,
  downloaded_gb: 0,
  total_gb: 0,
  error: null,
};

const InfographicModelsModal = ({ open, onClose, showMessage }) => {
  const { t } = useUiTranslation();
  const [models, setModels] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  // The image downloader's run, followed by the shared store.
  const dl = useDownloadStatus("image", IDLE_DOWNLOAD);
  const refreshDownload = useModelDownloadsStore((s) => s.refresh);
  const markStarted = useModelDownloadsStore((s) => s.markStarted);

  const fetchModels = useCallback(async () => {
    try {
      setLoading(true);
      const res = await axios.get("/api/infographic/models");
      if (res.data?.success) {
        setModels(res.data.models || []);
        setError(null);
      } else {
        setError(translate("models.shared.failedToLoadModels"));
      }
    } catch (err) {
      setError(err.message || translate("models.shared.errorFetchingModels"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) {
      fetchModels();
      refreshDownload("image");
    } else {
      setModels([]);
      setError(null);
    }
  }, [open, fetchModels, refreshDownload]);

  // A download ended (the store toasts how): show the new install state.
  useModelsChanged("image", () => {
    if (open) fetchModels();
  });

  const handleInstall = async (assetId) => {
    try {
      const res = await axios.post("/api/batch-image/models/download", { model_path: assetId });
      if (res.data?.success && res.data.data?.already_installed) {
        fetchModels();
      } else if (res.data?.success) {
        const asset = models.find((m) => m.id === assetId);
        showMessage?.(t("models.shared.startedDownloading", { name: asset?.name || assetId }), "info");
        markStarted(
          "image",
          {
            ...IDLE_DOWNLOAD,
            is_downloading: true,
            current_model: assetId,
            status: "starting",
            total_gb: asset?.size_gb || 0,
          },
          asset?.name || assetId,
        );
      } else {
        showMessage?.(res.data?.error || t("models.shared.failedToStart"), "error");
      }
    } catch (err) {
      if (offerNetworkAccess(err, () => handleInstall(assetId))) return;
      if (err.response?.status === 409) {
        showMessage?.(t("models.shared.anotherDownloadRunning"), "warning");
      } else {
        showMessage?.(err.response?.data?.error || err.message || t("models.shared.errorStartingDownload"), "error");
      }
    }
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>
        <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
          <AutoAwesomeIcon />
          {t("models.infographicModels.title")}
        </Box>
        <Typography variant="body2" sx={{ color: "text.secondary", mt: 0.5 }}>
          {t("models.infographicModels.intro")}
        </Typography>
      </DialogTitle>

      <DialogContent dividers>
        {dl.is_downloading && (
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
            {models.map((m) => {
              const isThis = dl.is_downloading && dl.current_model === m.id;
              return (
                <ListItem key={m.id} divider sx={{ py: 1.5, alignItems: "flex-start" }}>
                  <ListItemIcon sx={{ mt: 0.5 }}>
                    <AutoAwesomeIcon color={m.installed ? "primary" : "action"} />
                  </ListItemIcon>
                  <ListItemText
                    primary={
                      <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
                        <Typography variant="body1" sx={{ fontWeight: 500 }}>
                          {m.name}
                        </Typography>
                        {m.size_gb ? <Chip label={`${m.size_gb} GB`} size="small" variant="outlined" /> : null}
                        {m.default ? null : <Chip label={t("models.infographicModels.chooseOnTab")} size="small" variant="outlined" />}
                      </Box>
                    }
                    secondary={
                      <Box component="span" sx={{ display: "block", mt: 0.5 }}>
                        <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>
                          {m.description}
                        </Typography>
                        {m.license_note ? (
                          <Typography variant="caption" sx={{ display: "block", color: "warning.main", mt: 0.25 }}>
                            {m.license_note}
                          </Typography>
                        ) : null}
                      </Box>
                    }
                  />

                  <Box sx={{ ml: 2, minWidth: 160, textAlign: "right" }}>
                    {isThis ? (
                      <Box sx={{ width: 160 }}>
                        <Typography variant="caption" noWrap>
                          {dl.status === "starting"
                            ? t("models.shared.starting")
                            : t("models.shared.progressSpeed", { progress: dl.progress, speed: dl.speed_mbps })}
                        </Typography>
                        <LinearProgress
                          variant={dl.progress > 0 ? "determinate" : "indeterminate"}
                          value={dl.progress}
                          sx={{ mt: 0.5 }}
                        />
                        <Typography variant="caption" sx={{ color: "text.secondary" }}>
                          {(dl.downloaded_gb || 0).toFixed(2)} / {(dl.total_gb || 0).toFixed(2)} GB
                        </Typography>
                      </Box>
                    ) : m.installed ? (
                      <Chip
                        icon={<CheckCircleIcon />}
                        label={t("models.shared.installed")}
                        color="success"
                        size="small"
                        variant="outlined"
                      />
                    ) : (
                      <Button
                        variant="outlined"
                        size="small"
                        startIcon={<CloudDownloadIcon />}
                        onClick={() => handleInstall(m.id)}
                        disabled={dl.is_downloading}
                      >
                        {t("dialogs.shared.install")}
                      </Button>
                    )}
                  </Box>
                </ListItem>
              );
            })}
            {models.length === 0 && !loading && (
              <Typography variant="body2" color="textSecondary" align="center" sx={{ py: 3 }}>
                {t("models.infographicModels.noAssets")}
              </Typography>
            )}
          </List>
        )}
      </DialogContent>

      <DialogActions>
        <Box sx={{ flex: 1 }} />
        <Button onClick={onClose}>{t("dialogs.shared.close")}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default InfographicModelsModal;
