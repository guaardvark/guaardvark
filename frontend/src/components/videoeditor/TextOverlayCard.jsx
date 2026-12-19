// Video Text card for the Video Editor: pick one of the editor's videos, type
// some text, hit Render. The backend burns it in with ffmpeg drawtext and
// registers the result as a new Document; the original is left alone.
import React, { useMemo, useState } from "react";
import {
  Box,
  Typography,
  Stack,
  TextField,
  Button,
  Slider,
  CircularProgress,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  FormControlLabel,
  Switch,
  Alert,
} from "@mui/material";
import { AutoFixHigh as RenderIcon } from "@mui/icons-material";
import { overlayText } from "../../api/videoOverlayService";
import { formatUiError } from "../../utils/uiError";
import { useUiTranslation, translate } from "../../i18n";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

// The nine positions the backend supports; values match _VALID_POSITIONS.
const positionOptions = () => [
  { value: "top-left", label: translate("videoTextOverlay.positions.topLeft") },
  { value: "top-center", label: translate("videoTextOverlay.positions.topCenter") },
  { value: "top-right", label: translate("videoTextOverlay.positions.topRight") },
  { value: "middle-left", label: translate("videoTextOverlay.positions.middleLeft") },
  { value: "center", label: translate("videoTextOverlay.positions.center") },
  { value: "middle-right", label: translate("videoTextOverlay.positions.middleRight") },
  { value: "bottom-left", label: translate("videoTextOverlay.positions.bottomLeft") },
  { value: "bottom-center", label: translate("videoTextOverlay.positions.bottomCenter") },
  { value: "bottom-right", label: translate("videoTextOverlay.positions.bottomRight") },
];

const colorPresets = () => [
  { value: "white", label: translate("videoTextOverlay.colors.white") },
  { value: "black", label: translate("videoTextOverlay.colors.black") },
  { value: "yellow", label: translate("videoTextOverlay.colors.yellow") },
  { value: "red", label: translate("videoTextOverlay.colors.red") },
  { value: "#22c55e", label: translate("videoTextOverlay.colors.green") },
  { value: "#3b82f6", label: translate("videoTextOverlay.colors.blue") },
  { value: "#f97316", label: translate("videoTextOverlay.colors.orange") },
];

