// frontend/src/components/plugins/ComfyUpdate.jsx
/**
 * The Update action on the ComfyUI plugin card: the installed version, an
 * Update (or Restore) button behind a confirmation, progress while the job
 * runs, and the result when it ends. Nothing runs until the person confirms.
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Box,
  Collapse,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  LinearProgress,
  Typography,
} from '@mui/material';
import { useNavigate } from 'react-router-dom';
import { ActionButton, ConfirmActionDialog, Hint, Line, StatusPill } from '../settings/ui';
import { useSnackbar } from '../common/SnackbarProvider';
import { offerNetworkAccess } from '../../api/networkAccess';
import {
  COMFY_INSTALL_OFFER_EVENT,
  checkComfyUpdate,
  getComfyUpdateStatus,
  installComfy,
  repairComfyUpdate,
  restoreComfyPrevious,
  startComfyUpdate,
} from '../../api/pluginsService';
import { translate, useUiTranslation } from '../../i18n';

const POLL_MS = 1000;

const RESULT = {
  succeeded: {
    tone: 'ok',
    label: (status) =>
      translate(status?.kind === 'install' ? 'plugins.comfyUpdate.resultInstalled' : 'plugins.comfyUpdate.resultUpdated'),
  },
  rolled_back: { tone: 'warn', label: () => translate('plugins.comfyUpdate.resultSwitchedBack') },
  failed: { tone: 'error', label: () => translate('plugins.comfyUpdate.resultFailed') },
};

const versionArrow = (from, to) => `${from || '?'} → ${to || '?'}`;

const packageChange = ({ name, from, to }) => ({
  label: name,
  value: !from
    ? translate('plugins.comfyUpdate.packageNew', { version: to })
    : !to
      ? translate('plugins.comfyUpdate.packageRemoved', { version: from })
      : versionArrow(from, to),
});

const resultKey = (status) => `${status.state}:${status.finished_at || status.started_at || ''}`;

/**
 * State and actions for the ComfyUI update. Inert for any other plugin, so the
 * card can call it unconditionally.
 *
 * @param {object} plugin   the card's plugin (id, status)
 * @param {function} [showMessage]  snackbar (message, severity)
 */
