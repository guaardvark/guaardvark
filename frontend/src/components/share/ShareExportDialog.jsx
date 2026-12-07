// frontend/src/components/share/ShareExportDialog.jsx
// One dialog for every place a finished video is exported: a vertical (9:16)
// or square copy for Shorts, TikTok and Reels, how a clip of another shape is
// fitted, an optional end card, and a caption to copy. The copy is made on
// this machine (api/shareExportService.js) and lands in the Library.

import React, { useCallback, useEffect, useState } from "react";
import {
  Alert, Box, Button, Checkbox, CircularProgress, Dialog, DialogActions, DialogContent,
  DialogTitle, FormControlLabel, IconButton, LinearProgress, TextField, ToggleButton,
  ToggleButtonGroup, Tooltip, Typography,
} from "@mui/material";
import ContentCopyIcon from "@mui/icons-material/ContentCopy";
import DownloadIcon from "@mui/icons-material/Download";
import { exportForSharing, getShareInfo, shareFileUrl } from "../../api/shareExportService";
import { useUiTranslation } from "../../i18n";

const clock = (seconds) => {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
};

const megabytes = (bytes) => `${(Number(bytes || 0) / (1024 * 1024)).toFixed(1)} MB`;

// A small outline of the output's shape next to each format.
const ShapeGlyph = ({ width, height, selected }) => {
  const long = 26;
  const w = width >= height ? long : Math.round((long * width) / height);
  const h = height >= width ? long : Math.round((long * height) / width);
  return (
    <Box sx={{ width: long, height: long, display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0 }}>
      <Box sx={{ width: w, height: h, borderRadius: "3px", border: "2px solid", borderColor: selected ? "primary.main" : "text.secondary" }} />
    </Box>
  );
};

/**
 * @param {boolean} open
 * @param {function} onClose
 * @param {{documentId?: number, batchId?: string, video?: string}|null} source the video to export
 * @param {function} [onExported] called with the export's response once the file exists
 */