const TextOverlayCard = ({ videos = [], loading = false, onRendered }) => {
  const { t } = useUiTranslation();
  const [selectedDocId, setSelectedDocId] = useState("");
  const [text, setText] = useState("");
  const [fontSize, setFontSize] = useState(48);
  const [fontColor, setFontColor] = useState("white");
  const [position, setPosition] = useState("bottom-center");
  const [border, setBorder] = useState(true);
  const [boxBackground, setBoxBackground] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);

  const selectedVideo = useMemo(
    () => videos.find((v) => v.id === selectedDocId),
    [videos, selectedDocId],
  );
  const inputPreviewUrl = selectedDocId
    ? `${API_BASE}/files/document/${selectedDocId}/download`
    : null;

  const handleRender = async () => {
    if (!selectedDocId) {
      setError(t("videoTextOverlay.pickFirst"));
      return;
    }
    if (!text.trim()) {
      setError(t("videoTextOverlay.typeSomething"));
      return;
    }
    setRendering(true);
    setError(null);
    setResult(null);
    try {
      const newDoc = await overlayText({
        documentId: selectedDocId,
        text: text.trim(),
        fontSize,
        fontColor,
        position,
        border,
        boxBackground,
      });
      setResult({
        ...newDoc,
        full_url: `${API_BASE}/files/document/${newDoc.id}/download`,
      });
      if (onRendered) onRendered(newDoc);
    } catch (e) {
      console.error("Render failed:", e);
      setError(
        e.response?.data?.error?.message ||
          e.response?.data?.message ||
          e.message ||
          t("videoTextOverlay.renderFailed"),
      );
    } finally {
      setRendering(false);
    }
  };

  const heading = result
    ? t("videoTextOverlay.result")
    : selectedVideo
      ? t("videoTextOverlay.source")
      : t("videoTextOverlay.preview");

  return (
    <Box sx={{ display: "flex", flexWrap: "wrap", gap: 2, p: 1.5, height: "100%", overflow: "auto", alignContent: "flex-start" }}>
      <Stack spacing={2} sx={{ flex: "1 1 300px", minWidth: 260 }}>
        <FormControl variant="filled" fullWidth size="small">
          <InputLabel>{t("videoTextOverlay.pickVideo")}</InputLabel>
          <Select
            value={selectedDocId}
            onChange={(e) => { setSelectedDocId(e.target.value); setResult(null); }}
            disabled={loading || rendering}
            sx={{ borderRadius: 2 }}
            MenuProps={{ slotProps: { paper: { sx: { maxHeight: 360 } } } }}
          >
            {videos.length === 0 && (
              <MenuItem value="" disabled>
                {loading ? t("videoTextOverlay.loading") : t("videoTextOverlay.noVideos")}
              </MenuItem>
            )}
            {videos.map((v) => (
              <MenuItem key={v.id} value={v.id}>
                <Box sx={{ display: "flex", justifyContent: "space-between", width: "100%" }}>
                  <span>{v.filename}</span>
                  {v.size != null && (
                    <Typography component="span" variant="caption" sx={{ opacity: 0.5, ml: 2 }}>
                      {(v.size / 1024 / 1024).toFixed(1)} MB
                    </Typography>
                  )}
                </Box>
              </MenuItem>
            ))}
          </Select>
        </FormControl>

        <TextField
          fullWidth
          variant="filled"
          multiline
          minRows={2}
          label={t("videoTextOverlay.text")}
          placeholder={t("videoTextOverlay.textPlaceholder")}
          value={text}
          onChange={(e) => setText(e.target.value)}
          helperText={`${text.length} / 500`}
          sx={{ "& .MuiFilledInput-root": { borderRadius: 2 } }}
          slotProps={{ htmlInput: { maxLength: 500 } }}
        />

        <Box>
          <Typography variant="caption" sx={{ fontWeight: "bold" }}>
            {t("videoTextOverlay.fontSize", { size: fontSize })}
          </Typography>
          <Slider value={fontSize} min={16} max={144} step={2} onChange={(_e, v) => setFontSize(v)} />
        </Box>

        <FormControl variant="filled" fullWidth size="small">
          <InputLabel>{t("videoTextOverlay.color")}</InputLabel>
          <Select value={fontColor} onChange={(e) => setFontColor(e.target.value)} sx={{ borderRadius: 2 }}>
            {colorPresets().map((c) => (
              <MenuItem key={c.value} value={c.value}>
                <Box sx={{ display: "flex", alignItems: "center", gap: 1.5 }}>
                  <Box
                    sx={{
                      width: 18, height: 18, borderRadius: "4px",
                      backgroundColor: c.value, border: "1px solid rgba(255,255,255,0.2)",
                    }}
                  />
                  {c.label}
                </Box>
              </MenuItem>
            ))}
          </Select>
        </FormControl>

        <FormControl variant="filled" fullWidth size="small">
          <InputLabel>{t("videoTextOverlay.position")}</InputLabel>
          <Select value={position} onChange={(e) => setPosition(e.target.value)} sx={{ borderRadius: 2 }}>
            {positionOptions().map((p) => (
              <MenuItem key={p.value} value={p.value}>{p.label}</MenuItem>
            ))}
          </Select>
        </FormControl>

        <Box sx={{ display: "flex", gap: 3, flexWrap: "wrap" }}>
          <FormControlLabel
            control={<Switch checked={border} onChange={(e) => setBorder(e.target.checked)} size="small" />}
            label={<Typography variant="caption">{t("videoTextOverlay.outline")}</Typography>}
          />
          <FormControlLabel
            control={<Switch checked={boxBackground} onChange={(e) => setBoxBackground(e.target.checked)} size="small" />}
            label={<Typography variant="caption">{t("videoTextOverlay.backgroundBox")}</Typography>}
          />
        </Box>

        {error && <Alert severity="error" onClose={() => setError(null)}>{formatUiError(error)}</Alert>}

        <Button
          variant="contained"
          startIcon={rendering ? <CircularProgress size={20} color="inherit" /> : <RenderIcon />}
          disabled={rendering || !selectedDocId || !text.trim()}
          onClick={handleRender}
          sx={{ py: 1.2, borderRadius: 2 }}
        >
          {rendering ? t("videoTextOverlay.rendering") : t("videoTextOverlay.render")}
        </Button>
      </Stack>

      <Box sx={{ flex: "1 1 300px", minWidth: 260 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: "bold", mb: 1 }}>{heading}</Typography>
        {result ? (
          <Stack spacing={1.5}>
            <Typography variant="body2" sx={{ opacity: 0.7 }}>{result.filename}</Typography>
            <Box sx={{ borderRadius: 2, overflow: "hidden", bgcolor: "#000" }}>
              <video key={result.id} src={result.full_url} controls autoPlay style={{ width: "100%", display: "block" }} />
            </Box>
            <Box sx={{ display: "flex", gap: 1 }}>
              <Button variant="outlined" size="small" onClick={() => window.open(result.full_url, "_blank")}>
                {t("videoTextOverlay.download")}
              </Button>
              <Button variant="text" size="small" onClick={() => setResult(null)}>
                {t("videoTextOverlay.renderAgain")}
              </Button>
            </Box>
          </Stack>
        ) : selectedVideo && inputPreviewUrl ? (
          <Stack spacing={1.5}>
            <Typography variant="body2" sx={{ opacity: 0.7 }}>{selectedVideo.filename}</Typography>
            <Box sx={{ borderRadius: 2, overflow: "hidden", bgcolor: "#000" }}>
              <video key={selectedVideo.id} src={inputPreviewUrl} controls style={{ width: "100%", display: "block" }} />
            </Box>
            <Typography variant="caption" sx={{ opacity: 0.6 }}>
              {t("videoTextOverlay.originalPreserved")}
            </Typography>
          </Stack>
        ) : (
          <Typography variant="body2" sx={{ opacity: 0.5 }}>
            {t("videoTextOverlay.previewHint")}
          </Typography>
        )}
      </Box>
    </Box>
  );
};

export default TextOverlayCard;
