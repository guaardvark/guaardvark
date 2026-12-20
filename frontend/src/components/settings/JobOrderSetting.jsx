// frontend/src/components/settings/JobOrderSetting.jsx
import React, { useEffect, useState } from "react";
import { Box, Slider, Typography } from "@mui/material";
import { getJobPriority, setJobOrderMode } from "../../api/settingsService";
import { Cluster } from "./ui";
import { useUiTranslation } from "../../i18n";

// Left to right: each queue in its own order, a ranked line, a ranked line that also pauses background work for chat.
export const JOB_ORDER_MODES = ["fifo", "balanced", "interactive"];

const readMode = (result) => {
  const data = result?.data ?? result;
  if (JOB_ORDER_MODES.includes(data?.job_order_mode)) return data.job_order_mode;
  if (typeof data?.job_priority_enabled === "boolean") return data.job_priority_enabled ? "interactive" : "fifo";
  return null;
};

/**
 * Settings → General: the job order (backend/services/job_arbiter.py) as a three-step slider.
 * First come, first served keeps every queue's own order; Balanced ranks waiting GPU work by
 * class; Interactive first does the same and also pauses background work while you chat.
 */
const JobOrderSetting = ({ showMessage }) => {
  const { t } = useUiTranslation();
  const [mode, setMode] = useState("balanced");
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let alive = true;
    getJobPriority().then((result) => {
      if (!alive) return;
      const stored = readMode(result);
      if (stored) setMode(stored);
      setLoaded(true);
    });
    return () => {
      alive = false;
    };
  }, []);

  const save = async (next) => {
    if (next === mode) return;
    const previous = mode;
    setMode(next);
    setSaving(true);
    const result = await setJobOrderMode(next);
    setSaving(false);
    const stored = readMode(result);
    if (result?.error || !stored) {
      setMode(previous);
      showMessage?.(t("settingsSections.jobOrder.notSaved"), "error");
      return;
    }
    setMode(stored);
    showMessage?.(t(`settingsSections.jobOrder.saved.${stored}`), "success");
  };

  const marks = JOB_ORDER_MODES.map((m, i) => ({ value: i, label: t(`settingsSections.jobOrder.mode.${m}`) }));

  return (
    <Cluster label={t("settingsSections.jobOrder.label")} help={t("settingsSections.jobOrder.help")}>
      <Box sx={{ px: 2, maxWidth: 520 }}>
        <Slider
          value={JOB_ORDER_MODES.indexOf(mode)}
          min={0}
          max={2}
          step={1}
          marks={marks}
          disabled={!loaded || saving}
          onChange={(_, v) => setMode(JOB_ORDER_MODES[v])}
          onChangeCommitted={(_, v) => save(JOB_ORDER_MODES[v])}
          getAriaValueText={(v) => t(`settingsSections.jobOrder.mode.${JOB_ORDER_MODES[v]}`)}
          aria-label={t("settingsSections.jobOrder.label")}
          data-testid="job-order-setting"
          sx={{
            "& .MuiSlider-markLabel": { fontSize: "0.75rem" },
            // the end labels sit inside the track's ends instead of centered on them, so none is cut off
            '& .MuiSlider-markLabel[data-index="0"]': { transform: "translateX(0%)" },
            '& .MuiSlider-markLabel[data-index="2"]': { transform: "translateX(-100%)" },
          }}
        />
      </Box>
      <Typography variant="caption" sx={{ color: "text.secondary", maxWidth: 560 }} data-testid="job-order-explain">
        {t(`settingsSections.jobOrder.explain.${mode}`)}
      </Typography>
    </Cluster>
  );
};

export default JobOrderSetting;
