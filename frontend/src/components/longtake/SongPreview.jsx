// Audition the planned pictures against the original song without changing the take.
import React, { useEffect, useRef, useState } from "react";
import { Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Slider, TextField, Typography } from "@mui/material";
import { longTakeFileUrl } from "../../api/longTakeService";
import { useUiTranslation } from "../../i18n";
import { songTime } from "./clips";

const stamp = (s) => {
  const ms = Math.round(s * 1000);
  const fraction = String(ms % 1000).padStart(3, "0").replace(/0+$/, "");
  return songTime(Math.floor(ms / 1000)) + "." + (fraction || "0");
};

const DRAFT_SECONDS = 4;

function Audition({ take, rows, first, last, close, onDraft, locked }) {
  const { t } = useUiTranslation();
  const audio = useRef(null);
  const [start, setStart] = useState(first);
  const [time, setTime] = useState(first);
  const [playing, setPlaying] = useState(false);
  const [error, setError] = useState(false);
  const [clip, setClip] = useState("all");
  const eligible = rows.filter((row) => row.sing !== false && !row.own
    && take.plan.keyframes?.[row.index]?.status === "done"
    && Math.min(last, row.voice[1]) - row.voice[0] >= DRAFT_SECONDS);
  const selected = eligible.find((row) => row.index === clip);
  const low = selected ? selected.voice[0] : first;
  const high = selected ? Math.min(last, selected.voice[1]) : last;
  const duration = selected ? DRAFT_SECONDS : 5;
  const end = Math.min(start + duration, high);
  const choose = (index) => {
    const row = eligible.find((r) => r.index === index);
    const from = row ? row.voice[0] : first;
    const to = row ? Math.min(last, row.voice[1]) - DRAFT_SECONDS : last - 5;
    const next = Math.max(from, Math.min(start, to));
    setClip(index);
    setStart(next);
    setTime(next);
  };
  const current = rows.find(({ voice }) => voice[0] <= time && time < voice[1]);
  const picture = take.plan.keyframes?.[current?.index];

  useEffect(() => {
    if (!playing) return undefined;
    const player = audio.current;
    const tick = () => {
      if (player.currentTime >= end || player.ended) {
        player.pause();
        setPlaying(false);
        setTime(start);
      } else {
        setTime(player.currentTime);
      }
    };
    const timer = setInterval(tick, 40);
    return () => clearInterval(timer);
  }, [playing, start, end]);

  const play = async () => {
    const player = audio.current;
    if (playing) {
      player.pause();
      setPlaying(false);
      setTime(start);
      return;
    }
    try {
      setError(false);
      player.currentTime = start;
      await player.play();
      setPlaying(true);
    } catch {
      setError(true);
    }
  };

  return (
    <Dialog open onClose={close} fullWidth maxWidth="sm" aria-labelledby="song-preview-title">
      <DialogTitle id="song-preview-title">{t("longTake.song.preview")}</DialogTitle>
      <DialogContent>
        <audio ref={audio} src={longTakeFileUrl(take.song.url)} preload="metadata" onError={() => {
          setPlaying(false);
          setError(true);
        }} />
        {onDraft && eligible.length > 0 && (
          <TextField select fullWidth size="small" sx={{ mt: 1, mb: 2 }}
            label={t("longTake.song.previewRange")} value={clip} disabled={playing}
            onChange={(e) => choose(e.target.value)}>
            <MenuItem value="all">{t("longTake.song.timingOnly")}</MenuItem>
            {eligible.map((row) => (
              <MenuItem key={row.index} value={row.index}>
                {t("longTake.song.draftClip", { number: row.index + 1, from: stamp(row.voice[0]),
                  to: stamp(Math.min(row.voice[1], last)) })}
              </MenuItem>
            ))}
          </TextField>
        )}
        <Box sx={{ aspectRatio: "16/9", bgcolor: "black", display: "grid", gridTemplateRows: "minmax(0, 1fr)",
          placeItems: "center", color: "white" }}>
          {picture?.url ? (
            <img src={longTakeFileUrl(picture.url)} alt={t("longTake.clips.pictureNumber", { number: current.index + 1 })}
              style={{ width: "100%", height: "100%", objectFit: "contain", minHeight: 0 }} />
          ) : <Typography>{picture?.frame || t("longTake.song.noPicture")}</Typography>}
        </Box>
        <Typography variant="body2" sx={{ mt: 1 }}>{t(selected ? "longTake.song.draftHelp" : "longTake.song.previewHelp")}</Typography>
        {onDraft && !eligible.length && (
          <Typography variant="caption">{t("longTake.song.noDraft")}</Typography>
        )}
        <Typography sx={{ mt: 1, fontVariantNumeric: "tabular-nums" }}>
          {stamp(start)} – {stamp(end)} {playing && " · " + stamp(time)}
        </Typography>
        {high - low > duration && (
          <Slider min={low} max={high - duration} step={selected ? 0.01 : 0.1} value={start} disabled={playing}
            aria-label={t("longTake.song.previewStart")} getAriaValueText={stamp}
            onChange={(_, value) => { setStart(value); setTime(value); }} />
        )}
        {error && <Typography role="alert" color="error">{t("longTake.song.previewError")}</Typography>}
      </DialogContent>
      <DialogActions>
        <Button onClick={close}>{t("common.close")}</Button>
        <Button variant={selected ? "outlined" : "contained"} onClick={play}>{t(playing ? "longTake.song.previewStop" : "longTake.song.previewPlay")}</Button>
        {selected && (
          <Button variant="contained" disabled={playing || locked} onClick={() => {
            close();
            onDraft({ mode: "song_preview", index: selected.index, start_s: start });
          }}>{t("longTake.song.makeDraft")}</Button>
        )}
      </DialogActions>
    </Dialog>
  );
}

export default function SongPreview({ take, onDraft, locked }) {
  const { t } = useUiTranslation();
  const [open, setOpen] = useState(false);
  const rows = (take.plan?.segments || []).filter((s) => Array.isArray(s.voice));
  if (!take.song.url || !rows.length) return null;
  const first = rows[0].voice[0];
  const last = Math.min(take.song.duration_s, rows[rows.length - 1].voice[1]);
  if (!(last > first)) return null;
  return (
    <>
      <Button size="small" variant="outlined" onClick={() => setOpen(true)}>{t("longTake.song.preview")}</Button>
      {open && <Audition key={[take.id, take.song.url, first, last].join("-")} take={take} rows={rows}
        first={first} last={last} onDraft={onDraft} locked={locked} close={() => setOpen(false)} />}
    </>
  );
}
