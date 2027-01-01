// The finished video in the preview's place, right after it was made: it plays,
// says what it is called in the library, and can be downloaded from here. The
// timeline's own picture is a button away, and comes back by itself when the
// timeline is played or changed.
import React from "react";
import { Box, Button, Typography } from "@mui/material";
import CheckCircleIcon from "@mui/icons-material/CheckCircle";
import { libraryFileUrl } from "../../api/cutService";
import { useUiTranslation } from "../../i18n";

const FinishedVideo = ({ doc, videoRef, onBack, onShowInLibrary }) => {
  const { t } = useUiTranslation();
  const url = libraryFileUrl(doc.id);
  return (
    <Box data-testid="finished-video" data-space-video sx={{ height: "100%", display: "flex", flexDirection: "column", p: 1, boxSizing: "border-box", gap: 0.75 }}>
      <Box sx={{ display: "flex", alignItems: "center", gap: 0.75, flexShrink: 0 }}>
        <CheckCircleIcon fontSize="small" color="success" />
        <Typography variant="subtitle2" sx={{ flex: 1, minWidth: 0 }}>{t("videoEditor.timeline.finished")}</Typography>
        <Button size="small" onClick={onBack} sx={{ textTransform: "none" }}>{t("videoEditor.timeline.backToTimeline")}</Button>
      </Box>
      <Box sx={{ flex: "1 1 0", minHeight: 140, bgcolor: "#000", borderRadius: 1, overflow: "hidden" }}>
        <video ref={videoRef} src={url} controls autoPlay playsInline style={{ width: "100%", height: "100%", objectFit: "contain", display: "block" }} />
      </Box>
      <Box sx={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 0.75, flexShrink: 0, "& .MuiButton-root": { textTransform: "none" } }}>
        <Typography variant="caption" noWrap title={doc.filename} sx={{ flex: 1, minWidth: 120 }}>{t("videoEditor.tools.cut.inLibrary", { name: doc.filename })}</Typography>
        <Button size="small" onClick={onShowInLibrary}>{t("videoEditor.timeline.showInLibrary")}</Button>
        <Button size="small" variant="contained" component="a" href={url} download={doc.filename}>{t("videoEditor.tools.cut.download")}</Button>
      </Box>
    </Box>
  );
};

export default FinishedVideo;
