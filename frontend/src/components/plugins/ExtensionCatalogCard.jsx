// frontend/src/components/plugins/ExtensionCatalogCard.jsx
// A catalogued extension that lives in its own repository (Mr. McBeak), with
// one Install button: download, setup, link, then the app-wide restart notice
// (UpdateAppliedBanner) finishes it. backend/services/extension_installer.py.

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, LinearProgress, Typography } from '@mui/material';
import { getExtensionStatus, installExtension } from '../../api/extensionsService';
import { offerNetworkAccess } from '../../api/networkAccess';
import { useUiTranslation } from '../../i18n';

const POLL_MS = 2000;

/**
 * @param {{extension: object, onChange?: function, showMessage?: function}} props
 */
const ExtensionCatalogCard = ({ extension, onChange, showMessage }) => {
  const { t } = useUiTranslation();
  const [st, setSt] = useState(extension);
  const [busy, setBusy] = useState(false);
  const timer = useRef(null);

  useEffect(() => { setSt(extension); }, [extension]);
  useEffect(() => () => clearTimeout(timer.current), []);

  const poll = useCallback(async () => {
    try {
      const next = (await getExtensionStatus(extension.id))?.data;
      if (!next) return;
      setSt(next);
      if (next.state === 'installing') {
        timer.current = setTimeout(poll, POLL_MS);
        return;
      }
      if (next.state === 'failed') {
        showMessage?.(t('plugins.extensions.failed', { name: next.name }), 'error');
      } else {
        showMessage?.(t('plugins.extensions.done', { name: next.name }), 'success');
      }
      onChange?.(next);
    } catch {
      timer.current = setTimeout(poll, POLL_MS * 2);
    }
  }, [extension.id, onChange, showMessage, t]);

  // A page opened mid-install follows it.
  useEffect(() => {
    if (extension.state === 'installing') timer.current = setTimeout(poll, POLL_MS);
  }, [extension.state, poll]);

  const install = async () => {
    setBusy(true);
    try {
      const res = await installExtension(extension.id);
      setSt(res?.data || { ...st, state: 'installing' });
      timer.current = setTimeout(poll, POLL_MS);
    } catch (e) {
      // Network Access off: the app-wide notice offers to turn it on, then retries.
      if (e?.networkAccess) offerNetworkAccess(e, install);
      else showMessage?.(e.message, 'error');
    } finally {
      setBusy(false);
    }
  };

  const installing = st.state === 'installing';
  return (
    <Box data-testid={`extension-${st.id}`} sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
      <Typography variant="body2" sx={{ color: 'text.secondary' }}>{st.description}</Typography>

      {st.state === 'not_installed' && (
        <Typography variant="caption" sx={{ color: 'text.secondary' }}>
          {t('plugins.extensions.downloads', { gb: st.download_gb, checkout: st.checkout })}
        </Typography>
      )}

      {installing && (
        <>
          <LinearProgress />
          <Typography variant="caption" sx={{ color: 'text.secondary', wordBreak: 'break-word' }}>
            {st.detail || st.step}
          </Typography>
        </>
      )}

      {st.state === 'needs_restart' && (
        <Alert severity="success" variant="outlined">{t('plugins.extensions.needsRestart', { name: st.name })}</Alert>
      )}

      {st.state === 'failed' && (
        <Alert severity="error" variant="outlined">
          {st.error}
          <Box component="div" sx={{ mt: 0.5, fontSize: 12 }}>{t('plugins.extensions.log', { path: st.log })}</Box>
        </Alert>
      )}

      {(st.warnings || []).map((w) => (
        <Alert key={w} severity="warning" variant="outlined">{w}</Alert>
      ))}

      {(st.state === 'not_installed' || st.state === 'failed' || installing) && (
        <Box>
          <Button size="small" variant="contained" onClick={install} disabled={busy || installing}
            data-testid={`extension-${st.id}-install`}>
            {installing
              ? t('plugins.extensions.installing')
              : st.state === 'failed' ? t('plugins.extensions.retry') : t('plugins.extensions.install')}
          </Button>
        </Box>
      )}
    </Box>
  );
};

export default ExtensionCatalogCard;
