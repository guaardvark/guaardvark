// The song under a clip-by-clip take, on one line above its clip row: its
// name and length, the point in the song the take starts at, and Replace and
// Remove; "Add a song" when there is none. Every call answers with the take
// and goes through `run` (the page's apply), which shows it or the error.
// A song or video file dropped on the page arrives as `dropped`.
// SongStrip, under the row, draws the song as one bar with the part each clip
// covers marked on it, the singing clips in the accent color.
import React, { useEffect, useState } from "react";
import {
  Box, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, MenuItem, TextField,
  Tooltip, Typography,
} from "@mui/material";
import SongPreview from "./SongPreview";
import MusicNoteIcon from "@mui/icons-material/MusicNote";
import { useUiTranslation } from "../../i18n";
import MediaPickerDialog from "../common/MediaPickerDialog";
import { removeLongTakeSong, setLongTakeSong } from "../../api/longTakeService";
import { parseSongTime, songTime } from "./clips";

// An offset as it is typed back: m:ss, with tenths when it has them.
const offsetText = (seconds) => {
  const s = Math.max(0, Number(seconds) || 0);
  const whole = Math.floor(s);
  const tenths = Math.round((s - whole) * 10);
  if (tenths === 10) return songTime(whole + 1);
  return tenths ? `${songTime(whole)}.${tenths}` : songTime(whole);
};

