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
