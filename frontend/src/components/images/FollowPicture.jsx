// The Image page's "Follow a picture": a picture whose pose, depth or outline
// the render keeps, with the guide made from it shown before anything renders.

import React, { useEffect, useRef, useState } from "react";
import { Box, Button, CircularProgress, IconButton, Slider, ToggleButton, ToggleButtonGroup, Tooltip, Typography } from "@mui/material";
import { AccessibilityNew as PoseIcon, Close as CloseIcon, InfoOutlined } from "@mui/icons-material";
import { makePictureGuide, uploadPhoto } from "../../api/imageEditService";
import { guardedMediaSrc } from "../../utils/assetGuard";
import { formatUiError } from "../../utils/uiError";
import { Hint } from "../settings/ui";
import { useUiTranslation } from "../../i18n";
import { AddPhotoTile } from "./PhotoSlot";

const KIND_LABELS = {
  pose: "imagesBatch.follow.kinds.pose",
  depth: "imagesBatch.follow.kinds.depth",
  outline: "imagesBatch.follow.kinds.outline",
};
const KIND_HELP = {
  pose: "imagesBatch.follow.help.pose",
  depth: "imagesBatch.follow.help.depth",
  outline: "imagesBatch.follow.help.outline",
};

const Preview = ({ url, label, busy }) => (
  <Box sx={{ width: 112, flexShrink: 0 }}>
    <Box sx={{ height: 112, display: "flex", alignItems: "center", justifyContent: "center", bgcolor: "action.hover", borderRadius: 1, overflow: "hidden" }}>
      {busy && <CircularProgress size={22} />}
      {!busy && url && <Box component="img" src={guardedMediaSrc(url)} alt={label} sx={{ maxWidth: "100%", maxHeight: "100%", display: "block" }} />}
    </Box>
    <Typography variant="caption" sx={{ color: "text.secondary", display: "block", textAlign: "center" }}>{label}</Typography>
  </Box>
);

/**
 * `value` is null or { image, width, height, kind, strength }; `kinds` is what
 * the server offers, { kind: { strength, min, max } }. `installed` says whether
 * the pack that makes guides is here, and `wrongModel` whether the model picked
 * cannot follow one (`onUseModel` switches to the one that can).
 */
export default function FollowPicture({ value, onChange, onAdded, kinds, installed, wrongModel, wrongCast, onUseModel, onMatchShape }) {
  const { t } = useUiTranslation();
  const [open, setOpen] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [guide, setGuide] = useState({ url: null, busy: false, error: "" });
  const askRef = useRef(0);
  const image = value?.image;
  const kind = value?.kind;

  useEffect(() => {
    const ask = ++askRef.current;
    if (!image || !installed) {
      setGuide({ url: null, busy: false, error: "" });
      return;
    }
    setGuide({ url: null, busy: true, error: "" });
    makePictureGuide(image, kind)
      .then((res) => askRef.current === ask && setGuide({ url: (res.data || res).url, busy: false, error: "" }))
      .catch((e) => askRef.current === ask && setGuide({ url: null, busy: false, error: formatUiError(e) }));
  }, [image, kind, installed]);

  const addPicture = async (file) => {
    setUploading(true);
    setGuide((g) => ({ ...g, error: "" }));
    try {
      const res = await uploadPhoto(file);
      const photo = res.data || res;
      const first = kinds.pose ? "pose" : Object.keys(kinds)[0];
      onChange({ image: photo.url, width: photo.width, height: photo.height, kind: first, strength: kinds[first].strength });
      onAdded?.();
    } catch (e) {
      setGuide({ url: null, busy: false, error: formatUiError(e) });
    } finally {
      setUploading(false);
    }
  };

  if (!value && !open) {
    return (
      <Box>
        <Button size="small" startIcon={<PoseIcon />} onClick={() => setOpen(true)} sx={{ textTransform: "none" }}>
          {t("imagesBatch.follow.title")}
        </Button>
      </Box>
    );
  }

  const spec = kinds[kind];
  const close = () => {
    onChange(null);
    setOpen(false);
  };
  return (
    <Box sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 1, display: "flex", flexDirection: "column", gap: 1, flexShrink: 0 }}>
      <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
        <Typography variant="body2" sx={{ fontWeight: 600 }}>{t("imagesBatch.follow.title")}</Typography>
        <Tooltip arrow title={t("imagesBatch.follow.about")}>
          <InfoOutlined fontSize="small" sx={{ color: "text.secondary" }} />
        </Tooltip>
        <Box sx={{ flex: 1 }} />
        <Tooltip title={t("imagesBatch.follow.remove")}>
          <IconButton size="small" onClick={close} aria-label={t("imagesBatch.follow.remove")}>
            <CloseIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      </Box>
      {!value && <AddPhotoTile label={t("imagesBatch.follow.add")} uploading={uploading} onFile={addPicture} minHeight={84} t={t} />}
      {value && (
        <Box sx={{ display: "flex", gap: 1.5, flexWrap: "wrap" }}>
          <Preview url={image} label={t("imagesBatch.follow.picture")} />
          <Preview url={guide.url} busy={guide.busy} label={t("imagesBatch.follow.guide")} />
          <Box sx={{ flex: 1, minWidth: 180, display: "flex", flexDirection: "column", gap: 0.75 }}>
            <ToggleButtonGroup
              size="small"
              exclusive
              fullWidth
              value={kind}
              onChange={(_, next) => next && onChange({ ...value, kind: next, strength: kinds[next].strength })}
              aria-label={t("imagesBatch.follow.what")}
              sx={{ "& .MuiToggleButton-root": { textTransform: "none", py: 0.4, lineHeight: 1.2 } }}
            >
              {Object.keys(kinds).filter((k) => KIND_LABELS[k]).map((k) => (
                <ToggleButton key={k} value={k}>{t(KIND_LABELS[k])}</ToggleButton>
              ))}
            </ToggleButtonGroup>
            <Typography variant="caption" sx={{ color: "text.secondary" }}>{t(KIND_HELP[kind])}</Typography>
            <Box sx={{ display: "flex", alignItems: "center", gap: 1.5, px: 0.5 }}>
              <Typography variant="caption" sx={{ color: "text.secondary", whiteSpace: "nowrap" }}>{t("imagesBatch.follow.strength")}</Typography>
              <Slider
                size="small"
                min={spec?.min}
                max={spec?.max}
                step={0.05}
                value={value.strength}
                onChange={(_, v) => onChange({ ...value, strength: Math.round(v * 100) / 100 })}
                valueLabelDisplay="auto"
                aria-label={t("imagesBatch.follow.strength")}
              />
            </Box>
            {onMatchShape && value.width > 0 && value.height > 0 && (
              <Button size="small" onClick={() => onMatchShape(value)} sx={{ textTransform: "none", alignSelf: "flex-start" }}>
                {t("imagesBatch.follow.matchShape")}
              </Button>
            )}
          </Box>
        </Box>
      )}
      {guide.error && <Typography variant="body2" sx={{ color: "warning.main" }}>{guide.error}</Typography>}
      {value && wrongCast && <Typography variant="body2" sx={{ color: "warning.main" }}>{t("imagesBatch.follow.wrongCast")}</Typography>}
      {value && wrongModel && (
        <Box sx={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 1 }}>
          <Hint>{t("imagesBatch.follow.wrongModel")}</Hint>
          <Button size="small" onClick={onUseModel} sx={{ textTransform: "none", whiteSpace: "nowrap" }}>{t("imagesBatch.follow.useModel")}</Button>
        </Box>
      )}
    </Box>
  );
}
