// frontend/src/components/images/UpscaleSettings.jsx
// The Image Edit page's Upscale: the size that comes out first, then the same
// choices the Upscaling page has for a picture. A model that is not on this
// machine can be picked too; the run fetches it, and this says so beforehand.

import React from "react";
import {
  Alert, Box, Button, FormControl, FormControlLabel, InputLabel, MenuItem, Select, Slider, Stack, Switch, Typography,
} from "@mui/material";
import { UPSCALE_SCALES } from "../../utils/upscaleSettings";

const Amount = ({ label, value, onChange }) => (
  <Box>
    <Stack direction="row" sx={{ justifyContent: "space-between" }}>
      <Typography variant="body2" sx={{ color: "text.secondary" }}>{label}</Typography>
      <Typography variant="body2">{value.toFixed(1)}</Typography>
    </Stack>
    <Slider value={value} onChange={(_e, v) => onChange(Number(v))} min={0} max={1} step={0.1} size="small" aria-label={label} />
  </Box>
);

const Choice = ({ label, help, checked, disabled, onChange }) => (
  <FormControlLabel
    control={<Switch size="small" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />}
    label={(
      <Stack>
        <Typography variant="body2">{label}</Typography>
        <Typography variant="caption" sx={{ color: "text.secondary" }}>{help}</Typography>
      </Stack>
    )}
  />
);

/**
 * @param {object} photo  the picture in the middle, or null
 * @param {object} caps  capabilities' modes.upscale; null until they are read
 * @param {object} settings  UPSCALE_DEFAULTS' fields, `model` the one that will run
 * @param {object} size  the size that comes out, null when only the model knows
 * @param {boolean} tooLarge  that size is more than the upscaler holds, so it is not promised
 * @param {string} problem  why this picture cannot be upscaled with these settings
 * @param {boolean} already  the picture is an upscaled one, so that is no fault of the person's
 * @param {boolean} starting  the service is being switched on
 */
const UpscaleSettings = ({ photo, caps, settings, onChange, size, tooLarge, problem, already, starting, onStart, t }) => {
  if (!caps) return null;
  const { models, face_enhance: face, service } = caps;
  const model = models.find((m) => m.name === settings.model);
  const fetched = [
    model && !model.installed && { name: model.name, size: model.size_mb },
    settings.faceEnhance && !face.installed && face.size_mb > 0 && { name: face.name, size: face.size_mb },
  ].filter(Boolean);
  const off = !service.running && !service.starts_on_job;
  return (
    <>
      {photo && (
        <Box>
          {!tooLarge && (
            <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
              {size ? t("imageEdit.upscale.newSize", size) : t("imageEdit.upscale.modelsOwn")}
            </Typography>
          )}
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {t("imageEdit.upscale.from", { width: photo.full_width, height: photo.full_height })}
          </Typography>
        </Box>
      )}
      {problem && <Alert severity={already ? "info" : "warning"}>{problem}</Alert>}
      {off && (
        <Alert severity="warning" action={(
          <Button color="inherit" size="small" onClick={onStart} disabled={starting} sx={{ whiteSpace: "nowrap" }}>
            {t(starting ? "upscaling.service.starting" : "upscaling.service.startNow")}
          </Button>
        )}>
          {t(service.why_not === "switched_off" ? "upscaling.service.switchedOff" : "upscaling.service.stopped")}
        </Alert>
      )}
      <FormControl fullWidth size="small">
        <InputLabel id="upscale-scale" shrink>{t("upscaling.settings.outputScale")}</InputLabel>
        <Select labelId="upscale-scale" displayEmpty notched value={settings.scale} label={t("upscaling.settings.outputScale")}
          onChange={(e) => onChange({ scale: e.target.value })}>
          <MenuItem value="">
            {t("upscaling.settings.modelDefaultScale")}{model?.scale ? ` (${model.scale}x)` : ""}
          </MenuItem>
          {UPSCALE_SCALES.map((scale) => <MenuItem key={scale} value={scale}>{scale}x</MenuItem>)}
        </Select>
      </FormControl>
      <FormControl fullWidth size="small">
        <InputLabel id="upscale-model">{t("upscaling.settings.model")}</InputLabel>
        <Select labelId="upscale-model" value={model ? model.name : ""} label={t("upscaling.settings.model")} onChange={(e) => onChange({ model: e.target.value })}>
          {models.map((m) => (
            <MenuItem key={m.name} value={m.name} disabled={Boolean(m.commercial_blocked)}>
              {m.name}{m.scale ? ` (${m.scale}x)` : ""}
              {m.commercial_blocked ? ` (${t("models.shared.notCommercial")})`
                : m.installed ? "" : ` · ${t("imageEdit.upscale.toDownload", { size: m.size_mb })}`}
            </MenuItem>
          ))}
        </Select>
      </FormControl>
      <Choice label={t("upscaling.settings.twoPass")} help={t("upscaling.settings.twoPassHelp")}
        checked={settings.twoPass} onChange={(twoPass) => onChange({ twoPass })} />
      <Choice label={t("upscaling.settings.faceEnhance")}
        help={t(face.commercial_blocked ? "models.shared.notCommercial" : "upscaling.settings.faceEnhanceHelp")}
        disabled={Boolean(face.commercial_blocked)}
        checked={settings.faceEnhance} onChange={(faceEnhance) => onChange({ faceEnhance })} />
      <Amount label={t("upscaling.settings.sharpening")} value={settings.sharpen} onChange={(sharpen) => onChange({ sharpen })} />
      <Amount label={t("upscaling.settings.denoise")} value={settings.denoise} onChange={(denoise) => onChange({ denoise })} />
      {!off && (fetched.length > 0 || (settings.faceEnhance && face.supported === false)) && (
        <Alert severity="info">
          {fetched.map((f) => t("imageEdit.upscale.fetchedFirst", f)).join(" ")}
          {settings.faceEnhance && face.supported === false ? ` ${t("imageEdit.upscale.packagesFirst")}` : ""}
        </Alert>
      )}
      {!off && !service.running && (
        <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.upscale.startsFirst")}</Typography>
      )}
    </>
  );
};

export default UpscaleSettings;
