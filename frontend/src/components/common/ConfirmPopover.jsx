// A small confirmation anchored at the control that asked for it: one line
// saying what will happen, then the action and Cancel. Enter confirms and Esc
// cancels. For destructive one-item actions where a full dialog is too much.

import React, { useState } from 'react';
import { Box, Button, CircularProgress, Popover, Typography } from '@mui/material';
import { opaqueMenuPaperSx } from './opaqueMenuPaper';
import { useUiTranslation } from '../../i18n';

/**
 * @param {Object} props
 * @param {HTMLElement|null} props.anchorEl - open while set
 * @param {React.ReactNode} props.message - the one line
 * @param {string} props.confirmLabel
 * @param {() => Promise<unknown>|unknown} props.onConfirm - a rejection keeps the popover open and shows its message
 * @param {() => void} props.onClose
 */
export default function ConfirmPopover({ anchorEl, message, confirmLabel, onConfirm, onClose }) {
  const { t } = useUiTranslation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const close = () => {
    if (busy) return;
    setError('');
    onClose();
  };

  const confirm = async () => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await onConfirm();
      setBusy(false);
      onClose();
    } catch (err) {
      setBusy(false);
      setError(err?.message || String(err));
    }
  };

  return (
    <Popover
      open={Boolean(anchorEl)}
      anchorEl={anchorEl}
      onClose={close}
      anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
      transformOrigin={{ vertical: 'top', horizontal: 'right' }}
      // Clicks inside must not reach the row or card the anchor sits on.
      onClick={(e) => e.stopPropagation()}
      slotProps={{ paper: { sx: (theme) => ({ ...opaqueMenuPaperSx(theme), p: 1.5, maxWidth: 320 }) } }}
    >
      <Box
        role="alertdialog"
        aria-live="polite"
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            e.stopPropagation();
            confirm();
          }
        }}
      >
        <Typography variant="body2" sx={{ mb: error ? 0.75 : 1.25 }}>
          {message}
        </Typography>
        {error && (
          <Typography variant="caption" color="error" sx={{ display: 'block', mb: 1.25 }}>
            {error}
          </Typography>
        )}
        <Box sx={{ display: 'flex', justifyContent: 'flex-end', gap: 1 }}>
          <Button size="small" color="inherit" onClick={close} disabled={busy} sx={{ textTransform: 'none' }}>
            {t('common.cancel')}
          </Button>
          <Button
            size="small"
            variant="contained"
            color="error"
            autoFocus
            onClick={confirm}
            disabled={busy}
            startIcon={busy ? <CircularProgress size={14} color="inherit" /> : null}
            sx={{ textTransform: 'none' }}
          >
            {confirmLabel}
          </Button>
        </Box>
      </Box>
    </Popover>
  );
}
