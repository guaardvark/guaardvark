// frontend/src/components/images/PhotoSlot.jsx
// One photo an edit is given beside the picture in the middle (a face, a
// reference, a second person), or the tile that adds one.

import React, { useRef, useState } from "react";
import { Alert, Box, Button, Chip, CircularProgress, IconButton, Paper, Stack, Tooltip, Typography } from "@mui/material";
import { AddPhotoAlternate as AddPhotoIcon, Close as CloseIcon, Face as FaceIcon } from "@mui/icons-material";
import { guardedMediaSrc } from "../../utils/assetGuard";

/** The face a photo's check found, drawn over its thumbnail. */
const FaceBox = ({ photo }) => {
  const face = photo?.faces?.faces?.[0];
  if (!face || !photo.width || !photo.height) return null;
  const [x0, y0, x1, y1] = face.box;
  return (
    <Box
      sx={{
        position: "absolute",
        left: `${(x0 / photo.width) * 100}%`,
        top: `${(y0 / photo.height) * 100}%`,
        width: `${((x1 - x0) / photo.width) * 100}%`,
        height: `${((y1 - y0) / photo.height) * 100}%`,
        border: "2px solid",
        borderColor: "success.main",
        borderRadius: 1,
        pointerEvents: "none",
      }}
    />
  );
};

const FaceStatus = ({ photo, t }) => {
  if (photo.checking) {
    return <Chip size="small" icon={<CircularProgress size={12} />} label={t("imageEdit.faces.checking")} />;
  }
  if (photo.faces) {
    const count = photo.faces.count || 0;
    if (!count) {
      return (
        <Tooltip title={t("imageEdit.faces.noneHelp")}>
          <Chip size="small" color="error" icon={<FaceIcon />} label={t("imageEdit.faces.none")} />
        </Tooltip>
      );
    }
    return (
      <Chip
        size="small"
        color="success"
        icon={<FaceIcon />}
        label={count > 1 ? t("imageEdit.faces.foundMany", { count }) : t("imageEdit.faces.found")}
      />
    );
  }
  if (photo.face_check_error) {
    return (
      <Tooltip title={photo.face_check_error}>
        <Chip size="small" label={t("imageEdit.faces.unavailable")} />
      </Tooltip>
    );
  }
  return null;
};

/** A dashed tile that takes a picture: dropped on it, or chosen with a click, Enter or Space.
 *  `onFile` gets the first one and, where the tile takes several, all of them. */
export const AddPhotoTile = ({ label, uploading, onFile, multiple = false, minHeight = 110, sx, t }) => {
  const inputRef = useRef(null);
  const [dragging, setDragging] = useState(false);
  const takeFiles = (files) => {
    const all = Array.from(files || []);
    if (all.length) onFile(all[0], all);
  };
  return (
    <Paper
      variant="outlined"
      role="button"
      tabIndex={0}
      aria-label={label}
      onClick={() => inputRef.current?.click()}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          inputRef.current?.click();
        }
      }}
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        e.stopPropagation();
        setDragging(false);
        takeFiles(e.dataTransfer.files);
      }}
      sx={{
        p: 1.5,
        minHeight,
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        gap: 1,
        cursor: "pointer",
        borderStyle: "dashed",
        borderColor: dragging ? "primary.main" : "divider",
        textAlign: "center",
        ...sx,
      }}
    >
      {uploading ? <CircularProgress size={28} /> : <AddPhotoIcon color="action" />}
      <Typography variant="body2" sx={{ color: "text.secondary" }}>
        {uploading ? t("imageEdit.photos.uploading") : label}
      </Typography>
      {!uploading && (
        <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.photos.drop")}</Typography>
      )}
      <input
        ref={inputRef}
        type="file"
        accept="image/*"
        multiple={multiple}
        hidden
        onClick={(e) => e.stopPropagation()}
        onChange={(e) => {
          takeFiles(e.target.files);
          e.target.value = "";
        }}
      />
    </Paper>
  );
};

const PhotoSlot = ({ photo, label, uploading, onFile, onRemove, faceCheck, needConsent, onConfirm, confirming, t }) => {
  if (!photo) return <AddPhotoTile label={label} uploading={uploading} onFile={onFile} t={t} />;
  return (
    <Paper variant="outlined" sx={{ p: 1, display: "flex", flexDirection: "column", gap: 1 }}>
      <Box sx={{ position: "relative", mx: "auto", maxWidth: "100%", aspectRatio: `${photo.width} / ${photo.height}`,
        width: `min(100%, calc(200px * ${photo.width / photo.height}))` }}>
        <Box
          component="img"
          src={guardedMediaSrc(photo.url)}
          alt={label}
          sx={{ width: "100%", height: "100%", display: "block", borderRadius: 1 }}
        />
        {faceCheck && <FaceBox photo={photo} />}
        <Tooltip title={t("imageEdit.photos.remove")}>
          <IconButton
            size="small"
            onClick={onRemove}
            aria-label={t("imageEdit.photos.remove")}
            sx={{ position: "absolute", top: 4, right: 4, bgcolor: "rgba(0,0,0,0.55)", color: "white",
              "&:hover": { bgcolor: "rgba(0,0,0,0.75)" } }}
          >
            <CloseIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      </Box>
      {faceCheck && (
        <Stack direction="row" spacing={1} useFlexGap sx={{ alignItems: "center", flexWrap: "wrap" }}>
          <FaceStatus photo={photo} t={t} />
          {photo.consented && <Chip size="small" variant="outlined" label={t("imageEdit.consent.confirmed")} />}
        </Stack>
      )}
      {needConsent && !photo.consented && (
        <Alert severity="info" icon={false} sx={{ py: 0.5 }}>
          <Typography variant="caption" component="p" sx={{ mb: 1 }}>{t("imageEdit.consent.question")}</Typography>
          <Button size="small" variant="outlined" onClick={onConfirm} disabled={confirming}>
            {t("imageEdit.consent.confirm")}
          </Button>
        </Alert>
      )}
    </Paper>
  );
};

export default PhotoSlot;
