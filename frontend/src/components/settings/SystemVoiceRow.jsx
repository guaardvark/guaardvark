// frontend/src/components/settings/SystemVoiceRow.jsx
// The machine-wide system voice, shown and set from Settings → Voice. It is
// separate from the reply voice above it, which belongs to this browser:
// nothing here changes unless one of the two buttons is pressed.

import React, { useCallback, useEffect, useState } from "react";
import PropTypes from "prop-types";
import { Box, Typography } from "@mui/material";
import { ActionButton } from "./ui";
import { getSystemVoice, setSystemVoice } from "../../api/savedVoicesService";
import { systemVoiceIdFor } from "../../config/voiceDefaults";
import { useUiTranslation } from "../../i18n";

const errorText = (err) => {
  const sent = err?.response?.data?.error;
  return (typeof sent === "string" && sent) || err?.message || String(err);
};

/**
 * @param {object} [replyVoice] the /voice/voices entry chosen as this
 *   browser's reply voice; offered as the system voice when Audio Foundry
 *   speaks it.
 */
const SystemVoiceRow = ({ replyVoice }) => {
  const { t } = useUiTranslation();
  // null until GET /audio-foundry/system-voice answers.
  const [current, setCurrent] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [saveError, setSaveError] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (isCurrent = () => true) => {
    try {
      const data = await getSystemVoice();
      if (!isCurrent()) return;
      setCurrent(data || {});
      setLoadError(null);
    } catch (err) {
      if (isCurrent()) setLoadError(errorText(err));
    }
  }, []);

  useEffect(() => {
    let mounted = true;
    load(() => mounted);
    return () => { mounted = false; };
  }, [load]);

  const choose = async (voiceId) => {
    setBusy(true);
    setSaveError(null);
    try {
      setCurrent((await setSystemVoice(voiceId)) || {});
      setLoadError(null);
    } catch (err) {
      setSaveError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const offered = systemVoiceIdFor(replyVoice);
  const canUse = Boolean(offered) && current !== null && offered !== current.voice;

  let status = "";
  if (loadError && current === null) {
    status = t("settingsSections.voice.systemVoiceLoadFailed", { error: loadError });
  } else if (current !== null) {
    status = current.voice
      ? t("settingsSections.voice.systemVoice", { name: current.label || current.voice })
      : t("settingsSections.voice.systemVoiceNone");
  }

  return (
    <Box sx={{ mt: 1 }}>
      <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap", minHeight: 30 }}>
        <Typography variant="body2" sx={{ color: "text.primary", fontSize: "0.75rem" }}>
          {status}
        </Typography>
        {canUse && (
          <ActionButton onClick={() => choose(offered)} loading={busy}>
            {t("settingsSections.voice.systemVoiceUse", { name: replyVoice.name || replyVoice.id })}
          </ActionButton>
        )}
        {current?.voice && (
          <ActionButton onClick={() => choose("")} disabled={busy}>
            {t("settingsSections.voice.systemVoiceClear")}
          </ActionButton>
        )}
      </Box>
      <Typography variant="caption" sx={{ color: "text.secondary", display: "block" }}>
        {t("settingsSections.voice.systemVoiceHelp")}
      </Typography>
      {saveError && (
        <Typography variant="caption" sx={{ color: "error.main", display: "block" }}>
          {t("settingsSections.voice.systemVoiceSaveFailed", { error: saveError })}
        </Typography>
      )}
    </Box>
  );
};

SystemVoiceRow.propTypes = {
  replyVoice: PropTypes.shape({
    id: PropTypes.string,
    name: PropTypes.string,
    engine: PropTypes.string,
    available: PropTypes.bool,
  }),
};

export default SystemVoiceRow;
