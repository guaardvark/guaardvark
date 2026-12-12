// What a production's clips render with, shown at the storyboard gate: the
// video LoRAs and text encoder, and talking lip sync. Each change is saved at
// once (POST /production/<id>/render-settings).

import React, { useMemo, useState } from 'react';
import { Alert, Box, Typography } from '@mui/material';
import VideoLoraPanel, { useVideoModelRows } from '../videogen/VideoLoraPanel';
import LipSyncSwitch from './LipSyncSwitch';
import { SettingChip } from '../settings/ui';
import ImageLoraPanel, { useImageLoraRows } from '../images/ImageLoraPanel';
import { updateRenderSettings } from '../../api/productionService';
import { formatUiError } from '../../utils/uiError';
import { useUiTranslation } from '../../i18n';

/** The LoRA families of these shots' storyboard stills, as the panel takes them. */
export function stillFamiliesOf(shots) {
  const seen = new Map();
  (shots || []).forEach((shot) => {
    if (shot.still_family) seen.set(shot.still_family, shot.still_family_label || shot.still_family);
  });
  return [...seen].map(([id, label]) => ({ id, label }));
}

const RenderSettings = ({ production, onSaved }) => {
  const { t } = useUiTranslation();
  const { rows, activeI2v, reload } = useVideoModelRows();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const settings = production.settings_json || {};
  const videoModel = settings.video_model || activeI2v;
  const models = useMemo(() => [videoModel].filter(Boolean), [videoModel]);
  const choice = useMemo(
    () => ({ adapters: settings.video_adapters || [], text_encoder: settings.video_text_encoder || '' }),
    [settings.video_adapters, settings.video_text_encoder],
  );

  // The families this production's storyboard stills render on, shot by shot.
  const imageLoraRows = useImageLoraRows();
  const stillFamilies = useMemo(() => stillFamiliesOf(production.shots), [production.shots]);

  const save = async (body) => {
    setSaving(true);
    setError(null);
    try {
      onSaved?.(await updateRenderSettings(production.id, body));
    } catch (err) {
      setError(formatUiError(err?.response?.data?.error) || t('filmCrew.render.saveFailed'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }} data-testid="film-render-settings">
      <Typography variant="h6">{t('filmCrew.render.title')}</Typography>
      {error && <Alert severity="error" onClose={() => setError(null)}>{error}</Alert>}
      {models.length > 0 && (
        <VideoLoraPanel
          models={models}
          rows={rows}
          value={choice}
          disabled={saving}
          onChange={(next) => save({
            video_adapters: next.adapters || [],
            video_text_encoder: next.text_encoder || '',
          })}
        />
      )}
      <ImageLoraPanel
        families={stillFamilies}
        rows={imageLoraRows}
        value={settings.image_loras || []}
        disabled={saving}
        title={t('imagesBatch.keyframeLoras.title')}
        onChange={(next) => save({ image_loras: next })}
      />
      <LipSyncSwitch
        on={Boolean(settings.lip_sync)}
        onChange={(next) => save({ lip_sync: next })}
        rows={rows}
        onInstalled={reload}
        videoModel={videoModel}
        aspectRatio={settings.aspect_ratio}
        disabled={saving}
      />
      {settings.lip_sync && (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
          <Box>
            <SettingChip
              label={t('videoGenerator.lipSync.check')}
              on={Boolean(settings.lip_sync_check)}
              disabled={saving}
              onToggle={(next) => save({ lip_sync_check: next })}
            />
          </Box>
          <Typography variant="caption" sx={{ color: 'text.secondary' }}>
            {t('videoGenerator.lipSync.checkHint')}
          </Typography>
        </Box>
      )}
    </Box>
  );
};

export default RenderSettings;
