// Says which voice spoke when it was not the one picked, and why, with the
// press that gets the picked voice: install it, or start the plugin that speaks it.

import React, { useState } from "react";
import PropTypes from "prop-types";
import { Alert, Button, CircularProgress } from "@mui/material";
import { useVoice } from "../../contexts/VoiceContext";
import { useDownloadStatus, useInstallThen } from "../../stores/useModelDownloadsStore";
import { startPlugin } from "../../api/pluginsService";
import { useUiTranslation } from "../../i18n";

const VoiceSubstitutionNotice = ({ sx }) => {
  const { t } = useUiTranslation();
  const { voiceSubstitution: note, clearVoiceSubstitution, availableVoices = [], refreshVoices } = useVoice() || {};
  const download = useDownloadStatus("voice");
  const [starting, setStarting] = useState(false);
  const [problem, setProblem] = useState(null);
  const install = useInstallThen({
    isReady: (item) => {
      const listed = availableVoices.find((v) => v.id === item.key);
      // Kokoro's list does not hold Piper voices: the download's end decides.
      return listed ? listed.available !== false : undefined;
    },
    reload: () => refreshVoices?.(),
  });
  if (!note) return null;

  const names = { picked: note.picked_name || note.picked, used: note.used_name || note.used || "" };
  const installing = Boolean(install.waiting);
  const percent = download?.is_downloading ? Math.round(download.progress || 0) : 0;

  const installPicked = () => {
    setProblem(null);
    install.start(
      {
        kind: "voice",
        key: note.install.voice_id,
        name: names.picked,
        body: { model_type: "piper", model_id: note.install.voice_id },
      },
      {
        then: () => {
          refreshVoices?.().catch(() => {});
          clearVoiceSubstitution?.(false);
        },
        failed: (message) =>
          setProblem(
            message
              ? t("voice.substitution.installFailed", { name: names.picked, error: message })
              : t("voice.substitution.installNotReady", { name: names.picked }),
          ),
      },
    );
  };
  const startAudioFoundry = async () => {
    setProblem(null);
    setStarting(true);
    try {
      await startPlugin("audio_foundry");
      await refreshVoices?.();
      clearVoiceSubstitution?.(false);
    } catch (error) {
      setProblem(t("voice.substitution.startFailed", { error: error?.message || "" }));
    } finally {
      setStarting(false);
    }
  };

  let action = null;
  if (note.install?.type === "piper") {
    action = (
      <Button
        color="inherit"
        size="small"
        onClick={installPicked}
        disabled={installing}
        startIcon={installing ? <CircularProgress size={14} color="inherit" /> : undefined}
      >
        {installing
          ? t("voice.substitution.installing", { percent })
          : t("voice.substitution.install", { name: names.picked })}
      </Button>
    );
  } else if (note.install?.type === "plugin") {
    action = (
      <Button
        color="inherit"
        size="small"
        onClick={startAudioFoundry}
        disabled={starting}
        startIcon={starting ? <CircularProgress size={14} color="inherit" /> : undefined}
      >
        {starting ? t("voice.substitution.starting") : t("voice.substitution.startAudioFoundry")}
      </Button>
    );
  }

  return (
    <Alert
      severity="info"
      data-testid="voice-substitution"
      action={action}
      onClose={() => clearVoiceSubstitution?.()}
      sx={{ py: 0, fontSize: "0.75rem", alignItems: "center", ...sx }}
    >
      {problem || t(`voice.substitution.${note.reason}`, names)}
    </Alert>
  );
};

VoiceSubstitutionNotice.propTypes = { sx: PropTypes.object };

export default VoiceSubstitutionNotice;
