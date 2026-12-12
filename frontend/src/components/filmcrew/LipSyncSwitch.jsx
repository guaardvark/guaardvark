// The Film Crew "Lip sync" switch: shots whose character speaks on camera
// render with the talking model. Offers that model's Install while it is not
// on this machine, and says why when the production cannot use it.

import React, { useState } from 'react';
import { Box, Button, Typography } from '@mui/material';
import { SettingChip } from '../settings/ui';
import lazyWithReload from '../../utils/lazyWithReload';
import { useUiTranslation } from '../../i18n';

const VideoModelsModal = lazyWithReload(() => import('../modals/VideoModelsModal'));

// film_talking_shots.TALKING_MODEL
export const TALKING_MODEL_ID = 'wan22-s2v-14b';

/**
 * Why lip sync cannot be used with this video model and frame shape, or "".
 * Mirrors film_talking_shots.lip_sync_problem; the server has the last word.
 */
export function lipSyncBlock(t, rows, videoModel, aspectRatio) {
  const talking = (rows || []).find((m) => m.id === TALKING_MODEL_ID);
  const clip = (rows || []).find((m) => m.id === videoModel);
  if (clip?.capabilities?.audio_out) return t('filmCrew.render.lipSyncScene', { model: clip.name });
  const shapes = talking?.capabilities?.aspect_ratios || [];
  if (shapes.length && !shapes.includes(aspectRatio || '16:9')) {
    return t('filmCrew.render.lipSyncShape', { shapes: shapes.join(', ') });
  }
  return '';
}

/**
 * @param {boolean} on
 * @param {function} onChange        called with the next boolean
 * @param {Array<object>} rows       rows of GET /batch-video/models
 * @param {function} [onInstalled]   reload the rows after the install dialog closes
 * @param {string} [videoModel]      the model the production's clips render with
 * @param {string} [aspectRatio]     the production's frame shape ("" = 16:9)
 * @param {string} [hintKey]         locale key of the line under the switch; it is given {{model}}
 */
const LipSyncSwitch = ({
  on, onChange, rows, onInstalled, videoModel, aspectRatio, disabled = false, hintKey = 'filmCrew.render.lipSyncHint',
}) => {
  const { t } = useUiTranslation();
  const [modelsOpen, setModelsOpen] = useState(false);
  const talking = (rows || []).find((m) => m.id === TALKING_MODEL_ID);
  if (!talking) return null;
  const blocked = lipSyncBlock(t, rows, videoModel, aspectRatio);
  const ready = Boolean(talking.is_ready);
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }} data-testid="lip-sync-switch">
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <SettingChip
          label={t('filmCrew.render.lipSync')}
          on={Boolean(on) && ready && !blocked}
          disabled={disabled || !ready || Boolean(blocked)}
          tooltip={blocked}
          onToggle={(next) => onChange(next)}
        />
        {!ready && !blocked && (
          <Button size="small" variant="outlined" onClick={() => setModelsOpen(true)}>
            {t('filmCrew.render.lipSyncInstall', {
              size: talking.install_size_gb ?? '',
              license: talking.license_info?.spdx || talking.license_info?.name || '',
            })}
          </Button>
        )}
      </Box>
      <Typography variant="caption" sx={{ color: 'text.secondary' }}>
        {blocked || t(hintKey, { model: talking.name })}
      </Typography>
      {modelsOpen && (
        <React.Suspense fallback={null}>
          <VideoModelsModal
            open
            onClose={() => { setModelsOpen(false); onInstalled?.(); }}
            highlightModelId={TALKING_MODEL_ID}
            showMessage={() => {}}
          />
        </React.Suspense>
      )}
    </Box>
  );
};

export default LipSyncSwitch;
