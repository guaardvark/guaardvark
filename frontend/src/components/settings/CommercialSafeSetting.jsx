// frontend/src/components/settings/CommercialSafeSetting.jsx
import React, { useEffect, useState } from "react";
import { Chip, Tooltip } from "@mui/material";
import {
  getCommercialSafeModels,
  revokeCommercialLicense,
  setCommercialSafeModels,
} from "../../api/settingsService";
import { Cluster, Hint, Line, SettingChip } from "./ui";
import { useUiTranslation } from "../../i18n";

const payloadOf = (result) => result?.data ?? result ?? {};

const readFlag = (result) => {
  const on = payloadOf(result).commercial_safe_models;
  return typeof on === "boolean" ? on : null;
};

const readAcknowledged = (result) => {
  const list = payloadOf(result).acknowledged;
  return Array.isArray(list) ? list : [];
};

/**
 * Settings → Generation: the Commercial-safe models switch
 * (backend/services/model_license.py). Off changes nothing. On, the backend
 * refuses a model whose license is non-commercial, and asks once per license
 * for one with conditions or none on record; the licenses confirmed so far
 * are listed here and each can be withdrawn.
 */
const CommercialSafeSetting = ({ showMessage }) => {
  const { t } = useUiTranslation();
  const [on, setOn] = useState(false);
  const [acknowledged, setAcknowledged] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let alive = true;
    getCommercialSafeModels().then((result) => {
      if (!alive) return;
      const flag = readFlag(result);
      if (flag !== null) setOn(flag);
      setAcknowledged(readAcknowledged(result));
      setLoaded(true);
    });
    return () => {
      alive = false;
    };
  }, []);

  const toggle = async (next) => {
    const previous = on;
    setOn(next);
    setSaving(true);
    const result = await setCommercialSafeModels(next);
    setSaving(false);
    const stored = readFlag(result);
    if (result?.error || stored === null) {
      setOn(previous);
      showMessage?.(t("settingsSections.commercialSafe.notSaved"), "error");
      return;
    }
    setOn(stored);
    setAcknowledged(readAcknowledged(result));
    showMessage?.(
      stored ? t("settingsSections.commercialSafe.on") : t("settingsSections.commercialSafe.off"),
      "success",
    );
  };

  const withdraw = async (entry) => {
    setSaving(true);
    const result = await revokeCommercialLicense(entry.key);
    setSaving(false);
    if (result?.error || readFlag(result) === null) {
      showMessage?.(t("settingsSections.commercialSafe.notSaved"), "error");
      return;
    }
    setAcknowledged(readAcknowledged(result));
    showMessage?.(t("settingsSections.commercialSafe.withdrawn", { name: entry.name || entry.key }), "success");
  };

  return (
    <Cluster
      label={t("settingsSections.commercialSafe.label")}
      help={t("settingsSections.commercialSafe.help")}
    >
      <Line>
        <SettingChip
          label={t("settingsSections.commercialSafe.chip")}
          on={on}
          onToggle={toggle}
          disabled={!loaded || saving}
          tooltip={t("settingsSections.commercialSafe.chipTooltip")}
          testId="commercial-safe-setting"
        />
      </Line>
      {on && (
        <>
          <Hint>
            {t("settingsSections.commercialSafe.acknowledged")}
            {acknowledged.length === 0 ? `: ${t("settingsSections.commercialSafe.acknowledgedNone")}` : ""}
          </Hint>
          {acknowledged.length > 0 && (
            <Line>
              {acknowledged.map((entry) => (
                <Tooltip key={entry.key} title={t("settingsSections.commercialSafe.withdraw")}>
                  <Chip
                    size="small"
                    variant="outlined"
                    label={
                      entry.kind === "unknown"
                        ? t("settingsSections.commercialSafe.checkedByYou", { name: entry.name || entry.key })
                        : entry.name || entry.key
                    }
                    onDelete={() => withdraw(entry)}
                    disabled={saving}
                    data-testid="commercial-ack-entry"
                  />
                </Tooltip>
              ))}
            </Line>
          )}
        </>
      )}
    </Cluster>
  );
};

export default CommercialSafeSetting;
