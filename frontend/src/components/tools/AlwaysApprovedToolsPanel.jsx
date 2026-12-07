// Tools chat runs without asking, chosen with "Always approve" on a tool card
// or "Always create" on the file card. "Ask again" brings the card back.
// Above the list: the switch that makes a chat ask before every change once it
// has read outside content, whatever is on the list.
import React, { useCallback, useEffect, useState } from "react";
import { Alert, Box, CircularProgress, FormControlLabel, Stack, Switch, Typography } from "@mui/material";
import { ActionButton } from "../settings/ui";
import {
  getAgentTaintApproval,
  getAlwaysApprovedTools,
  setAgentTaintApproval,
  updateAlwaysApprovedTools,
} from "../../api/settingsService";
import { useUiTranslation } from "../../i18n";

const AlwaysApprovedToolsPanel = ({ showMessage }) => {
  const { t } = useUiTranslation();
  const [tools, setTools] = useState(null);
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);
  const [taint, setTaint] = useState(false);
  const [taintBusy, setTaintBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setTools(await getAlwaysApprovedTools());
      setTaint(await getAgentTaintApproval());
      setError(null);
    } catch (err) {
      setError(err.message || t("approvals.chatTools.loadFailed"));
      setTools([]);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const askAgain = async (name) => {
    setBusy(name);
    try {
      setTools(await updateAlwaysApprovedTools({ remove: [name] }));
      showMessage?.(t("approvals.chatTools.asksAgain", { name }));
    } catch (err) {
      setError(err.message || t("approvals.chatTools.updateFailed"));
    } finally {
      setBusy(null);
    }
  };

  const toggleTaint = async (event) => {
    const wanted = event.target.checked;
    setTaintBusy(true);
    try {
      const stored = await setAgentTaintApproval(wanted);
      setTaint(stored);
      showMessage?.(t(stored ? "approvals.chatTools.taintOn" : "approvals.chatTools.taintOff"));
    } catch (err) {
      setError(err.message || t("approvals.chatTools.updateFailed"));
    } finally {
      setTaintBusy(false);
    }
  };

  if (tools === null) {
    return (
      <Box sx={{ p: 3, display: "flex", justifyContent: "center" }}>
        <CircularProgress size={24} />
      </Box>
    );
  }

  return (
    <Box sx={{ p: 2 }}>
      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}
      <Box sx={{ mb: 2, pb: 2, borderBottom: 1, borderColor: "divider" }}>
        <FormControlLabel
          control={
            <Switch
              size="small"
              checked={taint}
              disabled={taintBusy}
              onChange={toggleTaint}
              slotProps={{ input: { "data-testid": "agent-taint-switch" } }}
            />
          }
          label={<Typography variant="body2">{t("approvals.chatTools.taintLabel")}</Typography>}
        />
        <Typography variant="caption" sx={{ color: "text.secondary", display: "block" }}>
          {t("approvals.chatTools.taintHelp")}
        </Typography>
      </Box>
      {tools.length === 0 ? (
        <Typography variant="body2" sx={{ color: "text.secondary" }}>
          {t("approvals.chatTools.empty")}
        </Typography>
      ) : (
        <Stack spacing={1}>
          <Typography variant="body2" sx={{ color: "text.secondary", mb: 0.5 }}>
            {t("approvals.chatTools.intro")}
          </Typography>
          {tools.map((name) => (
            <Box key={name} sx={{ display: "flex", alignItems: "center", gap: 1.5 }}>
              <Typography variant="body2" sx={{ fontFamily: "monospace", minWidth: 220 }}>
                {name}
              </Typography>
              <ActionButton kind="neutral" loading={busy === name} onClick={() => askAgain(name)}>
                {t("approvals.chatTools.askAgain")}
              </ActionButton>
            </Box>
          ))}
        </Stack>
      )}
    </Box>
  );
};

export default AlwaysApprovedToolsPanel;