export const TakeSong = ({ take, locked, running, run, onAddVideo, onDraft, dropped, onDroppedTaken }) => {
  const { t } = useUiTranslation();
  const song = take?.song || null;
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pendingSong, setPendingSong] = useState(null);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [offsetDraft, setOffsetDraft] = useState(offsetText(song?.offset_s));
  const [offsetError, setOffsetError] = useState("");
  // A finished video being brought in as a clip: picking it, then where it goes.
  const [videoPicker, setVideoPicker] = useState(false);
  const [video, setVideo] = useState(null);
  const clipCount = (take?.plan?.keyframes || []).length;

  useEffect(() => {
    setOffsetDraft(offsetText(song?.offset_s));
    setOffsetError("");
  }, [song?.offset_s, song?.name]);

  const disabled = locked || !take?.id;
  const why = running ? t("longTake.song.busy") : "";

  const pick = (docs) => {
    const doc = docs?.[0];
    if (!doc) return;
    if (!song) {
      // Adding a song for the first time: ask whether all clips should sing or none yet.
      setPendingSong(doc);
      return;
    }
    run(() => setLongTakeSong(take.id, { song: String(doc.id), offsetS: 0 }));
  };

  // A song or a video dropped on the page ({song, video, at}) goes on from the question a picked one is asked.
  useEffect(() => {
    if (!dropped) return;
    if (dropped.song) pick([dropped.song]);
    if (dropped.video && onAddVideo) setVideo({ doc: dropped.video, at: dropped.at || 0, last: true });
    onDroppedTaken?.();
  }, [dropped]);

  const saveOffset = () => {
    const seconds = parseSongTime(offsetDraft);
    const length = Number(song?.duration_s) || 0;
    if (seconds == null || (length && seconds >= length)) {
      setOffsetError(t("longTake.song.offsetInvalid", { length: songTime(length) }));
      return;
    }
    setOffsetError("");
    if (Math.abs(seconds - (Number(song?.offset_s) || 0)) < 0.05) {
      setOffsetDraft(offsetText(song?.offset_s));
      return;
    }
    // The take view names its song by file, not by library id; with no id
    // to send, the take keeps its song and only the offset changes.
    run(() => setLongTakeSong(take.id, { song: song?.document_id != null ? String(song.document_id) : undefined, offsetS: seconds }));
  };

  return (
    <Box data-testid="take-song" sx={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 1, px: 1.5, pt: 0.75 }}>
      <MusicNoteIcon fontSize="small" sx={{ opacity: 0.7 }} />
      {song ? (
        <>
          <Typography variant="body2" sx={{ fontWeight: 500, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: 280 }}
            title={song.name}>
            {song.name}
          </Typography>
          {Number(song.duration_s) > 0 && (
            <Typography variant="caption" sx={{ opacity: 0.8 }}>{songTime(song.duration_s)}</Typography>
          )}
          <SongPreview take={take} onDraft={onDraft} locked={disabled} />
          <Tooltip title={why || t("longTake.song.offsetHelp")}>
            <TextField
              size="small"
              variant="outlined"
              label={t("longTake.song.offset")}
              value={offsetDraft}
              disabled={disabled}
              error={Boolean(offsetError)}
              onChange={(e) => { setOffsetDraft(e.target.value); setOffsetError(""); }}
              onBlur={saveOffset}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); saveOffset(); } }}
              sx={{ width: 104, "& .MuiInputBase-input": { py: 0.5 } }}
            />
          </Tooltip>
          {offsetError && <Typography variant="caption" color="error" role="alert">{offsetError}</Typography>}
          <Tooltip title={why}>
            <span>
              <Button size="small" variant="outlined" disabled={disabled} onClick={() => setPickerOpen(true)} sx={{ textTransform: "none" }}>
                {t("longTake.song.replace")}
              </Button>
            </span>
          </Tooltip>
          <Tooltip title={why}>
            <span>
              <Button size="small" color="inherit" disabled={disabled} onClick={() => setConfirmRemove(true)} sx={{ textTransform: "none" }}>
                {t("longTake.song.removeButton")}
              </Button>
            </span>
          </Tooltip>
        </>
      ) : (
        <>
          <Tooltip title={why}>
            <span>
              <Button size="small" variant="outlined" disabled={disabled} onClick={() => setPickerOpen(true)} sx={{ textTransform: "none" }}>
                {t("longTake.song.add")}
              </Button>
            </span>
          </Tooltip>
          <Typography variant="caption" sx={{ opacity: 0.8 }}>{t("longTake.song.addHelp")}</Typography>
        </>
      )}
      {onAddVideo && (
        <Tooltip title={why || t("longTake.video.addHelp")}>
          <span style={{ marginLeft: "auto" }}>
            <Button size="small" variant="outlined" disabled={disabled} onClick={() => setVideoPicker(true)} sx={{ textTransform: "none" }}>
              {t("longTake.video.add")}
            </Button>
          </span>
        </Tooltip>
      )}
      <MediaPickerDialog
        open={videoPicker}
        kind="video"
        max={1}
        title={t("longTake.video.pickTitle")}
        onPick={(docs) => { if (docs?.[0]) setVideo({ doc: docs[0], at: 0, last: true }); }}
        onClose={() => setVideoPicker(false)}
      />
      <Dialog open={Boolean(video)} onClose={() => setVideo(null)} maxWidth="xs" fullWidth>
        <DialogTitle>{t("longTake.video.placeTitle")}</DialogTitle>
        <DialogContent>
          <Typography variant="body2" sx={{ mb: 1.5 }}>{t("longTake.video.placeHelp", { name: video?.doc?.filename || "" })}</Typography>
          <TextField select fullWidth size="small" label={t("longTake.video.where")} value={video?.at ?? 0}
            onChange={(e) => setVideo((v) => (v ? { ...v, at: Number(e.target.value) } : v))}>
            <MenuItem value={0}>{t("longTake.video.atStart")}</MenuItem>
            {Array.from({ length: clipCount }, (_, n) => (
              <MenuItem key={n + 1} value={n + 1}>{t("longTake.video.afterClip", { number: n + 1 })}</MenuItem>
            ))}
          </TextField>
          <FormControlLabel sx={{ mt: 1, alignItems: "flex-start" }}
            control={<Checkbox size="small" checked={Boolean(video?.last)}
              onChange={(e) => setVideo((v) => (v ? { ...v, last: e.target.checked } : v))} />}
            label={<Typography variant="body2" sx={{ pt: 0.75 }}>{t("longTake.video.lastFrame")}</Typography>}
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setVideo(null)}>{t("common.cancel")}</Button>
          <Button variant="contained" disabled={disabled}
            onClick={() => { const v = video; setVideo(null); onAddVideo({ at: v.at, video: String(v.doc.id), thenLastFrame: v.last }); }}>
            {t("longTake.video.go")}
          </Button>
        </DialogActions>
      </Dialog>
      <MediaPickerDialog
        open={pickerOpen}
        kind="audio"
        max={1}
        title={t("longTake.song.pickTitle")}
        onPick={pick}
        onClose={() => setPickerOpen(false)}
      />
      <Dialog open={Boolean(pendingSong)} onClose={() => setPendingSong(null)} maxWidth="xs" fullWidth>
        <DialogTitle>{t("longTake.song.whichSingTitle")}</DialogTitle>
        <DialogContent>
          <Typography variant="body2">
            {t("longTake.song.whichSingHelp", { name: pendingSong?.filename || pendingSong?.name || "" })}
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setPendingSong(null)}>{t("common.cancel")}</Button>
          <Button color="inherit" disabled={disabled}
            onClick={() => { const doc = pendingSong; setPendingSong(null); run(() => setLongTakeSong(take.id, { song: String(doc.id), offsetS: 0, sing: "none" })); }}>
            {t("longTake.song.whichSingNone")}
          </Button>
          <Button variant="contained" disabled={disabled}
            onClick={() => { const doc = pendingSong; setPendingSong(null); run(() => setLongTakeSong(take.id, { song: String(doc.id), offsetS: 0, sing: "all" })); }}>
            {t("longTake.song.whichSingAll")}
          </Button>
        </DialogActions>
      </Dialog>
      <Dialog open={confirmRemove} onClose={() => setConfirmRemove(false)} maxWidth="xs" fullWidth>
        <DialogTitle>{t("longTake.song.removeTitle")}</DialogTitle>
        <DialogContent>
          <Typography variant="body2">{t("longTake.song.removeConfirm")}</Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirmRemove(false)}>{t("common.cancel")}</Button>
          <Button variant="contained" disabled={disabled}
            onClick={() => { setConfirmRemove(false); run(() => removeLongTakeSong(take.id)); }}>
            {t("longTake.song.removeGo")}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export const SongStrip = ({ take }) => {
  const { t } = useUiTranslation();
  const song = take?.song;
  const segments = (take?.plan?.segments || []).filter((seg) => Array.isArray(seg.voice));
  const length = Number(song?.duration_s) || Math.max(0, ...segments.map((seg) => Number(seg.voice[1]) || 0));
  if (!song || !segments.length || !(length > 0)) return null;
  const at = (seconds) => `${Math.min(100, Math.max(0, (Number(seconds) / length) * 100))}%`;
  return (
    <Box sx={{ px: 1.5, pb: 1 }}>
      <Box role="list" aria-label={t("longTake.song.stripLabel")}
        sx={{ position: "relative", height: 18, borderRadius: 1, bgcolor: "action.hover", overflow: "hidden" }}>
        {segments.map((seg, n) => {
          const [from, to] = seg.voice;
          const singing = typeof seg.sing === "boolean" ? seg.sing : true;
          const label = t(singing ? "longTake.song.barSings" : "longTake.song.barSilent",
            { number: (seg.index ?? n) + 1, from: songTime(from), to: songTime(to) });
          return (
            <Tooltip key={seg.id || n} title={label}>
              <Box role="listitem" aria-label={label} data-testid="song-bar" data-sings={singing ? "yes" : "no"}
                sx={{ position: "absolute", top: 2, bottom: 2, left: at(from), width: `calc(${at(to)} - ${at(from)} - 2px)`,
                  borderRadius: 0.5, bgcolor: singing ? "primary.main" : "grey.600", opacity: singing ? 0.85 : 0.5,
                  display: "flex", alignItems: "center", justifyContent: "center", overflow: "hidden" }}>
                <Typography component="span" sx={{ fontSize: 10, fontWeight: "bold", color: "#fff", lineHeight: 1 }} aria-hidden>
                  {(seg.index ?? n) + 1}
                </Typography>
              </Box>
            </Tooltip>
          );
        })}
      </Box>
    </Box>
  );
};

export default TakeSong;
