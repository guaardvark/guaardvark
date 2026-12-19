// frontend/src/components/jobs/NightShiftStrip.jsx
//
// The night shift in one line over the job list: its hours, its pause switch
// and why nothing is starting right now (backend/services/night_shift.py
// decides; this shows it), with what the last shift did underneath.
import React, { useEffect, useState } from "react";
import PropTypes from "prop-types";
import { Alert, Box, Stack, Typography } from "@mui/material";
import SettingChip from "../settings/ui/SettingChip";
import StatusPill from "../settings/ui/StatusPill";
import NightShiftSummary from "./NightShiftSummary";
import { setNightShiftPaused, setNightShiftWindow } from "../../api/nightShiftService";
import { useUiTranslation } from "../../i18n";

const TimeField = ({ label, value, onCommit, testId }) => {
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  return (
    <Box
      component="input"
      type="time"
      aria-label={label}
      data-testid={testId}
      value={draft}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={() => draft && draft !== value && onCommit(draft)}
      onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
      sx={(theme) => ({
        font: "inherit",
        fontSize: "0.8rem",
        fontWeight: 600,
        color: "text.primary",
        bgcolor: "action.hover",
        border: `1px solid ${theme.palette.divider}`,
        borderRadius: "6px",
        px: 0.75,
        py: 0.25,
        colorScheme: theme.palette.mode,
      })}
    />
  );
};

TimeField.propTypes = {
  label: PropTypes.string.isRequired,
  value: PropTypes.string.isRequired,
  onCommit: PropTypes.func.isRequired,
  testId: PropTypes.string,
};

const NightShiftStrip = ({ status, error, act, titleOf }) => {
  const { t } = useUiTranslation();
  if (!status) {
    return error ? <Alert severity="error" sx={{ mb: 1.5 }}>{t("jobs.nightShift.loadFailed", { error })}</Alert> : null;
  }

  const { window: hours, paused, hold, away_minutes: awayMinutes } = status;
  const count = status.waiting?.length || 0;
  const state = paused
    ? { tone: "warn", label: t("jobs.nightShift.state.paused") }
    : count === 0
      ? { tone: "neutral", label: t("jobs.nightShift.state.empty") }
      : hold
        ? { tone: "info", label: t("jobs.nightShift.state.holding") }
        : { tone: "ok", label: t("jobs.nightShift.state.ready") };

  return (
    <Box data-testid="night-shift-strip" sx={{ mb: 1.5 }}>
      <Stack direction="row" useFlexGap spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
        <Typography variant="body2" sx={{ fontWeight: 600 }}>{t("jobs.nightShift.title")}</Typography>
        <TimeField
          label={t("jobs.nightShift.windowStart")}
          value={hours.start}
          testId="night-shift-start"
          onCommit={(start) => act(() => setNightShiftWindow(start, hours.end))}
        />
        <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("jobs.nightShift.to")}</Typography>
        <TimeField
          label={t("jobs.nightShift.windowEnd")}
          value={hours.end}
          testId="night-shift-end"
          onCommit={(end) => act(() => setNightShiftWindow(hours.start, end))}
        />
        <SettingChip
          label={paused ? t("jobs.nightShift.pauseChip") : t("jobs.nightShift.runningChip")}
          on={Boolean(paused)}
          actionOn={t("settings.ui.resume")}
          actionOff={t("settings.ui.pause")}
          onToggle={(next) => act(() => setNightShiftPaused(next))}
          tooltip={t("jobs.nightShift.pauseHelp")}
          testId="night-shift-pause"
        />
        <StatusPill label={state.label} tone={state.tone} />
        {hold && count > 0 ? (
          <Typography variant="caption" data-testid="night-shift-hold" sx={{ color: "text.secondary" }}>
            {t("jobs.nightShift.holdReason", { reason: hold })}
          </Typography>
        ) : (
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {t("jobs.nightShift.rule", { minutes: awayMinutes })}
          </Typography>
        )}
        {!status.desktop_idle_available && (
          <Typography variant="caption" sx={{ color: "warning.main" }}>{t("jobs.nightShift.noDesktopIdle")}</Typography>
        )}
      </Stack>
      {error && <Alert severity="error" sx={{ mt: 1 }}>{t("jobs.nightShift.loadFailed", { error })}</Alert>}
      <Box sx={{ mt: 1 }}>
        <NightShiftSummary shift={status.shift} titleOf={titleOf} limit={3} />
      </Box>
    </Box>
  );
};

NightShiftStrip.propTypes = {
  status: PropTypes.object,
  error: PropTypes.string,
  act: PropTypes.func.isRequired,
  titleOf: PropTypes.func,
};

export default NightShiftStrip;
