// frontend/src/components/settings/SingInVoiceSetting.jsx
// Settings → Voice: the switch for the experimental "Sing it in my voice"
// (backend/services/sing_in_voice.py). Off, the Audio Studio shows nothing of
// it and the backend refuses to start a job.

import React, { useEffect, useState } from "react";
import { Box, Typography } from "@mui/material";
import { SettingChip } from "./ui";
import { getSingSetting, setSingSetting } from "../../api/singInVoiceService";
import { useUiTranslation } from "../../i18n";

const SingInVoiceSetting = () => {
  const { t } = useUiTranslation();
  // null until GET /audio-foundry/sing/setting answers.
  const [on, setOn] = useState(null);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    getSingSetting()
      .then((data) => { if (alive) setOn(Boolean(data?.enabled)); })
      .catch(() => { /* backend unreachable: the chip stays disabled */ });
    return () => { alive = false; };
  }, []);

  const toggle = async (next) => {
    setSaving(true);
    setFailed(false);
    try {
      const data = await setSingSetting(next);
      setOn(Boolean(data?.enabled));
    } catch (_) {
      setFailed(true);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Box sx={{ mt: 1 }}>
      <SettingChip
        label={t("settingsSections.voice.singChip")}
        on={Boolean(on)}
        onToggle={toggle}
        disabled={on === null || saving}
        testId="sing-in-voice-setting"
      />
      <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 0.5 }}>
        {t("settingsSections.voice.singHelp")}
      </Typography>
      {failed && (
        <Typography variant="caption" sx={{ color: "error.main", display: "block" }}>
          {t("settingsSections.voice.singNotSaved")}
        </Typography>
      )}
    </Box>
  );
};

export default SingInVoiceSetting;
