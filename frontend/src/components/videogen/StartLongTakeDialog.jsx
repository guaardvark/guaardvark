// frontend/src/components/videogen/StartLongTakeDialog.jsx
//
// Start a long take from what the Video page holds: the prompt becomes the
// brief, and the look, the start and end pictures, the frame shape, the cast
// and the video LoRAs go with it where a long take can use them. The take is
// planned and opened on the Long Take page; nothing renders from here.

import React, { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  InputLabel,
  MenuItem,
  Select,
  TextField,
  Typography,
} from "@mui/material";
import { createLongTake, listLongTakes } from "../../api/longTakeService";
import { loraChoicePayload, offeredFor } from "./VideoLoraPanel";
import { useUiTranslation } from "../../i18n";

const PREFERRED_SECONDS = 30;
const errorText = (e) => e?.response?.data?.error || e?.message || String(e);

/**
 * The keyframe model every kept cast member has a LoRA for: "" for the long
 * take's own default, or null when no one model fits them all.
 */
export function castKeyframeModel(members, modelIds, defaultModel) {
  if (!members.length) return "";
  const fits = (modelIds || []).filter((id) => members.every((m) => (m.models || []).includes(id)));
  if (!fits.length) return null;
  return fits.includes(defaultModel) ? "" : fits[0];
}

/**
 * @param {boolean} open
 * @param {function} onClose
 * @param {string} prompt                 the page's prompt text
 * @param {string} look                   its Look & Feel
 * @param {{path: string, name?: string}|null} startImage
 * @param {{ref: string, name?: string}|null} endImage
 * @param {string} aspectRatio            the page's frame shape, like "16:9"
 * @param {Array<number>} subjectIds      Cast Library members picked on the page
 * @param {Array<{id: string, strength?: number}>} adapters  video LoRAs switched on
 * @param {string} [textEncoder]
 * @param {Array<object>} modelRows       rows of GET /batch-video/models
 */
