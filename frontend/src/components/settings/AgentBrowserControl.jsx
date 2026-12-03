// The agent's browser (Settings > Chat): whether the Chromium build this
// Playwright launches is on the machine, and the Install that is the only way
// it gets here. Opening a page never downloads it.
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Line, Hint, StatusPill, ActionButton } from "./ui";
import { getAgentBrowserStatus, installAgentBrowser } from "../../api/settingsService";
import { offerNetworkAccess } from "../../api/networkAccess";
import { useUiTranslation } from "../../i18n";

const AgentBrowserControl = ({ showMessage }) => {
  const { t } = useUiTranslation();
  const [status, setStatus] = useState(null);
  const timer = useRef(null);

  const load = useCallback(async () => {
    try {
      setStatus(await getAgentBrowserStatus());
    } catch {
      setStatus(null);
    }
  }, []);

  useEffect(() => {
    load();
    return () => clearTimeout(timer.current);
  }, [load]);

  const running = status?.install?.state === "running";
  useEffect(() => {
    if (!running) return undefined;
    timer.current = setTimeout(load, 2000);
    return () => clearTimeout(timer.current);
  }, [running, status, load]);

  const install = async () => {
    try {
      setStatus(await installAgentBrowser());
    } catch (e) {
      // Refused by Network Access: the notice offers to turn it on and retries.
      if (offerNetworkAccess(e, install)) return;
      showMessage?.(t("settingsSections.agentBrowser.installStartFailed", { error: e.message || e }), "error");
    }
  };

  if (!status) return null;
  const job = status.install || {};
  const names = { browser: status.browser, version: status.playwright };
  const size = t("settingsSections.agentBrowser.size", { size: status.size_mb });

  if (status.installed) {
    return (
      <Line>
        <StatusPill
          label={t("settingsSections.agentBrowser.installed")}
          tone="ok"
          tooltip={t("settingsSections.agentBrowser.installedTooltip", names)}
        />
      </Line>
    );
  }
  if (!status.playwright) {
    return (
      <Line>
        <StatusPill label={t("settingsSections.agentBrowser.unavailable")} tone="warn" tooltip={status.problem || ""} />
      </Line>
    );
  }
  return (
    <Line>
      {running ? (
        <StatusPill
          label={
            job.progress != null
              ? t("settingsSections.agentBrowser.installingPercent", { percent: job.progress })
              : t("settingsSections.agentBrowser.installing")
          }
          tone="info"
          tooltip={t("settingsSections.agentBrowser.installedTooltip", names)}
        />
      ) : (
        <StatusPill
          label={t("settingsSections.agentBrowser.notInstalled")}
          tone="warn"
          tooltip={status.problem || t("settingsSections.agentBrowser.installedTooltip", names)}
        />
      )}
      {!running && (
        <ActionButton
          onClick={install}
          tooltip={t("settingsSections.agentBrowser.downloadTooltip", { ...names, size, host: status.download_host })}
        >
          {t("settingsSections.agentBrowser.install", { size })}
        </ActionButton>
      )}
      {job.state === "failed" && <Hint>{t("settingsSections.agentBrowser.installFailed", { error: job.error })}</Hint>}
    </Line>
  );
};

export default AgentBrowserControl;
