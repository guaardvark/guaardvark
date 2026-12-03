// frontend/src/components/settings/NetworkAccessSection.jsx
// Settings → Network Access: what this install may reach and which devices may
// use it (backend/utils/network_access.py), one of three positions, with the
// two sub-options that count only in some of them:
//   Off            this machine only (a fresh install starts here)
//   Local network  devices on the home network, no internet
//   Internet       everything; Web search (and "+ Code it runs") only here
// Trust local network counts under Local network and Internet. The switches
// show their stored value; under a mode where one does not count it is shown
// disabled and keeps its value for when it does.
/* eslint-env browser */

import React, { useCallback, useEffect, useRef, useState } from "react";
import PropTypes from "prop-types";
import { Alert, Box, Checkbox, FormControlLabel, Radio, RadioGroup, Tooltip, Typography } from "@mui/material";

import { notifySessionChanged } from "../../api/apiAuth";
import {
  NETWORK_ACCESS_MODES,
  NETWORK_ACCESS_SECTION_ID,
  notifyNetworkAccessChanged,
  onNetworkAccessChanged,
} from "../../api/networkAccess";
import { getNetworkAccess, updateNetworkAccess } from "../../api/settingsService";
import { describeChangeFailure, networkAccessModeName } from "../common/NetworkAccessNotice";
import { Hint, SettingsPanel } from "./ui";
import { useUiTranslation } from "../../i18n";

const K = "settingsAccess.networkAccess";

function ModeLabel({ name, text }) {
  return (
    <Typography component="span" variant="body2">
      <Box component="span" sx={{ fontWeight: 500 }}>{name}</Box>
      <Box component="span" sx={{ color: "text.secondary" }}>{` - ${text}`}</Box>
    </Typography>
  );
}

ModeLabel.propTypes = { name: PropTypes.string.isRequired, text: PropTypes.string.isRequired };

/** A sub-option: a checkbox with its label, and why it is disabled on hover. */
function SubOption({ label, checked, disabled, tooltip, onChange, testId, indent = 0 }) {
  const control = (
    <FormControlLabel
      sx={{ ml: indent, mr: 0, "& .MuiFormControlLabel-label": { fontSize: "0.85rem" } }}
      disabled={disabled}
      control={
        <Checkbox
          size="small"
          checked={Boolean(checked)}
          onChange={(e) => onChange(e.target.checked)}
          inputProps={{ "data-testid": testId }}
        />
      }
      label={label}
    />
  );
  return tooltip ? (
    <Tooltip title={tooltip} placement="right">
      <Box component="span" sx={{ display: "flex" }}>{control}</Box>
    </Tooltip>
  ) : (
    control
  );
}

SubOption.propTypes = {
  label: PropTypes.string.isRequired,
  checked: PropTypes.bool,
  disabled: PropTypes.bool,
  tooltip: PropTypes.string,
  onChange: PropTypes.func.isRequired,
  testId: PropTypes.string,
  indent: PropTypes.number,
};

