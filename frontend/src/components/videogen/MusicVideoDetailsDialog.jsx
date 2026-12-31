// Change what a music video that was already made is built from: its song,
// cast, photos and LoRAs. Every edit asks the server what it makes out of date
// (POST /music-video/<id>/details with `preview`), and Apply sends the same
// request without it, so what is listed is what happens.

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Alert, Box, Button, Checkbox, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle,
  FormControlLabel, IconButton, LinearProgress, Link, MenuItem, Stack, TextField, Typography,
} from "@mui/material";
import UploadFileIcon from "@mui/icons-material/UploadFile";
import AddPhotoAlternateIcon from "@mui/icons-material/AddPhotoAlternate";
import CloseIcon from "@mui/icons-material/Close";
import { uploadFile } from "../../api/documentService";
import { changeMusicVideoDetails, musicVideoPhotoUrl, uploadMusicVideoPhoto } from "../../api/musicVideoService";
import { formatUiError } from "../../utils/uiError";
import { Trans, useUiTranslation } from "../../i18n";
import VideoLoraPanel from "./VideoLoraPanel";
import ImageLoraPanel, { useKeyframeLoraFamilies } from "../images/ImageLoraPanel";

const PREVIEW_DELAY_MS = 400;
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const reasonOf = (e) => formatUiError(e?.response?.data?.error) || e?.message;
const cutList = (indices) => indices.map((i) => `#${i}`).join(", ");

/** The settings of `video` this dialog edits, in the shape its request takes. */
export const detailsOf = (video) => ({
  subject_ids: video.use_lora_consistency ? video.subject_ids || [] : [],
  source_photos: video.source_photos || [],
  image_loras: video.image_loras || [],
  video_adapters: video.video_adapters || [],
  video_text_encoder: video.video_text_encoder || "",
});

/** The request for what differs between `now` and `before`, plus a picked song. */
export const detailsRequest = (before, now, song) => {
  const body = {};
  for (const key of Object.keys(before)) {
    if (!same(before[key], now[key])) body[key] = now[key];
  }
  if (song) {
    body.song_document_id = song.id;
    if (song.keepShots != null) body.keep_shots = song.keepShots;
    if (song.lyrics != null) body.lyrics = song.lyrics;
  }
  return body;
};

/** What the change makes out of date, one line each. */
function Effects({ video, report }) {
  const { t } = useUiTranslation();
  const { effects, song } = report;
  const lines = [];
  if (song) {
    lines.push(t("musicVideo.details.songRead", { old: song.old_seconds, seconds: song.seconds }));
    if (video.performance_enabled) lines.push(t("musicVideo.details.songVoice"));
    if (!song.keep_shots) lines.push(t("musicVideo.details.songNewShots"));
    else lines.push(song.same_length ? t("musicVideo.details.songSameCuts") : t("musicVideo.details.songShotsLaid"));
  } else {
    const pictures = effects.redraw.length + effects.keep_pictures.length;
    const clips = effects.rerender.length + effects.keep_clips.length;
    if (effects.redraw.length) {
      lines.push(effects.redraw.length === pictures
        ? t("musicVideo.details.allPicturesRedrawn", { total: pictures })
        : t("musicVideo.details.picturesRedrawn", {
          number: effects.redraw.length, total: pictures, cuts: cutList(effects.redraw),
        }));
    }
    if (effects.rerender.length) {
      lines.push(effects.rerender.length === clips
        ? t("musicVideo.details.allClipsRendered", { total: clips })
        : t("musicVideo.details.clipsRendered", {
          number: effects.rerender.length, total: clips, cuts: cutList(effects.rerender),
        }));
    }
    if (effects.cut_loras_dropped.length) {
      lines.push(t("musicVideo.details.cutLorasDropped", { cuts: cutList(effects.cut_loras_dropped) }));
    }
    if (!effects.redraw.length && !effects.rerender.length) lines.push(t("musicVideo.details.nothingStale"));
  }
  lines.push(t("musicVideo.details.savedFirst"));
  return (
    <Alert severity="info" data-testid="mv-details-effects">
      <Typography variant="body2" sx={{ fontWeight: 600 }}>{t("musicVideo.details.effectsTitle")}</Typography>
      <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
        {lines.map((line) => <Typography key={line} component="li" variant="body2">{line}</Typography>)}
      </Box>
    </Alert>
  );
}

/**
 * @param {object} video              the music video as GET /music-video/<id> answers it
 * @param {boolean} open
 * @param {function} onClose
 * @param {function} onApplied        called with the updated video and whether its shots are to be rewritten
 * @param {Array<object>} cast        trained characters of the Cast Library
 * @param {string|null} [castError]   why the Cast Library could not be read
 * @param {function} [onRetryCast]
 * @param {string} plainKeyframeModel the keyframe model a video without a cast draws with
 * @param {Array<object>} imageLoraRows
 * @param {Array<object>} videoModelRows
 * @param {number} maxPhotos
 */
