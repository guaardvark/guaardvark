import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Button, LinearProgress, Typography } from '@mui/material';
import { getTrainAdapterStatus, installTrainAdapter } from '../../api/productionService';
import { useUiTranslation } from '../../i18n';

// The train base's training adapter: says whether it is on this machine and
// offers the one download that fetches it. Renders nothing for a base that
// declares no adapter.
export default function TrainAdapterInstall({ baseModelId }) {
  const { t } = useUiTranslation();
  const [status, setStatus] = useState(null);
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
  useEffect(() => {
    if (!running) return undefined;
    timer.current = setInterval(load, 1500);
    return () => clearInterval(timer.current);
  }, [running, load]);

  if (!status?.needed) return null;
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
    size: weights ? Math.round((status.size_mb || 0) / 1000) : status.size_mb,
    license: weights ? (status.license_info?.name || '') : status.license,
    source: status.source,
  });
  let missingText = filesText;
  if (trainer && status.files_installed) missingText = t('cast.trainingData.trainerMissing', trainerText);
  else if (trainer) missingText = `${filesText} ${t('cast.trainingData.trainerAlso', trainerText)}`;
  const progress = status.install?.progress ?? 0;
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
    try {
      setStatus(await installTrainAdapter(baseModelId));
    } catch {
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
      {running && <LinearProgress variant="determinate" value={progress} sx={{ mt: 1 }} />}
      {status.install?.state === 'failed' && (
        <Typography variant="caption" color="error" sx={{ display: 'block', mt: 0.5 }}>
          {t('cast.trainingData.adapterFailed', { error: status.install.error })}
        </Typography>
      )}
    </Alert>
  );
}
