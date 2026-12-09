// frontend/src/components/modals/VoiceModelsModal.jsx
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
  Divider,
} from "@mui/material";
import MicIcon from "@mui/icons-material/Mic";
import RecordVoiceOverIcon from "@mui/icons-material/RecordVoiceOver";
import CloudDownloadIcon from "@mui/icons-material/CloudDownload";
import CheckCircleIcon from "@mui/icons-material/CheckCircle";
import axios from "axios";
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
  model_type: null,
  progress: 0,
  status: "idle",
  speed_mbps: 0,
  downloaded_mb: 0,
  total_mb: 0,
};

const VoiceModelsModal = ({ open, onClose, showMessage }) => {
  const { t } = useUiTranslation();
  const [models, setModels] = useState([]);
  const [loading, setLoading] = useState(true);
  // Followed by the shared store, so the dialog can close mid-download.
  const downloadStatus = useDownloadStatus("voice", IDLE_DOWNLOAD);
  const refreshDownload = useModelDownloadsStore((s) => s.refresh);
  const markStarted = useModelDownloadsStore((s) => s.markStarted);
  const [error, setError] = useState(null);

  const fetchModels = useCallback(async () => {
    try {
      setLoading(true);
      const res = await axios.get("/api/voice/models/all");
      if (res.data.success) {
        setModels(res.data.data.models);
      } else {
        setError(translate("models.voiceModels.failedToLoad"));
      }
    } catch (err) {
      setError(err.message || translate("models.voiceModels.errorFetching"));
    } finally {
      setLoading(false);
    }
  }, []);
  // A license confirmed in a row opens up every row under it.
  useCommercialAckRefresh(fetchModels);

  useEffect(() => {
    if (open) {
      fetchModels();
      refreshDownload("voice");
    } else {
      setModels([]);
      setError(null);
    }
  }, [open, fetchModels, refreshDownload]);

  // A download ended (the store toasts how): show the new install state.
  useModelsChanged("voice", () => {
    if (open) fetchModels();
  });

  const handleDownload = async (modelId, modelType) => {
    try {
      const res = await axios.post("/api/voice/models/download", {
        model_id: modelId,
        model_type: modelType,
      });
      if (res.data.success) {
        const model = models.find(
          (m) => m.id === modelId && m.model_type === modelType
        );
        showMessage?.(
          t("models.shared.startedDownloadingDots", { name: model?.name || modelId }),
          "info"
        );
        markStarted(
          "voice",
          {
            ...IDLE_DOWNLOAD,
            is_downloading: true,
            current_model: modelId,
            model_type: modelType,
            status: "starting",
            total_mb: model?.size_mb || 0,
          },
          model?.name || modelId,
        );
      } else {
        showMessage?.(res.data.error || t("models.shared.failedToStartDownload"), "error");
      }
    } catch (err) {
      if (offerNetworkAccess(err, () => handleDownload(modelId, modelType))) return;
      if (err.response?.status === 409) {
        showMessage?.(t("models.shared.downloadInProgress"), "warning");
      } else {
        showMessage?.(err.message || t("models.shared.errorStartingDownload"), "error");
      }
    }
  };

  const isDownloading = downloadStatus.is_downloading;

  // Group models by category
  const whisperModels = models.filter((m) => m.model_type === "whisper");
  const piperModels = models.filter((m) => m.model_type === "piper");

  const renderModel = (model) => {
    const isThis =
      isDownloading &&
      downloadStatus.current_model === model.id &&
      downloadStatus.model_type === model.model_type;
    const IconComponent =
      model.model_type === "whisper" ? MicIcon : RecordVoiceOverIcon;

    return (
      <ListItem key={`${model.model_type}-${model.id}`} divider sx={{ py: 1.5 }}>
        <ListItemIcon>
          <IconComponent color={model.is_downloaded ? "primary" : "action"} />
        </ListItemIcon>
        <ListItemText
          primary={
            <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
              <Typography variant="body1" sx={{ fontWeight: 500 }}>
                {model.name}
              </Typography>
              {model.size_mb > 0 && (
                <Chip
                  label={
                    model.size_mb >= 1024
                      ? `${(model.size_mb / 1024).toFixed(1)} GB`
                      : `${Math.round(model.size_mb)} MB`
                  }
                  size="small"
                  variant="outlined"
                />
              )}
            </Box>
          }
          secondary={
            <>
              {model.description}
              <CommercialBlockNote row={model} sx={{ mt: 0 }} />
            </>
          }
        />

        <Box sx={{ ml: 2, minWidth: 120, textAlign: "right" }}>
          {isThis ? (
            <Box sx={{ width: 130 }}>
              <Typography variant="caption" noWrap>
                {downloadStatus.status === "starting"
                  ? t("models.shared.startingDots")
                  : t("models.shared.progressSpeed", { progress: downloadStatus.progress, speed: downloadStatus.speed_mbps })}
              </Typography>
              <LinearProgress
                variant={downloadStatus.progress > 0 ? "determinate" : "indeterminate"}
                value={downloadStatus.progress}
                sx={{ mt: 0.5 }}
              />
              <Typography variant="caption" sx={{ color: "text.secondary" }}>
                {(downloadStatus.downloaded_mb || 0).toFixed(0)} /{" "}
                {(downloadStatus.total_mb || 0).toFixed(0)} MB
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
              onClick={() => handleDownload(model.id, model.model_type)}
              disabled={isDownloading}
            >
              {t("dialogs.shared.install")}
            </Button>
          )}
        </Box>
      </ListItem>
    );
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      maxWidth="sm"
      fullWidth
    >
      <DialogTitle>{t("models.voiceModels.title")}</DialogTitle>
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
          <>
            {/* Whisper STT section */}
            <Typography
              variant="subtitle2"
              sx={{ color: "text.secondary", mt: 1, mb: 0.5, px: 1 }}
            >
              {t("models.voiceModels.whisperSection")}
            </Typography>
            <List disablePadding>
              {whisperModels.map(renderModel)}
            </List>

            <Divider sx={{ my: 2 }} />

            {/* Piper TTS section */}
            <Typography
              variant="subtitle2"
              sx={{ color: "text.secondary", mb: 0.5, px: 1 }}
            >
              {t("models.voiceModels.piperSection")}
            </Typography>
            <List disablePadding>
              {piperModels.map(renderModel)}
            </List>

            {models.length === 0 && (
              <Typography
                variant="body2"
                color="textSecondary"
                align="center"
                sx={{ py: 3 }}
              >
                {t("models.voiceModels.noModels")}
              </Typography>
            )}
          </>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{t("dialogs.shared.close")}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default VoiceModelsModal;
