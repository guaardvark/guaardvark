// The search reranker (Settings > Knowledge): whether it is installed, and the
// Install that is the only way its weights reach this machine. Searches run
// without reranking until it is installed; they never download it themselves.
// Where it would be too slow to help, the server says it is not offered and
// nothing is shown, the heading included.
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Cluster, Line, Hint, StatusPill, ActionButton } from "./ui";
import { getRerankerStatus, installReranker } from "../../api/settingsService";
import { offerNetworkAccess } from "../../api/networkAccess";
import { useUiTranslation } from "../../i18n";
import { useOwnInstall } from "../../stores/useModelDownloadsStore";

const RerankerInstall = ({ status, load, setStatus, showMessage }) => {
  const { t } = useUiTranslation();
  const timer = useRef(null);
  const running = status?.install?.state === "running";
  useOwnInstall("reranker", running, load);
  useEffect(() => {
    if (!running) return undefined;
    timer.current = setTimeout(load, 2000);
    return () => clearTimeout(timer.current);
  }, [running, status, load]);

  const install = async () => {
    try {
      setStatus(await installReranker());
    } catch (e) {
      if (offerNetworkAccess(e, install)) return;
      showMessage?.(t("settingsSections.reranker.installStartFailed", { error: e.message || e }), "error");
    }
  };

  const size = status.size_gb ? t("settingsSections.reranker.size", { size: status.size_gb }) : "";
  const job = status.install || {};

  if (!status.enabled) {
    return (
      <Line>
        <StatusPill label={t("settingsSections.reranker.off")} tooltip={t("settingsSections.reranker.offTooltip")} />
      </Line>
    );
  }
  if (status.installed) {
    return (
      <Line>
        <StatusPill label={t("settingsSections.reranker.installed")} tone="ok" tooltip={status.model} />
        {status.load_error && <Hint>{t("settingsSections.reranker.loadFailed", { error: status.load_error })}</Hint>}
      </Line>
    );
  }
  return (
    <Line>
      {running ? (
        <StatusPill
          label={job.progress != null ? t("settingsSections.reranker.installingPercent", { percent: job.progress }) : t("settingsSections.reranker.installingGb", { size: job.downloaded_gb })}
          tone="info"
          tooltip={status.model}
        />
      ) : (
        <StatusPill label={t("settingsSections.reranker.notInstalled")} tone="warn" tooltip={status.model} />
      )}
      {!running && (
        <ActionButton
          onClick={install}
          tooltip={
            size
              ? t("settingsSections.reranker.downloadTooltipWithSize", { model: status.model, size })
              : t("settingsSections.reranker.downloadTooltip", { model: status.model })
          }
        >
          {size ? t("settingsSections.reranker.installWithSize", { size }) : t("settingsSections.reranker.install")}
        </ActionButton>
      )}
      {running && status.libraries_gb > 0 && <Hint>{t("settingsSections.gettingLibraries")}</Hint>}
      {job.state === "failed" && <Hint>{t("settingsSections.reranker.installFailed", { error: job.error })}</Hint>}
    </Line>
  );
};

const RerankerControl = ({ showMessage, label, help }) => {
  const [status, setStatus] = useState(null);

  const load = useCallback(async () => {
    try {
      setStatus(await getRerankerStatus());
    } catch {
      setStatus(null);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  if (!status || status.offered === false) return null;
  const control = <RerankerInstall status={status} load={load} setStatus={setStatus} showMessage={showMessage} />;
  return label ? (
    <Cluster label={label} help={help}>
      {control}
    </Cluster>
  ) : (
    control
  );
};

export default RerankerControl;
