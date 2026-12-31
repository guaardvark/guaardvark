import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Button, LinearProgress, Typography } from '@mui/material';
import { getTrainAdapterStatus, installTrainAdapter } from '../../api/productionService';
import { useUiTranslation } from '../../i18n';
import { offerNetworkAccess } from '../../api/networkAccess';

// Whole GB, or the fraction when only small files are left to fetch.
const weightsGb = (mb) => (mb < 1000 ? mb / 1000 : Math.round(mb / 1000));

// The train base's training adapter: says whether it is on this machine and
// offers the one download that fetches it. Renders nothing for a base that
// declares no adapter. onInstalled: called when an install ends, done or failed.
export default function TrainAdapterInstall({ baseModelId, onInstalled }) {
  const { t } = useUiTranslation();
  const [status, setStatus] = useState(null);
  const [startError, setStartError] = useState('');
  const timer = useRef(null);

  const load = useCallback(async () => {
    try {
      setStatus(await getTrainAdapterStatus(baseModelId));
    } catch {
      setStatus(null);
    }
  }, [baseModelId]);

  useEffect(() => { load(); }, [load]);

  const running = status?.install?.state === 'running';
  // Told once, when an install this panel was showing ends.
  const wasRunning = useRef(false);
  useEffect(() => {
    if (wasRunning.current && status && !running) onInstalled?.();
    wasRunning.current = running;
  }, [running, status, onInstalled]);
  useEffect(() => {
    if (!running) return undefined;
    timer.current = setInterval(load, 1500);
    return () => clearInterval(timer.current);
  }, [running, load]);

  if (!status?.needed) return null;
  // Nothing to install when this computer cannot run the base's trainer.
  if (status.trainer?.unsupported) {
    return <Alert severity="info" sx={{ mb: 1.5, maxWidth: 720 }}>{status.trainer.unsupported}</Alert>;
  }
  const name = status.name;
  // A base trained by ai-toolkit needs its full training weights, not an adapter.
  const weights = status.kind === 'weights';
  // Such a base also needs the trainer program, which the same Install sets up.
  const trainer = status.trainer && !status.trainer.installed ? status.trainer : null;
  const trainerText = trainer ? {
    name: trainer.name,
    size: Math.round((trainer.size_mb || 0) / 1000),
    license: trainer.license,
    source: trainer.source,
  } : null;
  const filesText = t(weights ? 'cast.trainingData.weightsMissing' : 'cast.trainingData.adapterMissing', {
    name,
    size: weights ? weightsGb(status.size_mb || 0) : status.size_mb,
    license: weights ? (status.license_info?.name || '') : status.license,
    source: status.source,
  });
  let missingText = filesText;
  if (trainer && status.files_installed) missingText = t('cast.trainingData.trainerMissing', trainerText);
  else if (trainer) missingText = `${filesText} ${t('cast.trainingData.trainerAlso', trainerText)}`;
  const progress = status.install?.progress ?? 0;
  const gb = (n) => Number(n || 0).toFixed(1);
  const { downloaded_gb: doneGb, total_gb: totalGb, speed_mbps: speed } = status.install || {};
  const sizeLine = doneGb > 0 && totalGb > 0
    ? t('cast.trainingData.downloadLine', { done: gb(doneGb), total: gb(totalGb) })
      + (speed > 0 ? ` · ${t('cast.trainingData.downloadSpeed', { speed: Math.round(speed) })}` : '')
    : '';
  const runningText = status.install?.step === 'trainer' && trainer
    ? t('cast.trainingData.trainerInstalling', { name: trainer.name, progress })
    : t('cast.trainingData.adapterInstalling', { name, progress });

  if (status.installed) {
    return (
      <Typography variant="caption" sx={{ color: "text.secondary", display: 'block', mb: 1 }}>
        {t(weights ? 'cast.trainingData.weightsInstalled' : 'cast.trainingData.adapterInstalled', { name })}
      </Typography>
    );
  }

  const start = async () => {
    setStartError('');
    try {
      setStatus(await installTrainAdapter(baseModelId));
    } catch (err) {
      // Network Access refusals offer their own way through.
      if (offerNetworkAccess(err, start)) return;
      const reason = err?.response?.data?.error;
      setStartError(typeof reason === 'string' ? reason : reason?.message || err?.message || '');
      load();
    }
  };

  return (
    <Alert
      severity="warning"
      sx={{ mb: 1.5, maxWidth: 720 }}
      action={(
        <Button color="inherit" size="small" onClick={start} disabled={running}>
          {t('cast.trainingData.adapterInstall')}
        </Button>
      )}
    >
      {running ? runningText : missingText}
      {running && (
        <LinearProgress variant={progress > 0 ? 'determinate' : 'indeterminate'} value={progress} sx={{ mt: 1 }} />
      )}
      {running && sizeLine && (
        <Typography variant="caption" sx={{ display: 'block', mt: 0.5 }}>{sizeLine}</Typography>
      )}
      {startError && !running && (
        <Typography variant="caption" color="error" sx={{ display: 'block', mt: 0.5 }}>
          {t('cast.trainingData.adapterFailed', { error: startError })}
        </Typography>
      )}
      {status.install?.state === 'failed' && (
        <Typography variant="caption" color="error" sx={{ display: 'block', mt: 0.5 }}>
          {t('cast.trainingData.adapterFailed', { error: status.install.error })}
        </Typography>
      )}
    </Alert>
  );
}