export const useComfyUpdate = (plugin, showMessage) => {
  const active = plugin?.id === 'comfyui';
  const [check, setCheck] = useState(null);
  // Why the last check could not be read, or null: "not installable" is only known from a check that answered.
  const [checkError, setCheckError] = useState(null);
  const [status, setStatus] = useState(null);
  const [dialog, setDialog] = useState(null);
  const [busy, setBusy] = useState(false);
  const [dismissed, setDismissed] = useState(null);
  const wasRunning = useRef(false);

  const refreshCheck = useCallback(async () => {
    if (!active) return;
    try {
      setCheck(await checkComfyUpdate());
      setCheckError(null);
    } catch (err) {
      setCheck(null);
      setCheckError(err?.message || String(err));
    }
  }, [active]);

  const refreshStatus = useCallback(async () => {
    if (!active) return;
    try {
      setStatus(await getComfyUpdateStatus());
    } catch {
      // Keep the last status; a transient error must not stop the progress view.
    }
  }, [active]);

  // The check depends on whether ComfyUI is running or busy, so it follows the card's status.
  useEffect(() => {
    refreshCheck();
  }, [refreshCheck, plugin?.status]);

  // A job started before this page was opened is picked up here.
  useEffect(() => {
    refreshStatus();
  }, [refreshStatus]);

  const running = status?.state === 'running';

  useEffect(() => {
    if (!running) return undefined;
    const timer = setInterval(refreshStatus, POLL_MS);
    return () => clearInterval(timer);
  }, [running, refreshStatus]);

  useEffect(() => {
    if (running) {
      wasRunning.current = true;
      return;
    }
    if (wasRunning.current) {
      wasRunning.current = false;
      refreshCheck();
    }
  }, [running, refreshCheck]);

  // Start one of the jobs; resolves to whether it started. `onRefused(err)`
  // may take a refusal over (return true) instead of the snackbar.
  const launch = useCallback(async (kind, onRefused) => {
    const start = {
      install: installComfy,
      update: startComfyUpdate,
      restore: restoreComfyPrevious,
      repair: repairComfyUpdate,
    }[kind];
    if (!start) return false;
    setBusy(true);
    try {
      const started = await start();
      setStatus(
        started?.state
          ? started
          : { state: 'running', percent: 0, phase_label: translate('plugins.comfyUpdate.starting') },
      );
      setDialog(null);
      return true;
    } catch (err) {
      if (!onRefused?.(err)) {
        showMessage?.(err?.message || translate('plugins.comfyUpdate.couldNotStart'), 'error');
      }
      setDialog(null);
      refreshCheck();
      return false;
    } finally {
      setBusy(false);
    }
  }, [refreshCheck, showMessage]);

  const confirm = useCallback(() => launch(dialog), [dialog, launch]);
  // The install without the card's confirmation, for a caller that asked the person itself.
  const install = useCallback((onRefused) => launch('install', onRefused), [launch]);

  const result = status && RESULT[status.state] && resultKey(status) !== dismissed ? status : null;

  // With "I run ComfyUI myself" on, this checkout's tree is not the ComfyUI in
  // use and the backend refuses every job on it, so none is offered.
  const external = Boolean(check?.external);

  // A crash mid-update left ComfyUI half switched; only Repair is offered until it is put back.
  const needsRepair =
    !running && !external && (Boolean(check?.needs_repair) || status?.state === 'needs_repair');
  const repair = needsRepair
    ? {
        paths: check?.repair?.paths || [],
        message:
          check?.repair?.message || status?.message || translate('plugins.comfyUpdate.repairNeeded'),
      }
    : null;

  return {
    active,
    check,
    checkError,
    status,
    running,
    result,
    dialog,
    busy,
    installed: (!external && check?.installed) || null,
    installable: Boolean(check?.installable) && !running && !needsRepair && !external,
    available: Boolean(check?.available) && !running && !needsRepair && !external,
    previous: (!running && !needsRepair && !external && check?.previous) || null,
    blocked: check?.busy || null,
    repair,
    refresh: refreshCheck,
    openInstall: () => setDialog('install'),
    openUpdate: () => setDialog('update'),
    openRestore: () => setDialog('restore'),
    openRepair: () => setDialog('repair'),
    closeDialog: () => !busy && setDialog(null),
    confirm,
    install,
    dismissResult: () => status && setDismissed(resultKey(status)),
  };
};

const LogTail = ({ lines }) => {
  const { t } = useUiTranslation();
  const [open, setOpen] = useState(false);
  if (!lines?.length) return null;
  return (
    <>
      <ActionButton kind="link" onClick={() => setOpen((v) => !v)} sx={{ alignSelf: 'flex-start' }}>
        {open ? t('plugins.comfyUpdate.hideDetails') : t('plugins.comfyUpdate.showDetails')}
      </ActionButton>
      <Collapse in={open}>
        <Box
          data-testid="comfyui-update-log"
          sx={{
            maxHeight: 160,
            overflow: 'auto',
            bgcolor: '#1e1e1e',
            color: '#d4d4d4',
            fontFamily: 'monospace',
            fontSize: '0.7rem',
            p: 1,
            borderRadius: 1,
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-all',
          }}
        >
          {lines.join('\n')}
        </Box>
      </Collapse>
    </>
  );
};

const Paths = ({ paths }) => (
  <Typography component="span" sx={{ fontFamily: 'monospace', fontSize: '0.7rem', wordBreak: 'break-all' }}>
    {paths.join(', ')}
  </Typography>
);

const RepairDialog = ({ comfy }) => {
  const { t } = useUiTranslation();
  const { check, repair, dialog, busy, closeDialog, confirm } = comfy;
  const facts = [];
  if (check?.previous) {
    facts.push({ label: t('plugins.comfyUpdate.factVersion'), value: versionArrow(check.installed, check.previous) });
  }
  if (repair?.paths?.length) {
    facts.push({ label: t('plugins.comfyUpdate.factMovesBack'), value: <Paths paths={repair.paths} /> });
  }
  return (
    <ConfirmActionDialog
      open={dialog === 'repair'}
      title={t('plugins.comfyUpdate.repairTitle')}
      description={t('plugins.comfyUpdate.repairDescription')}
      facts={facts}
      keeps={check?.keeps?.length ? check.keeps.join(', ') : undefined}
      confirmLabel={t('plugins.comfyUpdate.repairNow')}
      busy={busy}
      reversible
      onConfirm={confirm}
      onClose={closeDialog}
    />
  );
};

