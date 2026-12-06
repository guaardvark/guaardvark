// frontend/src/components/settings/RemoteAccessSection.jsx
/* eslint-env browser */

import React, { useCallback, useEffect, useRef, useState } from "react";
import PropTypes from "prop-types";
import { Alert } from "@mui/material";
import { useNavigate } from "react-router-dom";

import {
  REMOTE_ACCESS_PATH,
  getRemoteAccessStatus,
  turnRemoteAccessOff,
  turnRemoteAccessOn,
} from "../../api/remoteAccess";
import { ActionButton, Hint, Line, SettingChip, SettingsPanel } from "./ui";
import { useUiTranslation } from "../../i18n";

const K = "remoteAccess.settings";
const E = "remoteAccess.errors";

/**
 * Settings → Remote Access: the switch for the remote_access plugin, which lets
 * the phone app use this machine. Off (a fresh install) nothing of it runs. The
 * switch shows whether the service answers, and works only in a browser on the
 * machine itself, where phones are paired.
 */
export default function RemoteAccessSection({ showMessage }) {
  const { t } = useUiTranslation();
  const navigate = useNavigate();
  const [status, setStatus] = useState(null);
  const [failure, setFailure] = useState(null);
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);
  const alive = useRef(true);

  const refresh = useCallback(async () => {
    const r = await getRemoteAccessStatus();
    if (!alive.current) return;
    if (r.status) {
      setStatus(r.status);
      setFailure(null);
    } else {
      setFailure(r.failure || t(`${E}.noAnswer`));
    }
  }, [t]);

  useEffect(() => {
    alive.current = true;
    refresh();
    return () => {
      alive.current = false;
    };
  }, [refresh]);

  const toggle = async (next) => {
    setBusy(next ? "on" : "off");
    setError(null);
    try {
      if (next) {
        const r = await turnRemoteAccessOn(() => alive.current);
        if (!alive.current) return;
        if (r.status) setStatus(r.status);
        if (r.timedOut) setError(t(`${E}.didNotTurnOn`, { reason: t(`${E}.startTimedOut`) }));
        else showMessage?.(t(`${K}.turnedOn`), "success");
      } else {
        const r = await turnRemoteAccessOff();
        if (!alive.current) return;
        if (r.status) setStatus(r.status);
        showMessage?.(t(`${K}.turnedOff`), "info");
      }
    } catch (e) {
      if (!alive.current) return;
      const reason = e?.message || t(`${E}.startRefused`);
      setError(t(next ? `${E}.didNotTurnOn` : `${E}.didNotTurnOff`, { reason }));
      refresh();
    } finally {
      if (alive.current) setBusy(null);
    }
  };

  const here = Boolean(status?.at_machine);
  const on = Boolean(status?.running);
  const state = busy === "on" ? t(`${K}.turningOn`) : busy === "off" ? t(`${K}.turningOff`) : on ? t(`${K}.on`) : t(`${K}.off`);

  return (
    <SettingsPanel id="settings-remote-access" title={t("remoteAccess.title")} help={t(`${K}.help`)}>
      {!status && !failure && <Hint>{t(`${K}.reading`)}</Hint>}
      {!status && failure && <Alert severity="warning" sx={{ py: 0.25 }}>{failure}</Alert>}
      {status && !here && (
        <Hint>
          {status.machine ? t(`${K}.atMachineOnly`, { machine: status.machine }) : t(`${K}.atMachineOnlyUnnamed`)}
        </Hint>
      )}
      {status && here && (
        <>
          <Line>
            <SettingChip
              label={t(`${K}.switch`)}
              on={on}
              onToggle={toggle}
              disabled={Boolean(busy)}
              tooltip={t(`${K}.switchTooltip`)}
              testId="remote-access-switch"
            />
            {on && !busy && (
              <ActionButton onClick={() => navigate(REMOTE_ACCESS_PATH)} data-testid="remote-access-pair">
                {t(`${K}.pair`)}
              </ActionButton>
            )}
          </Line>
          <Hint>{state}</Hint>
        </>
      )}
      {error && (
        <Alert severity="error" sx={{ py: 0.25 }} onClose={() => setError(null)}>
          {error}
        </Alert>
      )}
    </SettingsPanel>
  );
}

RemoteAccessSection.propTypes = {
  // (text, severity) → shows a short confirmation; optional.
  showMessage: PropTypes.func,
};
