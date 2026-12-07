// The saved voices in the Audio Studio: record one, import one, pick one for
// this voiceover, rename it, make it the system voice, or make it the voice a
// language is spoken in when no voice is picked.
//
// A saved voice is a reference clip with consent recorded; a clip without it
// is listed under "Manage imported clips" (VoiceClipManager), not here.
// Withdrawing consent or deleting the clip there removes the voice from every
// picker in the app.
import React, { useCallback, useEffect, useState } from "react";
import PropTypes from "prop-types";
import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Menu,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import { Mic as MicIcon, UploadFile as UploadIcon } from "@mui/icons-material";

import { voiceClipAudioUrl } from "../../api/audioFoundryService";
import {
  getSystemVoice,
  renameVoice,
  savedVoicesOf,
  setLanguageDefault,
  setSystemVoice,
} from "../../api/savedVoicesService";
import { updateVoiceSettings } from "../../config/voiceDefaults";
import { formatUiError } from "../../utils/uiError";
import { ActionButton, StatusPill } from "../settings/ui";
import { useUiTranslation } from "../../i18n";
import VoiceRecorderDialog from "./VoiceRecorderDialog";

const sameClip = (a, b) => Boolean(a && b) && (a.filename || a.id) === (b.filename || b.id);

const MyVoices = ({ clips, selected, statement, importing, languages, onUse, onImportFile, onSaved, onChanged }) => {
  const { t } = useUiTranslation();
  // The row whose "Default for a language" menu is open: {voice, anchor}.
  const [languageMenu, setLanguageMenu] = useState(null);
  const [recording, setRecording] = useState(false);
  const [systemVoice, setSystemVoiceState] = useState("");
  const [renaming, setRenaming] = useState(null);
  const [newName, setNewName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const voices = savedVoicesOf(clips);

  const loadSystemVoice = useCallback(() => {
    getSystemVoice()
      .then((data) => setSystemVoiceState(data?.voice || ""))
      .catch(() => { /* backend unreachable: no voice is marked */ });
  }, []);
  // Read again when the list changes: a deleted voice stops being the system voice.
  useEffect(() => { loadSystemVoice(); }, [loadSystemVoice, clips]);

  const fail = (err, fallback) =>
    setError(formatUiError(err?.response?.data?.error) || err?.message || fallback);

  const chooseSystemVoice = async (voiceId) => {
    setBusy(true);
    setError(null);
    try {
      const data = await setSystemVoice(voiceId);
      setSystemVoiceState(data?.voice || "");
      // Spoken replies in this browser follow at once; with no system voice
      // the browser keeps the voice it had.
      if (voiceId) updateVoiceSettings({ voice: voiceId });
    } catch (err) {
      fail(err, t("audio.myVoices.systemFailed"));
    } finally {
      setBusy(false);
    }
  };

  const languageName = (code) =>
    t(`audio.languages.${code}`, { defaultValue: (languages || []).find((l) => l.code === code)?.label || code });

  const chooseLanguageDefault = async (voice, code) => {
    setLanguageMenu(null);
    setBusy(true);
    setError(null);
    try {
      await setLanguageDefault(voice, code, !(voice.default_for || []).includes(code));
      onChanged?.();
    } catch (err) {
      fail(err, t("audio.myVoices.languageDefaultFailed"));
    } finally {
      setBusy(false);
    }
  };

  const rename = async () => {
    setBusy(true);
    setError(null);
    try {
      await renameVoice(renaming, newName.trim());
      setRenaming(null);
      onChanged?.();
    } catch (err) {
      fail(err, t("audio.myVoices.renameFailed"));
      setRenaming(null);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Stack spacing={1}>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 1 }}>
        <Typography variant="subtitle2" sx={{ fontWeight: "bold", flexGrow: 1 }}>
          {t("audio.myVoices.title")}
        </Typography>
        <Button size="small" variant="outlined" startIcon={<MicIcon />} onClick={() => setRecording(true)}>
          {t("audio.myVoices.record")}
        </Button>
        <Button size="small" variant="outlined" component="label" startIcon={<UploadIcon />} disabled={importing}>
          {importing ? t("audio.voice.importing") : t("audio.myVoices.import")}
          <input
            hidden
            type="file"
            accept="audio/*,.wav,.mp3,.ogg,.flac,.m4a"
            onChange={(e) => {
              onImportFile(e.target.files?.[0]);
              // Picking the same file again after Cancel must reopen the dialog.
              e.target.value = "";
            }}
          />
        </Button>
      </Stack>

      {error && <Alert severity="error" onClose={() => setError(null)}>{error}</Alert>}

      {voices.length === 0 ? (
        <Typography variant="body2" sx={{ color: "text.secondary" }}>
          {t("audio.myVoices.empty")}
        </Typography>
      ) : (
        <Stack spacing={0.75} sx={{ maxHeight: 220, overflowY: "auto", pr: 0.5 }}>
          {voices.map((voice) => {
            const isSystem = systemVoice === voice.voice_id;
            const isSelected = sameClip(voice, selected);
            return (
              <Box
                key={voice.filename}
                data-testid="my-voice-row"
                sx={{
                  display: "flex",
                  flexWrap: "wrap",
                  alignItems: "center",
                  gap: 1,
                  px: 1.25,
                  py: 0.75,
                  borderRadius: "6px",
                  border: 1,
                  borderColor: isSelected ? "primary.main" : "divider",
                }}
              >
                <Box sx={{ flex: "1 1 140px", minWidth: 0 }}>
                  <Typography variant="body2" noWrap title={voice.filename} sx={{ fontWeight: "bold" }}>
                    {voice.display_name || voice.filename}
                  </Typography>
                  <Typography variant="caption" sx={{ color: "text.secondary" }}>
                    {voice.source === "recorded" ? t("audio.myVoices.recorded") : t("audio.myVoices.imported")}
                  </Typography>
                </Box>
                <audio
                  controls
                  preload="none"
                  src={voiceClipAudioUrl(voice)}
                  aria-label={t("audio.myVoices.originalClip", { name: voice.display_name || voice.filename })}
                  style={{ height: 28, width: 150 }}
                />
                {isSystem && (
                  <StatusPill label={t("audio.myVoices.systemVoice")} tone="ok" tooltip={t("audio.myVoices.systemHelp")} />
                )}
                {(voice.default_for || []).map((code) => (
                  <StatusPill
                    key={code}
                    label={t("audio.myVoices.defaultFor", { language: languageName(code) })}
                    tone="ok"
                    tooltip={t("audio.myVoices.languageDefaultHelp", { language: languageName(code) })}
                  />
                ))}
                <ActionButton kind={isSelected ? "neutral" : "primary"} disabled={isSelected} onClick={() => onUse(voice)}>
                  {isSelected ? t("audio.myVoices.inUse") : t("audio.myVoices.use")}
                </ActionButton>
                <ActionButton
                  disabled={busy}
                  tooltip={t("audio.myVoices.systemHelp")}
                  onClick={() => chooseSystemVoice(isSystem ? "" : voice.voice_id)}
                >
                  {isSystem ? t("audio.myVoices.clearSystem") : t("audio.myVoices.makeSystem")}
                </ActionButton>
                {(languages || []).length > 0 && (
                  <ActionButton
                    disabled={busy}
                    tooltip={t("audio.myVoices.languageDefaultMenuHelp")}
                    onClick={(e) => setLanguageMenu({ voice, anchor: e.currentTarget })}
                  >
                    {t("audio.myVoices.languageDefaultMenu")}
                  </ActionButton>
                )}
                <ActionButton
                  disabled={busy}
                  onClick={() => {
                    setNewName(voice.display_name || "");
                    setRenaming(voice);
                  }}
                >
                  {t("audio.myVoices.rename")}
                </ActionButton>
              </Box>
            );
          })}
        </Stack>
      )}

      <Menu
        anchorEl={languageMenu?.anchor || null}
        open={Boolean(languageMenu)}
        onClose={() => setLanguageMenu(null)}
        slotProps={{ paper: { sx: { maxHeight: 360 } } }}
      >
        {(languages || []).map((lang) => {
          const marked = (languageMenu?.voice.default_for || []).includes(lang.code);
          const holder = voices.find((v) => v !== languageMenu?.voice && (v.default_for || []).includes(lang.code));
          return (
            <MenuItem
              key={lang.code}
              selected={marked}
              onClick={() => chooseLanguageDefault(languageMenu.voice, lang.code)}
            >
              {marked
                ? t("audio.myVoices.clearDefaultFor", { language: languageName(lang.code) })
                : languageName(lang.code)}
              {holder && !marked && (
                <Typography component="span" variant="caption" sx={{ opacity: 0.6, ml: "auto", pl: 2 }}>
                  {t("audio.myVoices.defaultNow", { name: holder.display_name || holder.filename })}
                </Typography>
              )}
            </MenuItem>
          );
        })}
      </Menu>

      <VoiceRecorderDialog
        open={recording}
        statement={statement}
        onClose={() => setRecording(false)}
        onSaved={(saved) => {
          setRecording(false);
          onSaved(saved);
        }}
      />

      <Dialog open={Boolean(renaming)} onClose={busy ? undefined : () => setRenaming(null)} maxWidth="xs" fullWidth>
        <DialogTitle sx={{ fontSize: "1rem" }}>{t("audio.myVoices.renameTitle")}</DialogTitle>
        <DialogContent>
          <TextField
            autoFocus
            fullWidth
            size="small"
            margin="dense"
            label={t("audio.recorder.name")}
            value={newName}
            onChange={(e) => setNewName(e.target.value.slice(0, 60))}
            onKeyDown={(e) => { if (e.key === "Enter" && newName.trim()) rename(); }}
          />
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {t("audio.myVoices.renameKeeps")}
          </Typography>
        </DialogContent>
        <DialogActions>
          <ActionButton onClick={() => setRenaming(null)} disabled={busy}>{t("audio.clips.cancel")}</ActionButton>
          <ActionButton kind="primary" loading={busy} disabled={!newName.trim()} onClick={rename}>
            {t("audio.myVoices.rename")}
          </ActionButton>
        </DialogActions>
      </Dialog>
    </Stack>
  );
};

MyVoices.propTypes = {
  clips: PropTypes.arrayOf(PropTypes.object).isRequired,
  selected: PropTypes.object,
  statement: PropTypes.string,
  importing: PropTypes.bool,
  // Chatterbox's languages from GET /voices: [{code, label}].
  languages: PropTypes.arrayOf(PropTypes.shape({ code: PropTypes.string, label: PropTypes.string })),
  onUse: PropTypes.func.isRequired,
  onImportFile: PropTypes.func.isRequired,
  onSaved: PropTypes.func.isRequired,
  onChanged: PropTypes.func,
};

export default MyVoices;