const UpdateDialog = ({ comfy }) => {
  const { t } = useUiTranslation();
  const { check, dialog, busy, closeDialog, confirm } = comfy;
  if (dialog === 'repair') return <RepairDialog comfy={comfy} />;
  if (!check) return null;
  const install = dialog === 'install';
  const restore = dialog === 'restore';
  const target = restore ? check.previous : check.target;
  const facts = [
    {
      label: t('plugins.comfyUpdate.factVersion'),
      value: install ? target : versionArrow(check.installed, target),
    },
  ];
  if (!restore) {
    if (!install) facts.push(...(check.package_changes || []).map(packageChange));
    if (check.download) facts.push({ label: t('plugins.comfyUpdate.factDownload'), value: check.download });
  }
  if (typeof check.disk_free_gb === 'number') {
    facts.push({
      label: t('plugins.comfyUpdate.factFreeDisk'),
      value: t('plugins.comfyUpdate.freeDiskValue', { size: check.disk_free_gb.toFixed(1) }),
    });
  }
  const description = install
    ? t('plugins.comfyUpdate.installDescription', { target })
    : restore
      ? t('plugins.comfyUpdate.restoreDescription', { target, installed: check.installed })
      : t('plugins.comfyUpdate.updateDescription', { target, installed: check.installed });
  const title = install
    ? t('plugins.comfyUpdate.installTitle', { target })
    : restore
      ? t('plugins.comfyUpdate.restoreTitle', { target })
      : t('plugins.comfyUpdate.updateTitle', { target });
  const confirmLabel = install
    ? t('plugins.comfyUpdate.installNow')
    : restore
      ? t('plugins.comfyUpdate.restoreNow')
      : t('plugins.comfyUpdate.updateNow');
  return (
    <ConfirmActionDialog
      open={dialog !== null}
      title={title}
      description={description}
      facts={facts}
      keeps={!install && check.keeps?.length ? check.keeps.join(', ') : undefined}
      confirmLabel={confirmLabel}
      busy={busy}
      reversible
      onConfirm={confirm}
      onClose={closeDialog}
    />
  );
};

/**
 * The card section below the version chips: buttons, progress or result.
 *
 * @param {ReturnType<typeof useComfyUpdate>} comfy
 */
export const ComfyUpdateSection = ({ comfy }) => {
  const { t } = useUiTranslation();
  const { active, check, status, running, result, installable, available, previous, blocked, repair } = comfy;
  if (!active || (!check && !running && !result && !repair)) return null;

  const percent = Math.max(0, Math.min(100, Number(status?.percent) || 0));

  return (
    <Box data-testid="comfyui-update" sx={{ display: 'flex', flexDirection: 'column', gap: 0.75, mb: 1 }}>
      {repair && (
        <Box data-testid="comfyui-update-repair" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
          <Hint sx={{ color: 'warning.main' }}>{repair.message}</Hint>
          {repair.paths.length > 0 && <Paths paths={repair.paths} />}
          <Line>
            <ActionButton
              onClick={comfy.openRepair}
              disabled={Boolean(blocked)}
              tooltip={blocked || t('plugins.comfyUpdate.repairTooltip')}
            >
              {t('plugins.comfyUpdate.repair')}
            </ActionButton>
          </Line>
        </Box>
      )}

      {installable && (
        <Box data-testid="comfyui-install" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
          <Hint>{t('plugins.comfyUpdate.notInstalled')}</Hint>
          <Line>
            <ActionButton
              onClick={comfy.openInstall}
              disabled={Boolean(blocked)}
              tooltip={blocked || t('plugins.comfyUpdate.installTooltip', { version: check.target })}
            >
              {t('plugins.comfyUpdate.installVersion', { version: check.target })}
            </ActionButton>
          </Line>
        </Box>
      )}

      {(available || previous) && (
        <Line>
          {available && (
            <ActionButton
              onClick={comfy.openUpdate}
              disabled={Boolean(blocked)}
              tooltip={blocked || t('plugins.comfyUpdate.updateTooltip', { version: check.target })}
            >
              {t('plugins.comfyUpdate.updateTo', { version: check.target })}
            </ActionButton>
          )}
          {previous && (
            <ActionButton
              kind="link"
              onClick={comfy.openRestore}
              disabled={Boolean(blocked)}
              tooltip={blocked || t('plugins.comfyUpdate.restoreTooltip', { version: previous })}
            >
              {t('plugins.comfyUpdate.restore', { version: previous })}
            </ActionButton>
          )}
        </Line>
      )}

      {running && (
        <Box data-testid="comfyui-update-progress" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {t('plugins.comfyUpdate.progress', {
              versions: versionArrow(status.from, status.to),
              phase: status.phase_label || t('plugins.comfyUpdate.working'),
              percent,
            })}
          </Typography>
          <LinearProgress variant={percent > 0 ? 'determinate' : 'indeterminate'} value={percent} />
          <LogTail lines={status.log_tail} />
        </Box>
      )}

      {!running && result && (
        <Box data-testid="comfyui-update-result" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
          <Line>
            <StatusPill label={RESULT[result.state].label(result)} tone={RESULT[result.state].tone} />
            {result.message && <Hint>{result.message}</Hint>}
            <ActionButton kind="link" onClick={comfy.dismissResult}>
              {t('plugins.comfyUpdate.dismiss')}
            </ActionButton>
          </Line>
          <LogTail lines={result.log_tail} />
        </Box>
      )}

      <UpdateDialog comfy={comfy} />
    </Box>
  );
};

