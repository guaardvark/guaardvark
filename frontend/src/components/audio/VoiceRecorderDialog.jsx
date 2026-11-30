// Record a voice with the microphone and save it as a voice to clone.
//
// The take is saved only when it is long and loud enough to clone from, has a
// name, and the person ticked the consent statement; the backend writes the
// consent record with the clip (POST /audio-foundry/voice-clips/upload).
import React, { useCallback, useEffect, useRef, useState } from "react";
import PropTypes from "prop-types";
import {
  Alert,
  Box,
  Button,
  Checkbox,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  LinearProgress,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import { FiberManualRecord as RecordIcon, Stop as StopIcon } from "@mui/icons-material";

import { saveVoice } from "../../api/savedVoicesService";
import { formatUiError } from "../../utils/uiError";
import { recorderErrorCode, startWavRecording } from "../../utils/wavRecorder";
import { useUiTranslation } from "../../i18n";
import { fallbackVoiceConsentStatement } from "./VoiceConsentDialog";

// Chatterbox builds a voice from the first 10 s of a clip (the first 6 s for
// its speech tokens; DEC_COND_LEN and ENC_COND_LEN in chatterbox/tts.py), so a
// take shorter than MIN_S gives it less than it reads and anything past
// MAX_S is never heard.
export const MIN_S = 6;
export const TARGET_S = 10;
export const MAX_S = 15;
// Peak of the whole take, 0..1. Below QUIET the microphone picked up next to
// nothing; at CLIPPED the loudest moments were cut off.
export const QUIET_PEAK = 0.05;
export const CLIPPED_PEAK = 0.99;

/** What is wrong with a finished take, or null: "short", "quiet" or "clipped". */
export const takeProblem = (take) => {
  if (!take) return null;
  if (take.durationS < MIN_S) return "short";
  if (take.peak < QUIET_PEAK) return "quiet";
  if (take.peak >= CLIPPED_PEAK) return "clipped";
  return null;
};

const VoiceRecorderDialog = ({ open, statement, onSaved, onClose }) => {
  const { t } = useUiTranslation();
  const [phase, setPhase] = useState("idle"); // idle | starting | recording | recorded | saving
  const [seconds, setSeconds] = useState(0);
  const [level, setLevel] = useState(0);
  const [take, setTake] = useState(null);
  const [takeUrl, setTakeUrl] = useState(null);
  const [name, setName] = useState("");
  const [agreed, setAgreed] = useState(false);
  const [error, setError] = useState(null);
  const recorder = useRef(null);
  const timer = useRef(null);
  const startedAt = useRef(0);
  const levelRef = useRef(0);
  const openRef = useRef(open);
  openRef.current = open;
  const takeUrlRef = useRef(null);
  takeUrlRef.current = takeUrl;

  const discardTake = useCallback(() => {
    setTake(null);
    setTakeUrl((url) => {
      if (url) URL.revokeObjectURL(url);
      return null;
    });
  }, []);

  const stopTimer = () => {
    if (timer.current) window.clearInterval(timer.current);
    timer.current = null;
  };

  const finish = useCallback(async () => {
    const active = recorder.current;
    if (!active) return;
    recorder.current = null;
    stopTimer();
    const result = await active.stop();
    setTake(result);
    setTakeUrl(URL.createObjectURL(result.blob));
    setPhase("recorded");
  }, []);

  const start = async () => {
    setError(null);
    discardTake();
    setSeconds(0);
    setLevel(0);
    levelRef.current = 0;
    setPhase("starting");
    try {
      const started = await startWavRecording({
        onLevel: (peak) => { levelRef.current = Math.max(levelRef.current * 0.8, peak); },
      });
      // The dialog may have closed while the browser asked for the microphone.
      if (!openRef.current) {
        started.cancel();
        return;
      }
      recorder.current = started;
    } catch (err) {
      setPhase("idle");
      setError(t(`audio.recorder.error.${recorderErrorCode(err)}`));
      return;
    }
    startedAt.current = Date.now();
    setPhase("recording");
    timer.current = window.setInterval(() => {
      const elapsed = (Date.now() - startedAt.current) / 1000;
      setSeconds(elapsed);
      setLevel(levelRef.current);
      if (elapsed >= MAX_S) finish();
    }, 100);
  };

  // Closing the dialog, however it happens, lets go of the microphone.
  useEffect(() => {
    if (open) return undefined;
    stopTimer();
    recorder.current?.cancel();
    recorder.current = null;
    setPhase("idle");
    setSeconds(0);
    setName("");
    setAgreed(false);
    setError(null);
    discardTake();
    return undefined;
  }, [open, discardTake]);
  useEffect(() => () => {
    openRef.current = false;
    stopTimer();
    recorder.current?.cancel();
    if (takeUrlRef.current) URL.revokeObjectURL(takeUrlRef.current);
  }, []);

  const problem = takeProblem(take);
  const cleanName = name.trim();
  const canSave = phase === "recorded" && !problem && cleanName && agreed;

  const save = async () => {
    setPhase("saving");
    setError(null);
    try {
      // The name travels in its own field: a file name would lose a name
      // written in another script.
      const file = new File([take.blob], "voice.wav", { type: "audio/wav" });
      const saved = await saveVoice({ file, name: cleanName, source: "recorded" });
      if (!saved?.consented) throw new Error(t("audio.page.consentNotSaved"));
      onSaved(saved);
    } catch (err) {
      setError(formatUiError(err.response?.data?.error) || err.message || t("audio.recorder.saveFailed"));
      setPhase("recorded");
    }
  };

  const busy = phase === "saving" || phase === "starting";
  const recording = phase === "recording";

  return (
    <Dialog open={open} onClose={busy || recording ? undefined : onClose} maxWidth="sm" fullWidth>
      <DialogTitle>{t("audio.recorder.title")}</DialogTitle>
      <DialogContent>
        <Stack spacing={2}>
          <Typography variant="body2">{t("audio.recorder.how", { seconds: TARGET_S })}</Typography>
          <Box sx={{ p: 1.5, borderRadius: 2, border: 1, borderColor: "divider" }}>
            <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mb: 0.5 }}>
              {t("audio.recorder.readThis")}
            </Typography>
            <Typography variant="body1" sx={{ lineHeight: 1.6 }}>{t("audio.recorder.script")}</Typography>
          </Box>

          {error && <Alert severity="error" onClose={() => setError(null)}>{error}</Alert>}

          <Stack direction="row" spacing={1.5} sx={{ alignItems: "center" }}>
            {recording ? (
              <Button variant="contained" color="error" startIcon={<StopIcon />} onClick={finish}>
                {t("audio.recorder.stop")}
              </Button>
            ) : (
              <Button
                variant="contained"
                startIcon={phase === "starting" ? <CircularProgress size={16} color="inherit" /> : <RecordIcon />}
                onClick={start}
                disabled={busy}
              >
                {take ? t("audio.recorder.again") : t("audio.recorder.record")}
              </Button>
            )}
            <Box sx={{ flexGrow: 1, minWidth: 0 }}>
              <Typography variant="caption" sx={{ color: "text.secondary" }} data-testid="recorder-clock">
                {recording
                  ? t("audio.recorder.clock", { seconds: seconds.toFixed(1), max: MAX_S })
                  : take
                    ? t("audio.recorder.length", { seconds: take.durationS.toFixed(1) })
                    : t("audio.recorder.notStarted")}
              </Typography>
              <LinearProgress
                variant="determinate"
                value={recording ? Math.min(100, level * 100) : 0}
                aria-label={t("audio.recorder.level")}
                sx={{ mt: 0.5, height: 6, borderRadius: 3 }}
              />
            </Box>
          </Stack>

          {take && (
            <>
              <audio controls src={takeUrl} style={{ width: "100%", height: 36 }} />
              {problem && (
                <Alert severity="warning">
                  {t(`audio.recorder.problem.${problem}`, { seconds: MIN_S })}
                </Alert>
              )}
            </>
          )}

          {take && !problem && (
            <>
              <TextField
                label={t("audio.recorder.name")}
                value={name}
                onChange={(e) => setName(e.target.value.slice(0, 60))}
                size="small"
                fullWidth
                autoFocus
              />
              <FormControlLabel
                control={<Checkbox checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />}
                label={<Typography variant="body2">{statement || fallbackVoiceConsentStatement()}</Typography>}
                sx={{ alignItems: "flex-start", "& .MuiCheckbox-root": { pt: 0.25 } }}
              />
              <Typography variant="caption" sx={{ color: "text.secondary" }}>
                {t("audio.recorder.staysHere")}
              </Typography>
            </>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy || recording}>{t("audio.consent.cancel")}</Button>
        <Button
          variant="contained"
          onClick={save}
          disabled={!canSave}
          startIcon={phase === "saving" ? <CircularProgress size={16} color="inherit" /> : null}
        >
          {t("audio.recorder.save")}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

VoiceRecorderDialog.propTypes = {
  open: PropTypes.bool.isRequired,
  statement: PropTypes.string,
  onSaved: PropTypes.func.isRequired,
  onClose: PropTypes.func.isRequired,
};

export default VoiceRecorderDialog;
