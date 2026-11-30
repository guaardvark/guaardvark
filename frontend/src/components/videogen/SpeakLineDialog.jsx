// frontend/src/components/videogen/SpeakLineDialog.jsx
//
// "Speak a line" for the Video page's audio guide: Audio Foundry speaks a
// typed line in a saved voice, and the recording becomes the audio the clip
// performs. The recording is played here first, with its length beside the
// clip's: MiniMaxH3AddGuide drops whatever of an audio guide runs past the
// clip's last frame.
//
// The guide is sent as the recording's library document id, the form the
// batch routes resolve without trusting a path from the browser.

import React, { useEffect, useRef, useState } from "react";
import { Link as RouterLink } from "react-router-dom";
import {
  Alert,
  Box,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  InputLabel,
  Link,
  MenuItem,
  Select,
  TextField,
  Typography,
} from "@mui/material";
import { ActionButton, Hint } from "../settings/ui";
import { Trans, useUiTranslation } from "../../i18n";
import { speakLineInSavedVoice } from "../../api/audioFoundryService";
import { API_BASE, fetchSavedVoiceClips } from "./videoGenPage";

const seconds = (value) => Number(value).toFixed(1);

/** The audio guide a finished recording becomes: {path, name, spoken}. */
export const guideFromTake = (take, name) => ({ path: String(take.documentId), name, spoken: true });

/**
 * @param {number|null} clipSeconds length of the clip being set up
 * @param {object|null} guide the page's current audio guide ({path, name})
 * @param {(guide: object) => void} onSpoken sets the audio guide
 */
const SpeakLineDialog = ({ open, onClose, clipSeconds, guide, onSpoken }) => {
  const { t } = useUiTranslation();
  const [voices, setVoices] = useState(null); // null while loading
  const [voiceId, setVoiceId] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [take, setTake] = useState(null); // {documentId, durationS, voiceLabel}
  const abortRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    let alive = true;
    fetchSavedVoiceClips()
      .then((clips) => {
        if (!alive) return;
        setVoices(clips);
        setVoiceId((current) => (clips.some((c) => c.voice_id === current) ? current : clips[0]?.voice_id || ""));
      })
      .catch((e) => {
        if (!alive) return;
        setVoices([]);
        setError(t("videoGenerator.speakLine.loadFailed", { reason: e.message }));
      });
    return () => { alive = false; };
  }, [open, t]);

  useEffect(() => () => abortRef.current?.abort(), []);

  const guideName = (voiceLabel) => t("videoGenerator.speakLine.guideName", { voice: voiceLabel });

  const speak = async () => {
    const line = text.trim();
    if (!line || !voiceId) return;
    const voice = voices.find((c) => c.voice_id === voiceId);
    const voiceLabel = voice?.display_name || voice?.filename || voiceId;
    const controller = new AbortController();
    abortRef.current = controller;
    setBusy(true);
    setError("");
    try {
      const result = await speakLineInSavedVoice({ text: line, voiceId, signal: controller.signal });
      if (!result.document_id) {
        setError(result.registration_error || t("videoGenerator.speakLine.notInLibrary"));
        return;
      }
      const next = { documentId: result.document_id, durationS: result.duration_s ?? null, voiceLabel };
      setTake(next);
      onSpoken(guideFromTake(next, guideName(voiceLabel)));
    } catch (e) {
      if (e.code === "cancelled") return;
      setError({
        failed: t("videoGenerator.speakLine.failed"),
        job_lost: t("videoGenerator.speakLine.jobLost"),
      }[e.code] || e.message);
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
      setBusy(false);
    }
  };

  const inUse = take && guide?.path === String(take.documentId);
  const over = take?.durationS != null && clipSeconds ? take.durationS - clipSeconds : null;
  const lengthNote = () => {
    if (!clipSeconds) return null;
    if (take.durationS == null) return t("videoGenerator.speakLine.lengthUnknown", { clip: seconds(clipSeconds) });
    const values = { line: seconds(take.durationS), clip: seconds(clipSeconds) };
    return over > 0.05
      ? t("videoGenerator.speakLine.tooLong", { ...values, over: seconds(over) })
      : t("videoGenerator.speakLine.fits", values);
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="xs" fullWidth>
      <DialogTitle>{t("videoGenerator.speakLine.title")}</DialogTitle>
      <DialogContent sx={{ display: "flex", flexDirection: "column", gap: 1.5 }}>
        <Hint>{t("videoGenerator.speakLine.about")}</Hint>
        {voices === null && <CircularProgress size={18} />}
        {voices !== null && voices.length === 0 && !error && (
          <Typography variant="body2">
            <Trans
              i18nKey="videoGenerator.speakLine.noVoices"
              components={{ studio: <Link component={RouterLink} to="/audio" /> }}
            />
          </Typography>
        )}
        {voices?.length > 0 && (
          <>
            <FormControl size="small" fullWidth sx={{ mt: 0.5 }}>
              <InputLabel>{t("videoGenerator.speakLine.voice")}</InputLabel>
              <Select
                value={voiceId}
                label={t("videoGenerator.speakLine.voice")}
                disabled={busy}
                onChange={(e) => setVoiceId(e.target.value)}
              >
                {voices.map((c) => (
                  <MenuItem key={c.voice_id} value={c.voice_id}>{c.display_name || c.filename}</MenuItem>
                ))}
              </Select>
            </FormControl>
            <TextField
              size="small"
              multiline
              minRows={2}
              maxRows={5}
              label={t("videoGenerator.speakLine.line")}
              value={text}
              disabled={busy}
              onChange={(e) => setText(e.target.value)}
            />
            <Box sx={{ display: "flex", gap: 1 }}>
              <ActionButton kind="primary" loading={busy} disabled={!text.trim() || !voiceId} onClick={speak}>
                {t("videoGenerator.speakLine.render")}
              </ActionButton>
              {busy && (
                <ActionButton onClick={() => abortRef.current?.abort()}>
                  {t("videoGenerator.speakLine.cancel")}
                </ActionButton>
              )}
            </Box>
          </>
        )}
        {error && <Alert severity="error" sx={{ whiteSpace: "pre-wrap" }}>{error}</Alert>}
        {take && (
          <Box sx={{ display: "flex", flexDirection: "column", gap: 0.75 }}>
            <Box
              component="audio"
              controls
              preload="metadata"
              src={`${API_BASE}/files/document/${take.documentId}/download`}
              sx={{ width: "100%", height: 32 }}
            />
            {clipSeconds ? (
              <Typography variant="caption" color={over > 0.05 ? "warning.main" : "text.secondary"}>
                {lengthNote()}
              </Typography>
            ) : null}
            {inUse ? (
              <Hint>{t("videoGenerator.speakLine.inUse")}</Hint>
            ) : (
              <Box>
                <ActionButton onClick={() => onSpoken(guideFromTake(take, guideName(take.voiceLabel)))}>
                  {t("videoGenerator.speakLine.use")}
                </ActionButton>
              </Box>
            )}
          </Box>
        )}
      </DialogContent>
      <DialogActions>
        <ActionButton onClick={onClose}>{t("videoGenerator.speakLine.close")}</ActionButton>
      </DialogActions>
    </Dialog>
  );
};

export default SpeakLineDialog;
