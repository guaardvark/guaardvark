// frontend/src/components/images/ImageStage.jsx
// The picture in the middle of the Image Edit page, as large as its card, with
// what the tool in use draws on it: the crop's handles, the canvas an expand
// adds, the painted area, the faces of a scene to choose from.

import React, { useCallback, useLayoutEffect, useRef, useState } from "react";
import { Box, Typography } from "@mui/material";
import { guardedMediaSrc } from "../../utils/assetGuard";
import { AddPhotoTile } from "./PhotoSlot";
import PhotoCropper from "./PhotoCropper";

/** Shown behind a picture so its transparent areas read as transparent. */
const CHECKERBOARD = {
  backgroundImage: "repeating-conic-gradient(rgba(128,128,128,0.35) 0% 25%, transparent 0% 50%)",
  backgroundSize: "16px 16px",
};

/** The largest size of `ratio` (width over height) inside the element the ref is on. */
const useFit = (ratio) => {
  const observer = useRef(null);
  const [room, setRoom] = useState(null);
  const ref = useCallback((el) => {
    observer.current?.disconnect();
    if (!el) return;
    const measure = () => setRoom({ width: el.clientWidth, height: el.clientHeight });
    measure();
    observer.current = new ResizeObserver(measure);
    observer.current.observe(el);
  }, []);
  useLayoutEffect(() => () => observer.current?.disconnect(), []);
  if (!room || !ratio) return [ref, null];
  const width = Math.max(1, Math.floor(Math.min(room.width, room.height * ratio)));
  return [ref, { width, height: Math.max(1, Math.round(width / ratio)) }];
};

const fill = { width: "100%", height: "100%", display: "block" };

/** The scene with its faces numbered; choosing a face gives it to the person being placed. */
const SceneFaces = ({ scene, assign, onPick, t }) => scene.faces.map((face, i) => {
  const [x0, y0, x1, y1] = face.box;
  const who = assign.person1 === i ? "you" : assign.person2 === i ? "second" : null;
  const color = who === "you" ? "success.main" : who === "second" ? "info.main" : "warning.main";
  return (
    <Box
      key={face.box.join(",")}
      role="button"
      tabIndex={0}
      aria-label={t("imageEdit.scene.faceNumber", { number: i + 1 })}
      aria-pressed={Boolean(who)}
      onClick={() => onPick(i)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onPick(i);
        }
      }}
      sx={{
        position: "absolute",
        left: `${(x0 / scene.width) * 100}%`,
        top: `${(y0 / scene.height) * 100}%`,
        width: `${((x1 - x0) / scene.width) * 100}%`,
        height: `${((y1 - y0) / scene.height) * 100}%`,
        border: "2px solid",
        borderColor: color,
        borderRadius: 1,
        cursor: "pointer",
        "&:hover": { bgcolor: "rgba(255,255,255,0.15)" },
      }}
    >
      <Box sx={{ position: "absolute", bottom: "100%", left: -2, mb: 0.25, px: 0.5, bgcolor: color,
        color: "common.black", fontSize: 12, fontWeight: 600, borderRadius: 0.5, whiteSpace: "nowrap" }}>
        {i + 1}{who ? ` · ${t(`imageEdit.scene.${who}`)}` : ""}
      </Box>
    </Box>
  );
});

/**
 * @param {object} photo  the picture in the middle; null for none yet
 * @param {object} scene  a scene whose faces are being chosen, shown in the picture's place
 * @param {object} crop  { rect, shape, minSide, onChange } while the crop tool is in use
 * @param {object} plan  what an expand adds (expandPlan), to draw the new canvas
 * @param {string} overlay  strokes of a painted area, tinted over the picture
 * @param {string[]} before  the pictures it was made from, shown beside it to compare
 * @param {boolean} several  several pictures may be dropped or chosen at once
 * @param {string} beforeLabel  what those are called, when they are not the person's photos
 */
const ImageStage = ({
  photo, scene, assign, onPickFace, crop, plan, overlay, before, beforeLabel, transparent, uploading, addLabel, several, onFile, onOpen, t,
}) => {
  const shown = scene || photo;
  const outlined = !scene && plan ? plan : null;
  const ratio = shown?.width && shown?.height
    ? (outlined ? outlined.width / outlined.height : shown.width / shown.height) : null;
  const [room, fit] = useFit(ratio);

  if (!shown) {
    return <AddPhotoTile label={addLabel} uploading={uploading} multiple={several} onFile={onFile} minHeight={0} sx={{ flex: 1 }} t={t} />;
  }
  const src = guardedMediaSrc(shown.url);
  let picture = null;
  if (fit) {
    if (crop && !scene) {
      picture = <PhotoCropper photo={photo} {...crop} fit={fit} t={t} />;
    } else if (outlined) {
      const k = fit.width / outlined.width;
      picture = (
        <Box sx={{ position: "relative", ...fit, outline: "2px dashed", outlineColor: outlined.problem ? "error.main" : "text.secondary",
          outlineOffset: "-2px", bgcolor: "action.hover" }}>
          <Box component="img" src={src} alt="" sx={{ position: "absolute", display: "block", left: outlined.added.left * k,
            top: outlined.added.top * k, width: photo.width * k, height: photo.height * k }} />
        </Box>
      );
    } else {
      picture = (
        <Box sx={{ position: "relative", ...fit, ...(transparent ? CHECKERBOARD : {}) }}>
          <Box component="img" src={src} alt="" onClick={scene ? undefined : onOpen} sx={{ ...fill, cursor: scene ? "default" : "zoom-in" }} />
          {overlay && !scene && (
            <Box component="img" src={overlay} alt="" sx={{ ...fill, position: "absolute", inset: 0, opacity: 0.55, pointerEvents: "none" }} />
          )}
          {scene && <SceneFaces scene={scene} assign={assign} onPick={onPickFace} t={t} />}
        </Box>
      );
    }
  }
  return (
    <Box sx={{ flex: 1, minHeight: 0, minWidth: 0, display: "flex", gap: 1 }}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        const files = Array.from(e.dataTransfer.files || []);
        if (files.length) onFile(files[0], files);
      }}>
      {before?.length > 0 && !scene && (
        <Box sx={{ flex: 1, minWidth: 0, minHeight: 0, display: "flex", flexDirection: "column", gap: 0.5 }}>
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {beforeLabel || (before.length > 1 ? t("imageEdit.result.beforeMany") : t("imageEdit.result.before"))}
          </Typography>
          {before.map((url) => (
            <Box key={url} component="img" src={guardedMediaSrc(url)} alt={beforeLabel || t("imageEdit.result.before")}
              sx={{ flex: 1, minHeight: 0, width: "100%", objectFit: "contain", display: "block" }} />
          ))}
        </Box>
      )}
      <Box sx={{ flex: 1, minWidth: 0, minHeight: 0, display: "flex", flexDirection: "column", gap: 0.5 }}>
        {before?.length > 0 && !scene && (
          <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageEdit.result.after")}</Typography>
        )}
        <Box ref={room} sx={{ flex: 1, minHeight: 0, minWidth: 0, display: "flex", alignItems: "center", justifyContent: "center", overflow: "hidden" }}>
          {picture}
        </Box>
      </Box>
    </Box>
  );
};

export default ImageStage;