export default function MusicVideoDetailsDialog({
  video, open, onClose, onApplied, cast, castError = null, onRetryCast, plainKeyframeModel, imageLoraRows,
  videoModelRows, maxPhotos,
}) {
  const { t } = useUiTranslation();
  const before = useMemo(() => detailsOf(video), [video]);
  const [form, setForm] = useState(before);
  const [song, setSong] = useState(null); // { id, name, keepShots, lyrics }
  const [rewrite, setRewrite] = useState(null); // null: as the server suggests
  const [report, setReport] = useState(null); // { key, ...preview answer }
  const [error, setError] = useState(null);
  const [uploading, setUploading] = useState(null); // "song" | "photo" | null
  const [saving, setSaving] = useState(false);
  const songInput = useRef(null);
  const photoInput = useRef(null);
  const set = (patch) => setForm((prev) => ({ ...prev, ...patch }));

  // A dialog opened again starts from the video as it is then.
  useEffect(() => {
    if (!open) return;
    setForm(detailsOf(video));
    setSong(null);
    setRewrite(null);
    setReport(null);
    setError(null);
    // The page's poll replaces `video` while the dialog is open; the edits stay.
  }, [open, video.id]);

  const body = detailsRequest(before, form, song);
  const bodyKey = JSON.stringify(body);
  const changed = Object.keys(body).length > 0;
  useEffect(() => {
    if (!open || !changed) return undefined;
    let current = true;
    const timer = setTimeout(() => {
      changeMusicVideoDetails(video.id, { ...JSON.parse(bodyKey), preview: true })
        .then((answer) => { if (current) { setReport({ key: bodyKey, ...answer }); setError(null); } })
        .catch((e) => { if (current) { setReport(null); setError(reasonOf(e)); } });
    }, PREVIEW_DELAY_MS);
    return () => { current = false; clearTimeout(timer); };
  }, [open, changed, bodyKey, video.id]);
  const shown = changed && report?.key === bodyKey ? report : null;

  const pickSong = async (file) => {
    if (!file) return;
    setUploading("song");
    setError(null);
    try {
      const up = await uploadFile(file, null, "music-video-song", {});
      const id = up?.document_id ?? up?.data?.id ?? up?.id;
      if (!id) throw new Error(t("musicVideo.page.songUploadFailed"));
      setSong({ id, name: file.name, keepShots: null, lyrics: null });
    } catch (e) {
      setError(reasonOf(e));
    } finally {
      setUploading(null);
      if (songInput.current) songInput.current.value = "";
    }
  };

  const addPhotos = async (files) => {
    setUploading("photo");
    setError(null);
    try {
      for (const file of Array.from(files || []).slice(0, maxPhotos - form.source_photos.length)) {
        const { name } = await uploadMusicVideoPhoto(file);
        setForm((prev) => ({ ...prev, source_photos: [...prev.source_photos, name].slice(0, maxPhotos) }));
      }
    } catch (e) {
      setError(reasonOf(e));
    } finally {
      setUploading(null);
      if (photoInput.current) photoInput.current.value = "";
    }
  };

  const apply = async () => {
    setSaving(true);
    setError(null);
    try {
      const updated = await changeMusicVideoDetails(video.id, body);
      onApplied(updated, Boolean(shown?.rewrite_shots) && (rewrite ?? true));
    } catch (e) {
      setError(reasonOf(e));
    } finally {
      setSaving(false);
    }
  };

  const hasPhotos = form.source_photos.length > 0;
  const castPicked = form.subject_ids.length > 0;
  const stillFamilies = useKeyframeLoraFamilies({
    keyframeModel: castPicked ? "from-lora"
      : video.keyframe_model && video.keyframe_model !== "from-lora" ? video.keyframe_model : plainKeyframeModel,
    subjectIds: form.subject_ids,
    enabled: open && !hasPhotos,
  });
  const clipModels = [video.i2v_model, video.performance_enabled ? video.performance_model : null].filter(Boolean);
  const working = saving || Boolean(uploading);
  const keepShots = song ? song.keepShots ?? shown?.song?.keep_shots ?? false : false;

  return (
    <Dialog open={open} onClose={saving ? undefined : onClose} maxWidth="sm" fullWidth>
      <DialogTitle>{t("musicVideo.details.title", { name: video.name })}</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2}>
          <Box>
            <Typography variant="overline" sx={{ color: "text.secondary" }}>{t("musicVideo.details.song")}</Typography>
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Typography variant="body2" noWrap sx={{ flex: 1, minWidth: 0 }}>
                {song?.name || video.song_name || t("musicVideo.details.songMissing")}
              </Typography>
              {song && (
                <Button size="small" disabled={working} onClick={() => setSong(null)}>
                  {t("musicVideo.details.keepSong")}
                </Button>
              )}
              <Button component="label" size="small" variant="outlined" startIcon={<UploadFileIcon />} disabled={working}>
                {t("musicVideo.details.pickSong")}
                <input
                  ref={songInput} type="file" hidden accept="audio/*,.mp3,.wav,.flac" data-testid="mv-details-song"
                  onChange={(e) => pickSong(e.target.files?.[0])}
                />
              </Button>
            </Stack>
            {song && video.cut_count > 0 && (
              <FormControlLabel
                sx={{ mt: 0.5 }}
                control={(
                  <Checkbox
                    size="small" checked={keepShots} disabled={working}
                    onChange={(e) => setSong({ ...song, keepShots: e.target.checked })}
                  />
                )}
                label={t("musicVideo.details.keepShots")}
              />
            )}
            {song && (
              <TextField
                label={t("musicVideo.create.lyrics")} size="small" fullWidth multiline minRows={2} maxRows={8} sx={{ mt: 1 }}
                placeholder={t("musicVideo.create.lyricsPlaceholder")} disabled={working}
                value={song.lyrics ?? (keepShots ? video.lyrics || "" : "")}
                onChange={(e) => setSong({ ...song, lyrics: e.target.value })}
              />
            )}
          </Box>

          <Box>
            <Typography variant="overline" sx={{ color: "text.secondary" }}>{t("musicVideo.details.photos")}</Typography>
            <Stack direction="row" spacing={1.5} useFlexGap sx={{ flexWrap: "wrap", alignItems: "center", pt: 0.5 }}>
              {form.source_photos.map((name) => (
                <Box key={name} sx={{ position: "relative" }}>
                  <Box
                    component="img" src={musicVideoPhotoUrl(name)} alt={t("musicVideo.create.photoAlt")}
                    sx={{ height: 72, borderRadius: 1, display: "block" }}
                  />
                  <IconButton
                    size="small" aria-label={t("musicVideo.create.removePhoto")} disabled={working}
                    onClick={() => set({ source_photos: form.source_photos.filter((n) => n !== name) })}
                    sx={{ position: "absolute", top: -8, right: -8, bgcolor: "background.paper" }}
                  >
                    <CloseIcon sx={{ fontSize: 14 }} />
                  </IconButton>
                </Box>
              ))}
              {form.source_photos.length < maxPhotos && (
                <Button component="label" size="small" variant="outlined" startIcon={<AddPhotoAlternateIcon />} disabled={working}>
                  {hasPhotos ? t("musicVideo.create.addAnotherPhoto") : t("musicVideo.create.addPhoto")}
                  <input
                    ref={photoInput} type="file" hidden multiple accept="image/*" data-testid="mv-details-photo"
                    onChange={(e) => addPhotos(e.target.files)}
                  />
                </Button>
              )}
            </Stack>
            {hasPhotos && (
              <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 0.5 }}>
                {t("musicVideo.details.photosWin")}
              </Typography>
            )}
          </Box>

          <TextField
            select size="small" fullWidth label={t("musicVideo.create.cast")} disabled={working}
            value={form.subject_ids}
            onChange={(e) => set({ subject_ids: e.target.value })}
            error={Boolean(castError)}
            helperText={castError ? (
              <Trans
                i18nKey="musicVideo.create.castLoadFailed"
                values={{ reason: castError }}
                components={{ retry: <Link component="button" type="button" onClick={onRetryCast} /> }}
              />
            ) : cast.length === 0 ? t("musicVideo.create.noCast") : t("musicVideo.create.castHelp")}
            slotProps={{
              inputLabel: { shrink: true },
              select: {
                multiple: true,
                displayEmpty: true,
                renderValue: (ids) => (ids.length
                  ? ids.map((id) => cast.find((s) => s.id === id)?.name || `#${id}`).join(", ")
                  : t("musicVideo.details.noCast")),
              },
            }}
          >
            {cast.map((s) => (
              <MenuItem key={s.id} value={s.id}>{s.name}{s.trigger_word ? ` (${s.trigger_word})` : ""}</MenuItem>
            ))}
          </TextField>

          {!hasPhotos && (
            <ImageLoraPanel
              families={stillFamilies.families} reason={stillFamilies.reason} rows={imageLoraRows}
              value={form.image_loras} disabled={working} title={t("imagesBatch.keyframeLoras.title")}
              onChange={(next) => set({ image_loras: next })}
            />
          )}
          <VideoLoraPanel
            models={clipModels} rows={videoModelRows} disabled={working} title={t("videoGenerator.loras.title")}
            value={{ adapters: form.video_adapters, text_encoder: form.video_text_encoder }}
            onChange={(next) => set({ video_adapters: next.adapters || [], video_text_encoder: next.text_encoder || "" })}
          />

          {shown && !uploading && <Effects video={video} report={shown} />}
          {shown?.rewrite_shots && (
            <Box>
              <FormControlLabel
                control={(
                  <Checkbox
                    size="small" checked={rewrite ?? true} disabled={working}
                    onChange={(e) => setRewrite(e.target.checked)}
                  />
                )}
                label={t("musicVideo.details.rewrite")}
              />
              <Typography variant="caption" sx={{ color: "text.secondary", display: "block" }}>
                {t("musicVideo.details.rewriteHint")}
              </Typography>
            </Box>
          )}
          {(uploading || (changed && !shown && !error)) && <LinearProgress />}
          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>{t("musicVideo.details.close")}</Button>
        <Button variant="contained" onClick={apply} disabled={!shown || !shown.changes.length || working}>
          {saving ? <CircularProgress size={20} /> : t("musicVideo.details.apply")}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
