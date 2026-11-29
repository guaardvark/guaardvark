// What the backend changed in a batch's steps or guidance (a model's measured
// floor, or Auto's sampling for the model it rendered with), in the reader's
// language, built from the images' metadata (batchSamplingChanges). A notice
// those fields cannot explain is shown as the backend wrote it.

import React from 'react';
import { Alert, Typography } from '@mui/material';
import { useUiTranslation } from '../../i18n';
import { batchSamplingChanges } from '../../utils/batchImageSettings';

/**
 * `keyBase` is the locale block holding stepsNotices, changedSteps and
 * changedGuidance; `modelName` turns a model id into its display name.
 */
export default function BatchSamplingNotice({ batch, keyBase, modelName = (id) => id, lineVariant = 'body2', sx }) {
  const { t } = useUiTranslation();
  const { changes, unexplained } = batchSamplingChanges(batch);
  if (!changes.length && !unexplained.length) return null;
  const lines = [];
  changes.forEach(({ model, steps, guidance }) => {
    const parts = [];
    if (steps) parts.push(t(`${keyBase}.changedSteps`, { count: steps.steps, requested: steps.requested }));
    if (guidance) {
      parts.push(t(`${keyBase}.changedGuidance`, { guidance: guidance.guidance, requested: guidance.requested }));
    }
    const text = parts.join(' · ');
    lines.push(model ? `${modelName(model)} — ${text}` : text);
  });
  lines.push(...unexplained);
  return (
    <Alert severity="info" sx={sx}>
      {t(`${keyBase}.stepsNotices`)}
      {[...new Set(lines)].map((line) => (
        <Typography key={line} variant={lineVariant} sx={{ display: 'block', mt: 0.5 }}>{line}</Typography>
      ))}
    </Alert>
  );
}