const OFFER_PLUGIN = { id: 'comfyui' };

/**
 * The offer on screen: what ComfyUI is needed for was asked on a machine
 * without it. Shows what Install downloads, runs it with its progress, and
 * calls `onInstalled` once ComfyUI is installed and started. When Install
 * would be refused (an unfinished update, a kept older copy, a job already
 * running) it shows the backend's sentence and the way to the ComfyUI card;
 * when what the install needs cannot be read, the reason and a retry.
 * `offer` is the first request waiting; `retries` is whether any of them is
 * sent again by itself.
 */
const ComfyInstallOfferDialog = ({ offer, retries, onInstalled, onClose }) => {
  const { t } = useUiTranslation();
  const navigate = useNavigate();
  const { showMessage } = useSnackbar();
  const comfy = useComfyUpdate(OFFER_PLUGIN, showMessage);
  const { check, checkError, status, running, busy, installable } = comfy;
  const started = useRef(false);
  const finished = useRef(false);
  const [rechecking, setRechecking] = useState(false);

  // A job that was already running when the offer opened is waited for too.
  useEffect(() => {
    if (running) started.current = true;
  }, [running]);

  const state = status?.state;
  useEffect(() => {
    if (!started.current || finished.current || running || state !== 'succeeded') return;
    finished.current = true;
    showMessage?.(t(retries ? 'plugins.comfyUpdate.offerDoneRetrying' : 'plugins.comfyUpdate.offerDone'), 'success');
    onInstalled();
  }, [running, state, retries, onInstalled, showMessage, t]);

  const start = async () => {
    // Network Access is off: its own notice turns it on and presses Install again.
    started.current = (await comfy.install((err) => offerNetworkAccess(err, start))) || started.current;
  };

  const recheck = async () => {
    setRechecking(true);
    try {
      await comfy.refresh();
    } finally {
      setRechecking(false);
    }
  };

  const failed = started.current && !running && RESULT[state] && state !== 'succeeded';
  const percent = Math.max(0, Math.min(100, Number(status?.percent) || 0));
  const canInstall = installable && !failed;
  const blocked = check?.busy || null;
  // The check has not answered: failed (say why, offer to ask again) or still on its way.
  const unread = !check && !running && !failed;
  const checkFailed = unread && Boolean(checkError);

  return (
    <Dialog open onClose={running || busy ? undefined : onClose} maxWidth="sm" fullWidth data-testid="comfyui-install-offer">
      <DialogTitle sx={{ fontSize: '1rem' }}>{t('plugins.comfyUpdate.offerTitle')}</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
        {running ? (
          <Box data-testid="comfyui-install-offer-progress" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
            <Typography variant="body2">
              {t('plugins.comfyUpdate.progress', {
                versions: status.to || check?.target || '',
                phase: status.phase_label || t('plugins.comfyUpdate.working'),
                percent,
              })}
            </Typography>
            <LinearProgress variant={percent > 0 ? 'determinate' : 'indeterminate'} value={percent} />
            <Hint>{t(retries ? 'plugins.comfyUpdate.offerThenRetry' : 'plugins.comfyUpdate.offerThenAgain')}</Hint>
            <LogTail lines={status.log_tail} />
          </Box>
        ) : failed ? (
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
            <Line>
              <StatusPill label={RESULT[state].label(status)} tone={RESULT[state].tone} />
              {status.message && <Hint>{status.message}</Hint>}
            </Line>
            <LogTail lines={status.log_tail} />
          </Box>
        ) : canInstall ? (
          <>
            <Typography variant="body2">
              {t(retries ? 'plugins.comfyUpdate.offerBodyRetry' : 'plugins.comfyUpdate.offerBody')}
            </Typography>
            <Hint>{t('plugins.comfyUpdate.installDescription', { target: check.target })}</Hint>
            {typeof check.disk_free_gb === 'number' && (
              <Hint>
                {t('plugins.comfyUpdate.factFreeDisk')}: {t('plugins.comfyUpdate.freeDiskValue', { size: check.disk_free_gb.toFixed(1) })}
              </Hint>
            )}
            {blocked && <Hint sx={{ color: 'warning.main' }}>{blocked}</Hint>}
          </>
        ) : checkFailed ? (
          <Box data-testid="comfyui-install-offer-check-failed" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
            <Typography variant="body2">{offer.message || t('plugins.comfyUpdate.notInstalled')}</Typography>
            <Hint sx={{ color: 'warning.main' }}>{t('plugins.comfyUpdate.offerCheckFailed', { reason: checkError })}</Hint>
          </Box>
        ) : (
          <Typography variant="body2">
            {unread && offer.installable ? t('plugins.comfyUpdate.offerChecking') : offer.message || t('plugins.comfyUpdate.notInstalled')}
          </Typography>
        )}
      </DialogContent>
      <DialogActions>
        {!running && (
          <ActionButton kind="link" onClick={onClose} disabled={busy}>
            {t('plugins.comfyUpdate.offerClose')}
          </ActionButton>
        )}
        {!running && !canInstall && (!unread || checkFailed) && (
          <ActionButton
            kind={checkFailed ? 'link' : undefined}
            onClick={() => {
              onClose();
              navigate('/plugins');
            }}
          >
            {t('plugins.comfyUpdate.offerOpenPlugins')}
          </ActionButton>
        )}
        {checkFailed && (
          <ActionButton onClick={recheck} disabled={rechecking}>
            {t('plugins.comfyUpdate.offerCheckAgain')}
          </ActionButton>
        )}
        {!running && canInstall && (
          <ActionButton onClick={start} disabled={busy || Boolean(blocked)} tooltip={blocked || undefined}>
            {t('plugins.comfyUpdate.installVersion', { version: check.target })}
          </ActionButton>
        )}
      </DialogActions>
    </Dialog>
  );
};

