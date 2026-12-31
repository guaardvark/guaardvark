// The Tracks card on the Audio Studio board: what was made here before, newest
// first, for the tab in use (voice lines, songs or sounds). Picking a track puts
// it in the Studio Monitor; Adjust fills the tab with what it was made with.
// The list is the library's audio documents (the Video Editor's audio rail
// reads the same route), so a track deleted in Files is gone here too.
import React, { useCallback, useEffect, useState } from "react";
import PropTypes from "prop-types";
import { Alert, Box, Button, CircularProgress, List, ListItem, ListItemButton, ListItemText, Tooltip, Typography } from "@mui/material";
import { listAudioDocuments } from "../../api/videoOverlayService";
import { fullDateTime, relativeAge } from "../../utils/relativeAge";
import { useUiTranslation } from "../../i18n";

const TAB_KIND = ["voice", "music", "fx"];

/** Which Audio Studio tab made this document, from its stored metadata; null for audio not made here. */
export const trackKind = (meta) => {
  const backend = String(meta?.backend || "");
  if (backend.startsWith("stable_audio")) return "fx";
  if (backend.startsWith("ace_step") || meta?.source === "music_generation") return "music";
  return backend ? "voice" : null;
};

const HEX_NAME = /^[0-9a-f]{24,}$/i;

/** A name a person can read: the title, else a file name that is not a random id, else the start of what was asked for. */
export const trackName = (doc) => {
  const meta = doc.metadata || {};
  if (meta.title) return meta.title;
  const stem = String(doc.filename || "").replace(/\.[^.]+$/, "");
  if (stem && !HEX_NAME.test(stem)) return stem;
  const asked = String(meta.text || meta.prompt || meta.style_prompt || meta.caption || "").replace(/\[[^\]]*\]/g, "").trim();
  return asked.length > 70 ? `${asked.slice(0, 70).trimEnd()}…` : asked || stem;
};

const trackSeconds = (meta) => Number(meta?.duration_s || meta?.requested_duration_s || 0);

const clock = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, "0")}`;

const AudioTracks = ({ tab, refreshKey, currentId, onOpen, onAdjust }) => {
  const { t } = useUiTranslation();
  const [docs, setDocs] = useState(null);
  const [error, setError] = useState("");
  const kind = TAB_KIND[tab] || "music";

  const load = useCallback(() => {
    setError("");
    return listAudioDocuments()
      .then((rows) => setDocs(rows || []))
      .catch((err) => setError(err.message || t("audio.tracks.loadFailed")));
  }, [t]);

  useEffect(() => { load(); }, [load, refreshKey]);

  if (error) {
    return (
      <Alert severity="error" action={<Button size="small" onClick={load}>{t("audio.tracks.retry")}</Button>}>
        {t("audio.tracks.loadFailedReason", { reason: error })}
      </Alert>
    );
  }
  if (docs === null) {
    return <Box sx={{ display: "flex", justifyContent: "center", p: 2 }}><CircularProgress size={24} aria-label={t("audio.tracks.loading")} /></Box>;
  }
  const rows = docs.filter((d) => trackKind(d.metadata) === kind);
  if (!rows.length) {
    return <Typography variant="body2" sx={{ color: "text.secondary", p: 1 }}>{t(`audio.tracks.empty.${kind}`)}</Typography>;
  }
  return (
    <List dense disablePadding>
      {rows.map((doc) => {
        const seconds = trackSeconds(doc.metadata);
        const when = relativeAge(doc.uploaded_at);
        return (
          <ListItem
            key={doc.id}
            disablePadding
            secondaryAction={kind !== "voice" && onAdjust ? (
              <Tooltip describeChild title={t("audio.tracks.adjustHelp")}>
                <Button size="small" onClick={() => onAdjust(doc)}>{t("audio.tracks.adjust")}</Button>
              </Tooltip>
            ) : null}
          >
            <ListItemButton selected={doc.id === currentId} onClick={() => onOpen(doc)} sx={{ borderRadius: 1, pr: kind !== "voice" ? 10 : 2 }}>
              <ListItemText
                primary={trackName(doc)}
                primaryTypographyProps={{ noWrap: true }}
                secondary={
                  <Tooltip title={fullDateTime(doc.uploaded_at)}>
                    <span>{seconds ? t("audio.tracks.ageAndLength", { age: when, length: clock(seconds) }) : when}</span>
                  </Tooltip>
                }
              />
            </ListItemButton>
          </ListItem>
        );
      })}
    </List>
  );
};

AudioTracks.propTypes = {
  tab: PropTypes.number.isRequired,
  refreshKey: PropTypes.oneOfType([PropTypes.number, PropTypes.string]),
  currentId: PropTypes.number,
  onOpen: PropTypes.func.isRequired,
  onAdjust: PropTypes.func,
};

export default AudioTracks;
