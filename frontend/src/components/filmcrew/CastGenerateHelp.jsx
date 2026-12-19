import React from 'react';
import { Typography } from '@mui/material';
import { Trans, useTranslation } from 'react-i18next';

// The Generate button's label key, picked the same way the button picks it.
// Hints that name the button use this key too, so a rename cannot leave them
// pointing at a button that is not there (#563).
export function generateButtonKey(subject) {
  return subject?.lora_path ? 'cast.generate.withLora' : 'cast.generate.baseSheet';
}

export function planButtonKey(subject) {
  return subject?.bible ? 'cast.generate.replan' : 'cast.generate.plan';
}

// One line under the buttons: what Plan / Re-plan and Generate each do.
export function GenerateButtonsHelp({ subject }) {
  const { t } = useTranslation();
  return (
    <Typography variant="body2" sx={{ display: 'block', mb: 1 }}>
      <Trans
        i18nKey={subject?.lora_path ? 'cast.generate.buttonsHelpLora' : 'cast.generate.buttonsHelpBase'}
        components={{ bold: <strong /> }}
        values={{ plan: t(planButtonKey(subject)), generate: t(generateButtonKey(subject)) }}
      />
    </Typography>
  );
}

// What a Train LoRA button trains on, from the counts the page already has:
// N reference photos + M approved, finished samples (#581). Both buttons run
// the same training; ``sameRun`` adds that to the second one.
export function trainTooltip(t, refCount, approvedCount, { sameRun = false } = {}) {
  const text = t('cast.trainingData.trainTooltip', {
    images: t('cast.trainingSetImages', { count: refCount }),
    samples: t('cast.generate.approvedSamples', { count: approvedCount }),
  });
  return sameRun ? `${text} ${t('cast.generate.trainSameRun')}` : text;
}

// Plan / Re-plan: Re-plan throws the sheet away, approved samples too (#581).
export function planTooltip(t, subject) {
  return subject?.bible
    ? t('cast.generate.replanTooltip', { button: t(generateButtonKey(subject)) })
    : t('cast.generate.planTooltip', { button: t(generateButtonKey(subject)) });
}