const StartLongTakeDialog = ({
  open, onClose, prompt, look, startImage, endImage, aspectRatio, subjectIds, adapters, textEncoder, modelRows,
}) => {
  const { t } = useUiTranslation();
  const navigate = useNavigate();
  const [info, setInfo] = useState(null);
  const [brief, setBrief] = useState("");
  const [seconds, setSeconds] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return undefined;
    let alive = true;
    setBrief((prompt || "").trim());
    setError("");
    listLongTakes()
      .then((data) => {
        if (!alive) return;
        setInfo(data);
        const lengths = (data?.limits?.lengths || []).map((row) => row.duration_s);
        setSeconds(lengths.includes(PREFERRED_SECONDS) ? PREFERRED_SECONDS : lengths[0] ?? PREFERRED_SECONDS);
      })
      .catch((e) => { if (alive) setError(errorText(e)); });
    return () => { alive = false; };
    // The prompt is read when the dialog opens; typing in the brief is not overwritten.
  }, [open]);

  const carried = useMemo(() => {
    const canvases = info?.canvases || {};
    const shape = canvases[aspectRatio] ? aspectRatio : "";
    const sizes = canvases[shape || Object.keys(canvases)[0]] || {};
    const castRows = info?.cast || [];
    const members = (subjectIds || []).map((id) => castRows.find((c) => c.id === id)).filter(Boolean);
    const model = castKeyframeModel(members, (info?.keyframe_models || []).map((m) => m.id), info?.default_keyframe_model);
    const loras = loraChoicePayload(
      { adapters: adapters || [], text_encoder: textEncoder || "" },
      offeredFor(modelRows, [info?.segment_model]),
    );
    return {
      shape,
      size: sizes.full ? "full" : Object.keys(sizes)[0] || "",
      members: model === null ? [] : members,
      keyframeModel: model || "",
      castLeftOut: (subjectIds || []).length - (model === null ? 0 : members.length),
      loras,
      lorasLeftOut: (adapters || []).length - (loras.video_adapters || []).length,
    };
  }, [info, aspectRatio, subjectIds, adapters, textEncoder, modelRows]);

  const lengths = info?.limits?.lengths || [];
  const lines = [
    (look || "").trim() && t("videoGenerator.longTake.carriesLook"),
    startImage?.path && t("videoGenerator.longTake.carriesStart", { name: startImage.name || "" }),
    endImage?.ref && t("videoGenerator.longTake.carriesEnd", { name: endImage.name || "" }),
    carried.shape
      ? t("videoGenerator.longTake.carriesShape", { shape: carried.shape })
      : info && t("videoGenerator.longTake.shapeNotOffered", { shape: aspectRatio, shapes: Object.keys(info.canvases || {}).join(", ") }),
    carried.members.length > 0 && t("videoGenerator.longTake.carriesCast", { names: carried.members.map((m) => m.name).join(", ") }),
    carried.castLeftOut > 0 && t("videoGenerator.longTake.castLeftOut", { count: carried.castLeftOut }),
    (carried.loras.video_adapters || []).length > 0 && t("videoGenerator.longTake.carriesLoras", { count: carried.loras.video_adapters.length }),
    carried.lorasLeftOut > 0 && t("videoGenerator.longTake.lorasLeftOut", { count: carried.lorasLeftOut }),
  ].filter(Boolean);

  const start = async () => {
    setBusy(true);
    setError("");
    try {
      const take = await createLongTake({
        brief: brief.trim(),
        durationS: Number(seconds),
        style: (look || "").trim(),
        // Lightning; the backend renders standard steps when its LoRAs are not installed.
        speedProfile: "lightx2v-4",
        keyframeModel: carried.keyframeModel,
        subjectIds: carried.members.map((m) => m.id),
        startImage: startImage?.path || null,
        endImage: endImage?.ref || null,
        aspectRatio: carried.shape,
        size: carried.shape ? carried.size : "",
        loras: carried.loras,
      });
      onClose();
      navigate(`/video-editor?take=${encodeURIComponent(take.id)}`);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} maxWidth="sm" fullWidth data-testid="start-long-take-dialog">
      <DialogTitle>{t("videoGenerator.longTake.title")}</DialogTitle>
      <DialogContent sx={{ display: "flex", flexDirection: "column", gap: 1.5 }}>
        <Typography variant="body2" color="text.secondary">{t("videoGenerator.longTake.intro")}</Typography>
        {error ? <Alert severity="error">{error}</Alert> : null}
        <TextField
          label={t("videoGenerator.longTake.brief")}
          value={brief}
          onChange={(e) => setBrief(e.target.value)}
          multiline
          minRows={3}
          fullWidth
          sx={{ mt: 0.5 }}
        />
        <FormControl size="small" sx={{ width: 180 }}>
          <InputLabel>{t("videoGenerator.longTake.length")}</InputLabel>
          <Select value={lengths.length ? seconds : ""} label={t("videoGenerator.longTake.length")} onChange={(e) => setSeconds(e.target.value)}>
            {lengths.map((row) => (
              <MenuItem key={row.duration_s} value={row.duration_s}>
                {t("videoGenerator.longTake.seconds", { seconds: Number(row.duration_s) })}
              </MenuItem>
            ))}
          </Select>
        </FormControl>
        {lines.length > 0 && (
          <Box>
            <Typography variant="caption" color="text.secondary">{t("videoGenerator.longTake.carries")}</Typography>
            {lines.map((line) => (
              <Typography key={line} variant="body2">{line}</Typography>
            ))}
          </Box>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy} sx={{ textTransform: "none" }}>{t("videoGenerator.longTake.cancel")}</Button>
        <Button variant="contained" disabled={busy || !brief.trim() || !lengths.length} onClick={start} sx={{ textTransform: "none" }}>
          {t("videoGenerator.longTake.start")}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export default StartLongTakeDialog;