/**
 * Mounted once in App. Answers offerComfyInstall (api/pluginsService.js): a
 * page whose request was refused because ComfyUI is not installed hands the
 * refusal and a way to repeat the request, and the person gets the install
 * where they pressed. An offer made while one is open waits with it: the one
 * install sends every waiting request again, and closing it tells each caller
 * (`onDismiss`). Nothing is fetched until an offer arrives.
 */
export const ComfyInstallOffer = () => {
  const [offers, setOffers] = useState([]);
  useEffect(() => {
    const listener = (event) => {
      if (event.detail) setOffers((waiting) => [...waiting, event.detail]);
    };
    window.addEventListener(COMFY_INSTALL_OFFER_EVENT, listener);
    return () => window.removeEventListener(COMFY_INSTALL_OFFER_EVENT, listener);
  }, []);
  // Each ends the offer once: the waiting list is emptied before its callers are told.
  const settle = useCallback(
    (key) => {
      const waiting = offers;
      setOffers([]);
      waiting.forEach((offer) => offer[key]?.());
    },
    [offers],
  );
  const installed = useCallback(() => settle('retry'), [settle]);
  const close = useCallback(() => settle('onDismiss'), [settle]);
  if (!offers.length) return null;
  return (
    <ComfyInstallOfferDialog
      offer={offers[0]}
      retries={offers.some((offer) => typeof offer.retry === 'function')}
      onInstalled={installed}
      onClose={close}
    />
  );
};

export default ComfyUpdateSection;
