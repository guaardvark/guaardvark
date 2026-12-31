// frontend/src/components/settings/OutsideAgentsSetting.jsx
import React, { useEffect, useState } from "react";
import { getOutsideAgents, setOutsideAgents } from "../../api/settingsService";
import { Cluster, Hint, Line, SettingChip } from "./ui";
import { hasStudio } from "../../config/profile";
import { useAppStore } from "../../stores/useAppStore";
import { useUiTranslation } from "../../i18n";

const payloadOf = (result) => result?.data ?? result ?? {};
const SWITCHES = ["chat", "self_improvement", "agent_tasks"];
// Screen tasks and self-improvement are not in an install without the studio.
const CHAT_SWITCHES = ["chat"];

/**
 * Settings → Agents: what outside agents (MCP clients such as Claude Code or
 * Codex) may do beyond the default tools. Three switches, all off until the
 * person turns one on; kept in data/config/mcp.json (backend/mcp/config.py
 * OUTSIDE_AGENT_SWITCHES). A connected agent sees a change when it reconnects.
 */
const OutsideAgentsSetting = ({ showMessage }) => {
  const { t } = useUiTranslation();
  const studio = useAppStore((state) => hasStudio(state.profile));
  const [switches, setSwitches] = useState(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let alive = true;
    getOutsideAgents().then((result) => {
      if (!alive || result?.error) return;
      setSwitches(payloadOf(result).switches || null);
    });
    return () => {
      alive = false;
    };
  }, []);

  const toggle = async (name, on) => {
    setSaving(true);
    const result = await setOutsideAgents({ [name]: on });
    setSaving(false);
    const next = payloadOf(result).switches;
    if (result?.error || !next || next[name] !== on) {
      showMessage?.(result?.error || t("settingsSections.outsideAgents.notSaved"), "error");
      return;
    }
    setSwitches(next);
    showMessage?.(t(`settingsSections.outsideAgents.${on ? "savedOn" : "savedOff"}`), "success");
  };

  return (
    <Cluster
      label={t("settingsSections.outsideAgents.label")}
      help={t("settingsSections.outsideAgents.help")}
    >
      <Line>
        {(studio ? SWITCHES : CHAT_SWITCHES).map((name) => (
          <SettingChip
            key={name}
            label={t(`settingsSections.outsideAgents.${name}.chip`)}
            on={!!switches?.[name]}
            onToggle={(next) => toggle(name, next)}
            disabled={!switches || saving}
            tooltip={t(`settingsSections.outsideAgents.${name}.tooltip`)}
            testId={`outside-agents-${name}`}
          />
        ))}
      </Line>
      <Hint>{t("settingsSections.outsideAgents.reconnect")}</Hint>
    </Cluster>
  );
};

export default OutsideAgentsSetting;
