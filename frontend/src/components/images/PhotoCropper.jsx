// frontend/src/components/images/PhotoCropper.jsx
// The Image Edit page's crop: the photo with the area to keep drawn on it, and
// the shape and exact size beside it. The area is held in the full-size photo's
// own pixels, which is what /image-edit/crop cuts; the picture shown is the
// scaled copy.

import React, { useEffect, useState } from "react";
import { Box, Chip, IconButton, Stack, TextField, Tooltip, Typography } from "@mui/material";
import { Close as CloseIcon } from "@mui/icons-material";
import { ReactCrop } from "react-image-crop";
import "react-image-crop/dist/ReactCrop.css";
import { guardedMediaSrc } from "../../utils/assetGuard";
import { CROP_SHAPES, cropFromPercent, cropRatio, cropToPercent, sizeCrop } from "../../utils/imageEditOps";

const NAMED_SHAPES = ["free", "original"];

const PhotoCropper = ({ photo, rect, shape, minSide, onChange, onRemove, t }) => {
  const { full_width: width, full_height: height } = photo;
  const ratio = cropRatio(shape, width, height);
  const handle = (...sides) => t("imageEdit.crop.handle", {
    side: sides.map((side) => t(`imageEdit.settings.${side}`)).join(" "),
  });
  return (
    <Box sx={{ display: "flex", flexDirection: "column", gap: 0.5 }}>
      <Stack direction="row" sx={{ alignItems: "center", justifyContent: "space-between" }}>
        <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.crop.help")}</Typography>
        <Tooltip title={t("imageEdit.photos.remove")}>
          <IconButton size="small" onClick={onRemove} aria-label={t("imageEdit.photos.remove")}>
            <CloseIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      </Stack>
      <Box sx={{ display: "flex", justifyContent: "center" }}>
        <ReactCrop
          crop={cropToPercent(rect, width, height)}
          aspect={ratio}
          keepSelection
          ruleOfThirds
          onChange={(_pixels, percent) => {
            // A press that has not moved yet draws an area with no size.
            if (percent.width > 0 && percent.height > 0) onChange(cropFromPercent(percent, width, height, { ratio, minSide }));
          }}
          style={{ maxHeight: "52vh" }}
          ariaLabels={{
            cropArea: t("imageEdit.crop.area"),
            nwDragHandle: handle("top", "left"),
            nDragHandle: handle("top"),
            neDragHandle: handle("top", "right"),
            eDragHandle: handle("right"),
            seDragHandle: handle("bottom", "right"),
            sDragHandle: handle("bottom"),
            swDragHandle: handle("bottom", "left"),
            wDragHandle: handle("left"),
          }}
        >
          <img src={guardedMediaSrc(photo.url)} alt="" draggable={false} />
        </ReactCrop>
      </Box>
    </Box>
  );
};

/** A number of pixels, taken when Enter is pressed or the field is left. */
const PixelField = ({ label, value, disabled, onCommit }) => {
  const [draft, setDraft] = useState(String(value));
  useEffect(() => setDraft(String(value)), [value]);
  const commit = () => {
    const pixels = Math.round(Number(draft));
    if (pixels > 0 && pixels !== value) onCommit(pixels);
    // A size the photo cannot give leaves the crop as it is, so the field goes back to it.
    setDraft(String(value));
  };
  return (
    <TextField
      size="small"
      type="number"
      label={label}
      value={draft}
      disabled={disabled}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => e.key === "Enter" && commit()}
      sx={{ width: 130 }}
      slotProps={{ htmlInput: { min: 1, step: 1 } }}
    />
  );
};

export const CropSettings = ({ photo, rect, shape, minSide, onShape, onChange, t }) => {
  const size = rect ? { width: photo.full_width, height: photo.full_height } : null;
  const setSide = (side) => (pixels) => onChange(sizeCrop(rect, side, pixels, size.width, size.height, {
    ratio: cropRatio(shape, size.width, size.height), minSide,
  }));
  return (
    <>
      <Typography variant="subtitle2">{t("imageEdit.crop.shape")}</Typography>
      <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
        {Object.keys(CROP_SHAPES).map((key) => (
          <Chip key={key} size="small" onClick={() => onShape(key)} aria-pressed={key === shape}
            variant={key === shape ? "filled" : "outlined"} color={key === shape ? "primary" : "default"}
            label={NAMED_SHAPES.includes(key) ? t(`imageEdit.crop.shapes.${key}`) : key} />
        ))}
      </Stack>
      <Typography variant="subtitle2">{t("imageEdit.crop.size")}</Typography>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
        <PixelField label={t("imageEdit.crop.width")} value={rect?.width ?? ""} disabled={!rect} onCommit={setSide("width")} />
        <Typography variant="body2" sx={{ color: "text.secondary" }}>×</Typography>
        <PixelField label={t("imageEdit.crop.height")} value={rect?.height ?? ""} disabled={!rect} onCommit={setSide("height")} />
      </Stack>
      {size && (
        <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.crop.fromFull", size)}</Typography>
      )}
    </>
  );
};

export default PhotoCropper;
