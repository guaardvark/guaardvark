// frontend/src/components/images/ExpandSettings.jsx
// How far the Image Edit page's Expand goes past each side, in pixels or in
// percent of the photo, and the size the picture ends at. The numbers come from
// expandPlan, which follows the rule the server renders with.

import React from "react";
import { Box, Chip, Stack, TextField, ToggleButton, ToggleButtonGroup, Tooltip, Typography } from "@mui/material";
import { guardedMediaSrc } from "../../utils/assetGuard";
import { fitSides } from "../../utils/imageEditOps";

const SIDES = ["left", "right", "top", "bottom"];
const PRESETS = {
  px: {
    presetAll: { left: 256, right: 256, top: 256, bottom: 256 },
    presetWider: { left: 384, right: 384, top: 0, bottom: 0 },
    presetTaller: { left: 0, right: 0, top: 384, bottom: 384 },
  },
  percent: {
    presetAll: { left: 25, right: 25, top: 25, bottom: 25 },
    presetWider: { left: 25, right: 25, top: 0, bottom: 0 },
    presetTaller: { left: 0, right: 0, top: 25, bottom: 25 },
  },
};
const PREVIEW_SIDE = 180;

/** The photo where it will sit on the larger canvas. */
const CanvasPreview = ({ photo, plan }) => {
  const scale = PREVIEW_SIDE / Math.max(plan.width, plan.height);
  return (
    <Box sx={{ position: "relative", width: plan.width * scale, height: plan.height * scale, flexShrink: 0,
      border: "1px dashed", borderColor: "text.secondary", bgcolor: "action.hover" }}>
      <Box component="img" src={guardedMediaSrc(photo.url)} alt="" sx={{ position: "absolute", display: "block",
        left: plan.added.left * scale, top: plan.added.top * scale, width: photo.width * scale, height: photo.height * scale }} />
    </Box>
  );
};

const ExpandSettings = ({ photo, unit, onUnit, sides, onSides, plan, problem, limits, t }) => {
  const suffix = unit === "percent" ? "%" : "px";
  const same = SIDES.every((side) => String(sides[side]) === String(sides.left)) ? sides.left : "";
  const field = (key, label, value, onValue) => (
    <TextField
      key={key}
      size="small"
      type="number"
      label={label}
      value={value}
      onChange={(e) => onValue(e.target.value)}
      sx={{ width: 118 }}
      slotProps={{
        htmlInput: { min: 0, step: unit === "percent" ? 5 : 8 },
        input: { endAdornment: <Typography variant="caption" sx={{ color: "text.secondary" }}>{suffix}</Typography> },
      }}
    />
  );
  return (
    <>
      <Stack direction="row" spacing={1.5} useFlexGap sx={{ alignItems: "center", flexWrap: "wrap" }}>
        <Typography variant="body2">{t("imageEdit.settings.sides")}</Typography>
        <ToggleButtonGroup exclusive size="small" value={unit} onChange={(_e, value) => value && onUnit(value)}>
          <ToggleButton value="px" sx={{ textTransform: "none", py: 0.25 }}>{t("imageEdit.settings.unitPixels")}</ToggleButton>
          <ToggleButton value="percent" sx={{ textTransform: "none", py: 0.25 }}>{t("imageEdit.settings.unitPercent")}</ToggleButton>
        </ToggleButtonGroup>
      </Stack>
      <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
        {Object.entries(PRESETS[unit]).map(([key, preset]) => {
          const fitted = photo?.width ? fitSides(photo, unit, preset, limits) : preset;
          return (
            <Tooltip key={key} title={fitted ? "" : t("imageEdit.settings.presetNoRoom")}>
              <span>
                <Chip size="small" variant="outlined" label={t(`imageEdit.settings.${key}`)} disabled={!fitted}
                  onClick={() => onSides(fitted)} />
              </span>
            </Tooltip>
          );
        })}
      </Stack>
      <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
        {field("all", t("imageEdit.settings.everySide"), same,
          (value) => onSides(Object.fromEntries(SIDES.map((side) => [side, value]))))}
        {SIDES.map((side) => field(side, t(`imageEdit.settings.${side}`), sides[side],
          (value) => onSides({ ...sides, [side]: value })))}
      </Stack>
      {unit === "percent" && (
        <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.settings.percentHelp")}</Typography>
      )}
      {plan && limits.addsCanvas && (
        <Stack direction="row" spacing={2} sx={{ alignItems: "center" }}>
          <CanvasPreview photo={photo} plan={plan} />
          <Box>
            <Typography variant="body2" sx={{ color: plan.problem ? "error.main" : "text.primary" }}>
              {t("imageEdit.settings.newSize", { width: plan.width, height: plan.height })}
            </Typography>
            <Typography variant="caption" sx={{ color: "text.secondary", display: "block" }}>
              {t(photo.full_width > photo.width ? "imageEdit.settings.photoSizeScaled" : "imageEdit.settings.photoSize", { width: photo.width, height: photo.height })}
            </Typography>
          </Box>
        </Stack>
      )}
      {problem && <Typography variant="body2" sx={{ color: "error.main" }}>{problem}</Typography>}
    </>
  );
};

export default ExpandSettings;
