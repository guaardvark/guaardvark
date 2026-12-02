// frontend/src/components/settings/CommercialSafeSetting.jsx
import React, { useEffect, useState } from "react";
import { getCommercialSafeModels, setCommercialSafeModels } from "../../api/settingsService";
import { Cluster, Line, SettingChip } from "./ui";
import { useUiTranslation } from "../../i18n";

const readFlag = (result) => {
  const on = result?.data?.commercial_safe_models ?? result?.commercial_safe_models;
  return typeof on === "boolean" ? on : null;
};

/**
 * Settings → Generation: the Commercial-safe models switch
 * (backend/services/model_license.py). Off changes nothing. On, the backend
 * refuses to install or run a model whose licence record is not a plain
 * "yes" for commercial use, and the model lists mark those rows.
 */
const CommercialSafeSetting = ({ showMessage }) => {
  const { t } = useUiTranslation();
  const [on, setOn] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let alive = true;
    getCommercialSafeModels().then((result) => {
      if (!alive) return;
      const flag = readFlag(result);
      if (flag !== null) setOn(flag);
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
    showMessage?.(
      stored ? t("settingsSections.commercialSafe.on") : t("settingsSections.commercialSafe.off"),
      "success",
    );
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
    </Cluster>
  );
};

export default CommercialSafeSetting;