const ShareExportDialog = ({ open, onClose, source, onExported }) => {
  const { t } = useUiTranslation();
  const [info, setInfo] = useState(null);
  const [error, setError] = useState("");
  const [preset, setPreset] = useState("vertical");
  const [reframe, setReframe] = useState("blur");
  const [endCard, setEndCard] = useState(false);
  const [working, setWorking] = useState(false);
  const [result, setResult] = useState(null);
  const [copyNote, setCopyNote] = useState("");

  const sourceKey = source ? `${source.documentId ?? ""}|${source.batchId ?? ""}|${source.video ?? ""}` : "";

  useEffect(() => {
    if (!open || !source) return undefined;
    let current = true;
    setInfo(null);
    setError("");
    setResult(null);
    setCopyNote("");
    setEndCard(false);
    getShareInfo(source)
      .then((data) => {
        if (!current) return;
        setInfo(data);
        setPreset(data.defaults?.preset || "vertical");
        setReframe(data.defaults?.reframe || "blur");
      })
      .catch((e) => { if (current) setError(e.message); });
    return () => { current = false; };
    // Keyed on the source's fields, not on the object's identity.
  }, [open, sourceKey]);

  const spec = info?.presets?.find((p) => p.id === preset);
  const sameShape = Boolean(spec && info?.source
    && Math.abs(info.source.width / info.source.height - spec.width / spec.height) < 0.01);
  const tooLong = Boolean(info && info.source.duration > info.short_form_max_seconds);
  const caption = result?.caption || info?.caption || "";

  const copyCaption = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(caption);
      setCopyNote(t("share.export.copied"));
    } catch {
      setCopyNote(t("share.export.copyFailed"));
    }
  }, [caption, t]);

  const start = useCallback(async () => {
    setWorking(true);
    setError("");
    try {
      const done = await exportForSharing(source, { preset, reframe, endCard });
      setResult(done);
      onExported?.(done);
    } catch (e) {
      setError(t("share.export.failed", { error: e.message }));
    } finally {
      setWorking(false);
    }
  }, [source, preset, reframe, endCard, onExported, t]);

  const fileUrl = result ? shareFileUrl(result.url) : null;

  return (
    <Dialog open={open} onClose={working ? undefined : onClose} maxWidth="sm" fullWidth data-testid="share-export-dialog">
      <DialogTitle>{t("share.export.title")}</DialogTitle>
      <DialogContent sx={{ display: "flex", flexDirection: "column", gap: 2 }}>
        {error && <Alert severity="error" onClose={() => setError("")}>{error}</Alert>}

        {!info && !error && (
          <Box sx={{ display: "flex", alignItems: "center", gap: 1.5, py: 2 }}>
            <CircularProgress size={18} />
            <Typography variant="body2" color="text.secondary">{t("share.export.loading")}</Typography>
          </Box>
        )}

        {info && !result && (
          <>
            <Typography variant="body2" color="text.secondary">
              {t("share.export.sourceLine", {
                width: info.source.width, height: info.source.height, duration: clock(info.source.duration),
              })}
            </Typography>

            <Box>
              <Typography variant="overline" color="text.secondary">{t("share.export.format")}</Typography>
              <ToggleButtonGroup
                exclusive fullWidth size="small" value={preset} disabled={working}
                onChange={(_e, value) => value && setPreset(value)}
              >
                {info.presets.map((p) => (
                  <ToggleButton key={p.id} value={p.id} sx={{ textTransform: "none", justifyContent: "flex-start", gap: 1.25, py: 1 }}>
                    <ShapeGlyph width={p.width} height={p.height} selected={preset === p.id} />
                    <Box sx={{ textAlign: "left" }}>
                      <Typography variant="body2" sx={{ fontWeight: 600 }}>{t(`share.export.presets.${p.id}`, { defaultValue: p.id })}</Typography>
                      <Typography variant="caption" color="text.secondary">{t(`share.export.presets.${p.id}Hint`, { defaultValue: "" })}</Typography>
                    </Box>
                  </ToggleButton>
                ))}
              </ToggleButtonGroup>
              {spec && (
                <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.5 }}>
                  {t("share.export.presetSpec", { width: spec.width, height: spec.height, fps: spec.fps })}
                </Typography>
              )}
            </Box>

            <Box>
              <Typography variant="overline" color="text.secondary">{t("share.export.reframe")}</Typography>
              {sameShape ? (
                <Typography variant="body2" color="text.secondary">{t("share.export.sameShape")}</Typography>
              ) : (
                <>
                  <ToggleButtonGroup
                    exclusive fullWidth size="small" value={reframe} disabled={working}
                    onChange={(_e, value) => value && setReframe(value)}
                  >
                    {info.reframes.map((id) => (
                      <ToggleButton key={id} value={id} sx={{ textTransform: "none" }}>
                        {t(`share.export.reframes.${id}`, { defaultValue: id })}
                      </ToggleButton>
                    ))}
                  </ToggleButtonGroup>
                  <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.5 }}>
                    {t(`share.export.reframes.${reframe}Hint`, { defaultValue: "" })}
                  </Typography>
                </>
              )}
            </Box>

            {info.end_card?.available && (
              <Box>
                <FormControlLabel
                  control={<Checkbox size="small" checked={endCard} disabled={working} onChange={(e) => setEndCard(e.target.checked)} />}
                  label={<Typography variant="body2">{t("share.export.endCard")}</Typography>}
                />
                {endCard && (
                  <Typography variant="caption" color="text.secondary" sx={{ display: "block", ml: 4 }}>
                    {t("share.export.endCardHint", { seconds: info.end_card.seconds })}
                  </Typography>
                )}
              </Box>
            )}

            {tooLong && (
              <Alert severity="warning" variant="outlined">
                {t("share.export.tooLong", {
                  duration: clock(info.source.duration), limit: clock(info.short_form_max_seconds),
                })}
              </Alert>
            )}
          </>
        )}

        {result && (
          <>
            <Alert severity="success" variant="outlined">{t("share.export.done", { filename: result.filename })}</Alert>
            <Box sx={{ display: "flex", justifyContent: "center", bgcolor: "black", borderRadius: 1, overflow: "hidden" }}>
              <video src={fileUrl} controls playsInline style={{ maxHeight: 340, maxWidth: "100%" }} />
            </Box>
            <Typography variant="caption" color="text.secondary">
              {t("share.export.resultLine", {
                width: result.result.width, height: result.result.height,
                duration: clock(result.result.duration), size: megabytes(result.result.size_bytes),
              })}
            </Typography>
          </>
        )}

        {caption && (
          <Box>
            <TextField
              label={t("share.export.caption")}
              value={caption}
              multiline
              fullWidth
              size="small"
              slotProps={{
                input: {
                  readOnly: true,
                  endAdornment: (
                    <Tooltip title={t("share.export.copy")}>
                      <IconButton size="small" onClick={copyCaption} aria-label={t("share.export.copy")}>
                        <ContentCopyIcon fontSize="small" />
                      </IconButton>
                    </Tooltip>
                  ),
                },
              }}
              helperText={copyNote || t("share.export.captionHint")}
            />
          </Box>
        )}

        {working && (
          <Box>
            <LinearProgress />
            <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.75 }}>
              {t("share.export.workingHint")}
            </Typography>
          </Box>
        )}
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2 }}>
        {result && (
          <Button onClick={() => setResult(null)} sx={{ textTransform: "none", mr: "auto" }}>
            {t("share.export.another")}
          </Button>
        )}
        <Button onClick={onClose} disabled={working} sx={{ textTransform: "none" }}>{t("share.export.close")}</Button>
        {result ? (
          <Button
            variant="contained" component="a" href={fileUrl} download={result.filename}
            startIcon={<DownloadIcon />} sx={{ textTransform: "none" }}
          >
            {t("share.export.download")}
          </Button>
        ) : (
          <Button
            variant="contained" onClick={start} disabled={!info || working}
            startIcon={working ? <CircularProgress size={16} color="inherit" /> : null}
            sx={{ textTransform: "none" }}
          >
            {working ? t("share.export.working") : t("share.export.start")}
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
};

export default ShareExportDialog;