export default function NetworkAccessSection({ showMessage }) {
  const { t } = useUiTranslation();
  const [snapshot, setSnapshot] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [saveError, setSaveError] = useState(null);
  const [busy, setBusy] = useState(null);
  const alive = useRef(true);

  const refresh = useCallback(async () => {
    try {
      const next = await getNetworkAccess();
      if (!alive.current) return;
      setSnapshot(next);
      setLoadError(null);
    } catch (error) {
      if (alive.current) setLoadError(error?.message || t(`${K}.loadFailed`));
    }
  }, [t]);

  useEffect(() => {
    alive.current = true;
    refresh();
    // The one-click button and the kill switch change it from elsewhere.
    const stop = onNetworkAccessChanged((next) => {
      if (next && typeof next.mode === "string") setSnapshot(next);
      else refresh();
    });
    return () => {
      alive.current = false;
      stop();
    };
  }, [refresh]);

  const save = async (name, changes, message) => {
    setBusy(name);
    setSaveError(null);
    try {
      const next = await updateNetworkAccess(changes);
      if (!alive.current) return;
      setSnapshot(next);
      notifyNetworkAccessChanged(next);
      // Trust local network changes what the Access panel says about this browser.
      if ("trust_local_network" in changes || "mode" in changes) notifySessionChanged();
      if (message) showMessage?.(message(next), "info");
    } catch (error) {
      if (alive.current) setSaveError(describeChangeFailure(error));
    } finally {
      if (alive.current) setBusy(null);
    }
  };

  const mode = snapshot?.mode;
  const internet = mode === "internet";
  const pinned = Boolean(snapshot?.pinned);
  const modeName = networkAccessModeName;

  const setMode = (next) => {
    if (!NETWORK_ACCESS_MODES.includes(next) || next === mode) return;
    save("mode", { mode: next }, (s) => t(`${K}.modeSet`, { mode: modeName(s?.mode || next) }));
  };

  const webSearch = Boolean(snapshot?.web_search);
  const codeItRuns = Boolean(snapshot?.model_code_network);
  const trust = Boolean(snapshot?.trust_local_network);
  const trustManageable = snapshot?.trust_local_network_manageable !== false;

  const webTooltip = internet ? t(`${K}.webSearchTooltip`) : t(`${K}.webSearchNeedsInternet`);
  const codeTooltip = !internet
    ? t(`${K}.webSearchNeedsInternet`)
    : webSearch
      ? t(`${K}.modelCodeNetworkTooltip`)
      : t(`${K}.modelCodeNetworkNeedsWeb`);
  const trustTooltip = !trustManageable
    ? snapshot?.trust_local_network_note || t(`${K}.trustNotManageable`)
    : mode === "off"
      ? t(`${K}.trustNeedsNetwork`)
      : t(`${K}.trustTooltip`);

  return (
    <SettingsPanel id={NETWORK_ACCESS_SECTION_ID} title={t(`${K}.title`)} help={t(`${K}.help`)}>
      {loadError && !snapshot && <Alert severity="error" sx={{ py: 0.25 }}>{loadError}</Alert>}
      {!snapshot && !loadError && <Hint>{t(`${K}.loading`)}</Hint>}
      {snapshot && (
        <Box sx={{ display: "flex", flexDirection: "column", gap: 0.25 }}>
          <RadioGroup
            value={mode || ""}
            onChange={(e) => setMode(e.target.value)}
            aria-label={t(`${K}.title`)}
            data-testid="network-access-mode"
          >
            {NETWORK_ACCESS_MODES.map((m) => (
              <Tooltip key={m} title={t(`${K}.modes.${m}.tooltip`)} placement="right">
                <FormControlLabel
                  value={m}
                  disabled={pinned || busy === "mode"}
                  sx={{ mr: 0 }}
                  control={<Radio size="small" inputProps={{ "data-testid": `network-access-mode-${m}` }} />}
                  label={<ModeLabel name={modeName(m)} text={t(`${K}.modes.${m}.text`)} />}
                />
              </Tooltip>
            ))}
          </RadioGroup>

          <Box sx={{ display: "flex", flexDirection: "column", pl: 4 }}>
            <SubOption
              label={t(`${K}.webSearch`)}
              checked={webSearch}
              disabled={!internet || busy === "web"}
              tooltip={webTooltip}
              testId="network-access-web-search"
              onChange={(on) =>
                save("web", { web_search: on }, () => t(on ? `${K}.webSearchOn` : `${K}.webSearchOff`))
              }
            />
            <SubOption
              label={t(`${K}.modelCodeNetwork`)}
              checked={webSearch && codeItRuns}
              disabled={!internet || !webSearch || busy === "code"}
              tooltip={codeTooltip}
              testId="network-access-code-it-runs"
              indent={3}
              onChange={(on) =>
                save("code", { model_code_network: on }, () =>
                  t(on ? `${K}.modelCodeNetworkOn` : `${K}.modelCodeNetworkOff`),
                )
              }
            />
            <SubOption
              label={t(`${K}.trust`)}
              checked={trust}
              disabled={mode === "off" || !trustManageable || busy === "trust"}
              tooltip={trustTooltip}
              testId="network-access-trust"
              onChange={(on) =>
                save("trust", { trust_local_network: on }, () => t(on ? `${K}.trustOn` : `${K}.trustOff`))
              }
            />
          </Box>

          {pinned && <Hint>{snapshot.pinned_note || t(`${K}.pinned`)}</Hint>}
          {!trustManageable && snapshot.trust_local_network_note && (
            <Hint>{snapshot.trust_local_network_note}</Hint>
          )}
          {saveError && (
            <Alert severity="error" sx={{ py: 0.25, mt: 0.5 }} onClose={() => setSaveError(null)}>
              {saveError}
            </Alert>
          )}
        </Box>
      )}
    </SettingsPanel>
  );
}

NetworkAccessSection.propTypes = {
  // (text, severity) → shows a short confirmation; optional.
  showMessage: PropTypes.func,
};
