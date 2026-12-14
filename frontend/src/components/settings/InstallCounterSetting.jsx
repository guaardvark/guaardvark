// frontend/src/components/settings/InstallCounterSetting.jsx
import React, { useEffect, useState } from "react";
import { Box } from "@mui/material";
import { forgetInstallCounter, getInstallCounter, setInstallCounter } from "../../api/settingsService";
import { ActionButton, Cluster, Hint, Line, SettingChip, StatusPill } from "./ui";
import { useUiTranslation } from "../../i18n";

const payloadOf = (result) => result?.data ?? result ?? {};

const OUTCOME_TONE = {
  counted: "ok",
  already_counted: "ok",
  forgotten: "ok",
  off: "neutral",
  nothing_to_forget: "neutral",
  refused: "warn",
  network_error: "warn",
  server_error: "error",
};

/**
 * Settings → Data: Count this install (backend/services/install_counter.py).
 * Off unless the person turns it on. The body a count sends is shown as it is
 * sent, before anything is sent; turning it on sends today's count at once and
 * the result is shown here. Forget turns it off and asks the server to delete
 * this install's counts.
 */
const InstallCounterSetting = ({ showMessage }) => {
  const { t } = useUiTranslation();
  const [state, setState] = useState(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let alive = true;
    getInstallCounter().then((result) => {
      if (!alive || result?.error) return;
      setState(payloadOf(result));
    });
    return () => {
      alive = false;
    };
  }, []);

  const outcomeText = (outcome) =>
    outcome?.code ? t(`settingsSections.installCounter.outcome.${outcome.code}`, { host: state?.host }) : "";

  const apply = async (call) => {
    setSaving(true);
    const result = await call();
    setSaving(false);
    const next = payloadOf(result);
    if (result?.error || typeof next.enabled !== "boolean") {
      showMessage?.(t("settingsSections.installCounter.notSaved"), "error");
      return;
    }
    setState(next);
    const tone = OUTCOME_TONE[next.result?.code] || "neutral";
    showMessage?.(outcomeText(next.result), tone === "ok" || tone === "neutral" ? "success" : "warning");
  };

  const on = !!state?.enabled;
  const shown = state?.result || state?.last_outcome;
  const body = state?.payload ? JSON.stringify(state.payload, null, 2) : "";

  return (
    <Cluster
      label={t("settingsSections.installCounter.label")}
      help={t("settingsSections.installCounter.help", { host: state?.host || "count.guaardvark.com" })}
    >
      <Line>
        <SettingChip
          label={t("settingsSections.installCounter.chip")}
          on={on}
          onToggle={(next) => apply(() => setInstallCounter(next))}
          disabled={!state || saving}
          tooltip={t("settingsSections.installCounter.chipTooltip")}
          testId="install-counter-setting"
        />
        {state?.has_id && (
          <ActionButton
            onClick={() => apply(forgetInstallCounter)}
            disabled={saving}
            tooltip={t("settingsSections.installCounter.forgetTooltip")}
            data-testid="install-counter-forget"
          >
            {t("settingsSections.installCounter.forget")}
          </ActionButton>
        )}
        {shown?.code && (
          <StatusPill
            label={outcomeText(shown)}
            tone={OUTCOME_TONE[shown.code] || "neutral"}
            tooltip={shown.at || ""}
          />
        )}
      </Line>
      {body && (
        <>
          <Hint>{t("settingsSections.installCounter.whatIsSent")}</Hint>
          <Box
            component="pre"
            data-testid="install-counter-payload"
            sx={{ m: 0, p: 1, fontSize: 12, fontFamily: "monospace", borderRadius: 1, bgcolor: "action.hover", overflowX: "auto" }}
          >
            {body}
          </Box>
          {!state?.has_id && <Hint>{t("settingsSections.installCounter.idLater")}</Hint>}
        </>
      )}
    </Cluster>
  );
};

export default InstallCounterSetting;
