// "Cover my recording" on the Audio Studio's Music tab: pick a recording from
// the library and ACE-Step 1.5 plays it again in the style asked for, at the
// recording's length (issue #507).
import React, { useEffect, useRef, useState } from "react";
import PropTypes from "prop-types";
import {
  Alert,
  Box,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  LinearProgress,
  Slider,
  Stack,
  TextField,
  Typography,
} from "@mui/material";

import MediaPickerDialog from "../common/MediaPickerDialog";
import { ActionButton, Hint } from "../settings/ui";
import { coverRecording } from "../../api/coverRecordingService";
import { useUiTranslation } from "../../i18n";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

// The default the plugin uses when none is sent (backends/music_gen_acestep15.py).
export const DEFAULT_STRENGTH = 0.6;

/**
 * @param {function} [onOpenModels] opens Manage models on a row id, when ACE-Step 1.5 is not installed
 * @param {function} [musicFields] returns the Music tab's {style, lyrics} as they are now; opening the
 *   dialog fills each field the tab has text for. Edits here stay in the dialog (issue #550).
 */
const CoverMyRecording = ({ onOpenModels, musicFields }) => {
  const { t } = useUiTranslation();
  const [open, setOpen] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [recording, setRecording] = useState(null);
  const [caption, setCaption] = useState("");
  const [lyrics, setLyrics] = useState("");
  const [strength, setStrength] = useState(DEFAULT_STRENGTH);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const abortRef = useRef(null);
  const leaveRef = useRef(null);

  // Leaving the tab stops watching a running cover; it is not cancelled, and
  // its song is filed in the library when it finishes.
  useEffect(() => () => leaveRef.current?.abort(), []);

  const start = async () => {
    const controller = new AbortController();
    const leave = new AbortController();
    abortRef.current = controller;
    leaveRef.current = leave;
    setRunning(true);
    setError(null);
    setResult(null);
    try {
      const made = await coverRecording({
        documentId: recording.id, stylePrompt: caption.trim(), lyrics, strength,
        signal: controller.signal, leaveSignal: leave.signal,
      });
      setResult(made);
    } catch (err) {
      if (err.code === "cancelled" || err.code === "left") return;
      if (err.code === "job_lost") setError({ message: t("audio.page.jobLost") });
      else if (err.code) setError({ message: t("audio.cover.failed") });
      else setError({ message: err.message, needsInstall: err.needsInstall || null });
    } finally {
      setRunning(false);
      abortRef.current = null;
      leaveRef.current = null;
    }
  };

  // The Music tab's style and lyrics, so choosing the recording is the only new
  // step; a field the tab leaves empty keeps what the dialog had. Not while a
  // cover runs: its fields show what it was started with.
  const openDialog = () => {
    if (!running && musicFields) {
      const fields = musicFields() || {};
      if (fields.style?.trim()) setCaption(fields.style.trim().slice(0, 512));
      if (fields.lyrics?.trim()) setLyrics(fields.lyrics.trim());
    }
    setOpen(true);
  };

  const canStart = Boolean(recording?.id) && Boolean(caption.trim()) && !running;

  return (
    <Box>
      <ActionButton onClick={openDialog} tooltip={t("audio.cover.buttonTooltip")}>
        {running ? t("audio.cover.buttonRunning") : t("audio.cover.button")}
      </ActionButton>

      <Dialog open={open} onClose={() => setOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle sx={{ fontSize: "1rem" }}>{t("audio.cover.title")}</DialogTitle>
        <DialogContent>
          <Stack spacing={1.5} sx={{ pt: 0.5 }}>
            <Hint>{t("audio.cover.help")}</Hint>

            <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
              <Typography variant="body2" sx={{ flex: "1 1 160px", minWidth: 0, wordBreak: "break-word" }}>
                {recording ? t("audio.cover.recording", { name: recording.name }) : t("audio.cover.noRecording")}
              </Typography>
              <ActionButton disabled={running} onClick={() => setPickerOpen(true)}>
                {recording ? t("audio.cover.chooseAnother") : t("audio.cover.choose")}
              </ActionButton>
            </Box>

            <TextField
              size="small"
              fullWidth
              label={t("audio.cover.caption")}
              placeholder={t("audio.cover.captionPlaceholder")}
              value={caption}
              disabled={running}
              onChange={(e) => setCaption(e.target.value)}
              inputProps={{ maxLength: 512 }}
            />

            <TextField
              size="small"
              fullWidth
              multiline
              minRows={4}
              maxRows={12}
              label={t("audio.cover.lyrics")}
              helperText={t("audio.cover.lyricsHelp")}
              value={lyrics}
              disabled={running}
              onChange={(e) => setLyrics(e.target.value)}
            />

            <Box>
              <Typography variant="body2" id="cover-strength-label">
                {t("audio.cover.strength", { value: strength.toFixed(2) })}
              </Typography>
              <Slider
                size="small"
                min={0}
                max={1}
                step={0.05}
                value={strength}
                disabled={running}
                onChange={(_e, value) => setStrength(value)}
                aria-labelledby="cover-strength-label"
                marks={[{ value: 0, label: t("audio.cover.markLoose") }, { value: 1, label: t("audio.cover.markClose") }]}
              />
            </Box>

            {running && (
              <Box>
                <LinearProgress aria-label={t("audio.cover.title")} />
                <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 0.5 }}>
                  {t("audio.cover.working")}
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
                      aria-label={t("audio.cover.resultPlayer")}
                      style={{ width: "100%", height: 32 }}
                    />
                    <Hint>{t("audio.cover.saved")}</Hint>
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
            <ActionButton onClick={() => abortRef.current?.abort()}>{t("audio.cover.cancel")}</ActionButton>
          ) : (
            <ActionButton onClick={() => setOpen(false)}>{t("audio.cover.close")}</ActionButton>
          )}
          <ActionButton kind="primary" loading={running} disabled={!canStart} onClick={start}>
            {result ? t("audio.cover.again") : t("audio.cover.start")}
          </ActionButton>
        </DialogActions>
      </Dialog>

      <MediaPickerDialog
        open={pickerOpen}
        kind="audio"
        max={1}
        title={t("audio.cover.pickerTitle")}
        onPick={(docs) => {
          const doc = docs[0];
          if (doc) {
            setRecording({ id: doc.id, name: doc.filename });
            setResult(null);
            setError(null);
          }
        }}
        onClose={() => setPickerOpen(false)}
      />
    </Box>
  );
};

CoverMyRecording.propTypes = {
  musicFields: PropTypes.func,
  onOpenModels: PropTypes.func,
};

export default CoverMyRecording;
