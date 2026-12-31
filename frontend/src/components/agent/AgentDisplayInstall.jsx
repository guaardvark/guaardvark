// frontend/src/components/agent/AgentDisplayInstall.jsx
// Shown where a press needed the agent display and its packages are not
// installed: what is missing, and the button that installs it (the same
// install as Settings > Agent Display) and then carries on with the press.

import React, { useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, CircularProgress, Typography } from '@mui/material';
import { runDisplayInstall } from '../../api/agentDisplayService';
import { useUiTranslation } from '../../i18n';
import copyText from '../../utils/copyText';

/**
 * need: from displayNeedOf. onInstalled: carry on with what was pressed (start
 * the display, send the message again); also run by "Try again" after the
 * person installed by hand. onDismiss: optional close button.
 */
export default function AgentDisplayInstall({ need, onInstalled, onDismiss, dense = false, sx }) {
  const { t } = useUiTranslation();
  const [working, setWorking] = useState(false);
  const [problem, setProblem] = useState(null);
  const [manualCommand, setManualCommand] = useState(need?.manualCommand || null);
  const [copied, setCopied] = useState(false);
  const carryOn = useRef(onInstalled);
  useEffect(() => {
    carryOn.current = onInstalled;
  });

  const install = async () => {
    setProblem(null);
    setWorking(true);
    const result = await runDisplayInstall();
    setWorking(false);
    if (result.ok) {
      carryOn.current?.();
    } else if (result.manualCommand) {
      setManualCommand(result.manualCommand);
    } else {
      setProblem(result.error || t('agents.screen.install.noReason'));
    }
  };

  const copy = async () => {
    setCopied(await copyText(manualCommand));
  };

  const packages = (need?.packages || []).join(', ');
  let text;
  if (working) {
    text = need?.installMethod === 'pkexec'
      ? t('settingsSections.agentDisplay.approvePassword')
      : t('settingsSections.agentDisplay.installing');
  } else if (problem) {
    text = t('settingsSections.agentDisplay.installFailed', { error: problem });
  } else if (manualCommand) {
    text = t('agents.screen.install.manual');
  } else {
    text = t('agents.screen.install.needs', { packages });
  }
  const small = dense ? { fontSize: '0.75rem' } : undefined;

  return (
    <Alert
      severity={problem ? 'error' : working ? 'info' : 'warning'}
      onClose={working ? undefined : onDismiss}
      sx={{ py: 0, textAlign: 'left', ...(dense ? { fontSize: '0.75rem' } : {}), ...sx }}
      action={
        <Button
          color="inherit"
          size="small"
          disabled={working}
          startIcon={working ? <CircularProgress size={14} color="inherit" /> : null}
          onClick={manualCommand ? () => carryOn.current?.() : install}
          sx={{ whiteSpace: 'nowrap' }}
        >
          {manualCommand ? t('agents.screen.install.retry') : t('agents.screen.install.button')}
        </Button>
      }
    >
      <Typography variant="body2" sx={small}>{text}</Typography>
      {manualCommand && !working && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 0.5 }}>
          <Box
            component="code"
            sx={{ flex: 1, minWidth: 0, overflowX: 'auto', whiteSpace: 'pre', fontSize: '0.75rem' }}
          >
            {manualCommand}
          </Box>
          <Button size="small" color="inherit" onClick={copy} sx={{ flexShrink: 0 }}>
            {copied ? t('agents.screen.install.copied') : t('settingsSections.agentDisplay.copy')}
          </Button>
        </Box>
      )}
    </Alert>
  );
}
