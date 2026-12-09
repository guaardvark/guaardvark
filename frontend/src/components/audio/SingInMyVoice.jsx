// "Sing it in my voice" on the Audio Studio's Music tab: take a song from the
// library (the one just made here, or any other), re-sing its vocal in one of
// the saved voices, and play the result. Experimental: while its switch in the
// voice settings is off, it shows a line that says so and links there.
import React, { useEffect, useRef, useState } from "react";
import PropTypes from "prop-types";
import { Link as RouterLink } from "react-router-dom";
import {
  Alert,
  Box,
  Checkbox,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  LinearProgress,
  Link,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from "@mui/material";

import MediaPickerDialog from "../common/MediaPickerDialog";
import { ActionButton, Hint } from "../settings/ui";
import { savedVoicesOf } from "../../api/savedVoicesService";
import { getSingSetting, singInSavedVoice } from "../../api/singInVoiceService";
import { Trans, useUiTranslation } from "../../i18n";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

// Job stages that have no fraction to show: the bar runs without one.
const OPEN_ENDED = new Set(["", "melody", "waiting_for_gpu"]);

/**
 * @param {object[]} clips      the /voice-clips rows; the consented ones are the voices offered
 * @param {object}   [madeSong] `{id, name}` of the song just made on this tab, offered first
 * @param {function} [onOpenModels] opens Manage models on a row id, for a part that is not installed
 */
const SingInMyVoice = ({ clips, madeSong, onOpenModels }) => {
  const { t } = useUiTranslation();
  // null until the switch is read, and when it cannot be read: nothing shows then.
  const [enabled, setEnabled] = useState(null);
  const [open, setOpen] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [song, setSong] = useState(null);
  const [voiceId, setVoiceId] = useState("");
  const [keepMelody, setKeepMelody] = useState(true);
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState(null);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const abortRef = useRef(null);
  const leaveRef = useRef(null);
  const voices = savedVoicesOf(clips);

  useEffect(() => {
    let alive = true;
    getSingSetting()
      .then((data) => { if (alive) setEnabled(Boolean(data?.enabled)); })
      .catch(() => { /* backend unreachable: stays hidden */ });
    // Leaving the tab stops watching a running job; it is not cancelled, and
    // its song is filed in the library when it finishes.
    return () => {
      alive = false;
      leaveRef.current?.abort();
    };
  }, []);

  // A song made on this tab becomes the one offered, unless a job is running.
  useEffect(() => {
    if (madeSong?.id && !running) {
      setSong({ id: madeSong.id, name: madeSong.name });
      setResult(null);
      setError(null);
    }
  }, [madeSong?.id]);

  // The chosen voice stays chosen while it exists; otherwise the first one.
  const voiceIds = voices.map((voice) => voice.voice_id).join("\n");
  useEffect(() => {
    const ids = voiceIds ? voiceIds.split("\n") : [];
    if (!ids.includes(voiceId)) setVoiceId(ids[0] || "");
  }, [voiceIds, voiceId]);

  if (enabled === null) return null;
  if (!enabled) {
    // The switch lives in the voice settings dialog off the Chat panel, which
    // nobody looks for from here (#511).
    return (
      <Typography variant="body2" sx={{ color: "text.secondary" }} data-testid="sing-off-hint">
        <Trans
          i18nKey="audio.sing.offHint"
          components={{ settingsLink: <Link component={RouterLink} to="/settings#settings-voice" /> }}
        />
      </Typography>
    );
  }

  const start = async () => {
    const controller = new AbortController();
    const leave = new AbortController();
    abortRef.current = controller;
    leaveRef.current = leave;
    setRunning(true);
    setError(null);
    setResult(null);
    setProgress({ status: "queued", stage: "", percent: null });
    try {
      const made = await singInSavedVoice({
        documentId: song.id, voiceId, keepMelody,
        signal: controller.signal, leaveSignal: leave.signal, onProgress: setProgress,
      });
      setResult(made);
    } catch (err) {
      if (err.code === "cancelled" || err.code === "left") return;
      if (err.code === "job_lost") setError({ message: t("audio.page.jobLost") });
      else if (err.code) setError({ message: t("audio.sing.failed") });
      else setError({ message: err.message, needsInstall: err.needsInstall || null });
    } finally {
      setRunning(false);
      setProgress(null);
      abortRef.current = null;
      leaveRef.current = null;
    }
  };

  const stageText = () => {
    if (!progress || progress.status === "queued") return t("audio.sing.stages.queued");
    const known = ["separate", "convert", "melody", "waiting_for_gpu", "done"];
    return known.includes(progress.stage) ? t(`audio.sing.stages.${progress.stage}`) : t("audio.sing.stages.working");
  };
  const openEnded = !progress || progress.percent === null || progress.status === "queued"
    || OPEN_ENDED.has(progress.stage);
  const canStart = Boolean(song?.id) && Boolean(voiceId) && !running;

  return (
    <Box>
      <ActionButton onClick={() => setOpen(true)} tooltip={t("audio.sing.buttonTooltip")}>
        {running ? t("audio.sing.buttonRunning") : t("audio.sing.button")}
      </ActionButton>

      <Dialog open={open} onClose={() => setOpen(false)} maxWidth="xs" fullWidth>
        <DialogTitle sx={{ fontSize: "1rem" }}>{t("audio.sing.title")}</DialogTitle>
        <DialogContent>
          <Stack spacing={1.5}>
            <Hint>{t("audio.sing.experimental")}</Hint>

            <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
              <Typography variant="body2" sx={{ flex: "1 1 160px", minWidth: 0, wordBreak: "break-word" }}>
                {song ? t("audio.sing.song", { name: song.name || t("audio.sing.songJustMade") }) : t("audio.sing.noSong")}
              </Typography>
              <ActionButton disabled={running} onClick={() => setPickerOpen(true)}>
                {song ? t("audio.sing.chooseAnother") : t("audio.sing.choose")}
              </ActionButton>
            </Box>

            {voices.length === 0 ? (
              <Alert severity="info">{t("audio.sing.noVoices")}</Alert>
            ) : (
              <TextField
                select
                size="small"
                fullWidth
                label={t("audio.sing.voice")}
                value={voiceId}
                disabled={running}
                onChange={(e) => setVoiceId(e.target.value)}
              >
                {voices.map((voice) => (
                  <MenuItem key={voice.voice_id} value={voice.voice_id}>
                    {voice.display_name || voice.filename}
                  </MenuItem>
                ))}
              </TextField>
            )}

            <Box>
              <FormControlLabel
                control={(
                  <Checkbox
                    size="small"
                    checked={keepMelody}
                    disabled={running}
                    onChange={(e) => setKeepMelody(e.target.checked)}
                  />
                )}
                label={<Typography variant="body2">{t("audio.sing.keepMelody")}</Typography>}
              />
              <Hint>{t("audio.sing.keepMelodyHelp")}</Hint>
            </Box>

            {running && (
              <Box>
                <LinearProgress
                  variant={openEnded ? "indeterminate" : "determinate"}
                  value={openEnded ? undefined : progress.percent}
                  aria-label={t("audio.sing.title")}
                />
                <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 0.5 }}>
                  {stageText()}
                </Typography>
              </Box>
            )}

            {error && (
              <Alert
                severity="error"
                action={error.needsInstall && onOpenModels ? (
                  <ActionButton
                    onClick={() => {
                      setOpen(false);
                      onOpenModels(error.needsInstall);
                    }}
                  >
                    {t("audio.page.manageModels")}
                  </ActionButton>
                ) : null}
              >
                {error.message}
              </Alert>
            )}

            {result && (
              <Box>
                {result.document_id ? (
                  <>
                    <audio
                      controls
                      preload="none"
                      src={`${API_BASE}/files/document/${result.document_id}/download`}
                      aria-label={t("audio.sing.resultPlayer")}
                      style={{ width: "100%", height: 32 }}
                    />
                    <Hint>{t("audio.sing.saved")}</Hint>
                  </>
                ) : (
                  <Alert severity="warning">{result.registration_error || t("audio.page.notRegistered")}</Alert>
                )}
              </Box>
            )}
          </Stack>
        </DialogContent>
        <DialogActions>
          {running ? (
            <ActionButton onClick={() => abortRef.current?.abort()}>{t("audio.sing.cancel")}</ActionButton>
          ) : (
            <ActionButton onClick={() => setOpen(false)}>{t("audio.sing.close")}</ActionButton>
          )}
          <ActionButton kind="primary" loading={running} disabled={!canStart} onClick={start}>
            {result ? t("audio.sing.again") : t("audio.sing.start")}
          </ActionButton>
        </DialogActions>
      </Dialog>

      <MediaPickerDialog
        open={pickerOpen}
        kind="audio"
        max={1}
        title={t("audio.sing.pickerTitle")}
        onPick={(docs) => {
          const doc = docs[0];
          if (doc) {
            setSong({ id: doc.id, name: doc.filename });
            setResult(null);
            setError(null);
          }
        }}
        onClose={() => setPickerOpen(false)}
      />
    </Box>
  );
};

SingInMyVoice.propTypes = {
  clips: PropTypes.arrayOf(PropTypes.object).isRequired,
  madeSong: PropTypes.shape({ id: PropTypes.oneOfType([PropTypes.number, PropTypes.string]), name: PropTypes.string }),
  onOpenModels: PropTypes.func,
};

export default SingInMyVoice;
