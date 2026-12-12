import React, { useMemo, useState } from 'react';
import { formatUiError } from "../../utils/uiError";
import {
  Grid,
  Card,
  CardMedia,
  CardContent,
  Typography,
  Box,
  Button,
  Chip,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TextField,
  IconButton,
  Tooltip,
  Alert
} from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import CheckCircleIcon from '@mui/icons-material/CheckCircle';
import { useUiTranslation, translate } from '../../i18n';
import ScheduleRequestButton from '../jobs/ScheduleRequestButton';
import RenderConfirmDialog from './RenderConfirmDialog';
import ShotLoraButton from '../videogen/ShotLoraButton';
import { ShotImageLoraButton, useImageLoraRows } from '../images/ImageLoraPanel';
import { stillFamiliesOf } from './RenderSettings';
import { lipSyncChip } from '../../utils/lipSync';
import { useVideoModelRows } from '../videogen/VideoLoraPanel';
import { updateRenderSettings } from '../../api/productionService';

const escapeXml = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

// Inline SVG so an empty shot never fetches from a third-party CDN.
const noStoryboardPlaceholder = () =>
  "data:image/svg+xml;utf8," +
  encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180" viewBox="0 0 320 180">' +
    '<rect width="320" height="180" fill="#1e1e1e"/>' +
    '<text x="160" y="96" text-anchor="middle" font-family="sans-serif" font-size="16" fill="#888">' +
    escapeXml(translate('filmCrew.storyboard.noStoryboard')) +
    '</text>' +
    '</svg>'
  );

// The curator's advice on a frame, as one plain line for the card.
const curatorLine = (advice) => {
  if (advice.verdict === 'flag') {
    return advice.reason
      ? translate('filmCrew.storyboard.curatorFlaggedWhy', { reason: advice.reason })
      : translate('filmCrew.storyboard.curatorFlagged');
  }
  return advice.reason
    ? translate('filmCrew.storyboard.curatorApprovedWhy', { reason: advice.reason })
    : translate('filmCrew.storyboard.curatorApproved');
};

// Flagged by the curator and not approved by a person: rendering it needs a yes.
const isCuratorFlagged = (shot) =>
  shot.curator_advice?.verdict === 'flag' && !(shot.approved && shot.approved_by === 'person');

const StoryboardGrid = ({ currentStage, shots, onRegenerate, onApproveAll, isApproving, productionId, settings, onProductionChanged }) => {
  const { t } = useUiTranslation();
  // Each shot's own video LoRAs, for a model that renders shot by shot.
  const { rows: modelRows, activeI2v } = useVideoModelRows(currentStage === 'awaiting_approval');
  const clipModel = settings?.video_model || activeI2v;
  const shotModels = useMemo(() => [clipModel].filter(Boolean), [clipModel]);
  const perShotLoras = currentStage === 'awaiting_approval'
    && Boolean(clipModel) && !modelRows.find((m) => m.id === clipModel)?.capabilities?.audio_out;
  const imageLoraRows = useImageLoraRows(currentStage === 'awaiting_approval');
  const [savingLoras, setSavingLoras] = useState(false);
  const [shotLoraError, setShotLoraError] = useState(null);
  const saveShotLoras = async (shotId, next) => {
    setSavingLoras(true);
    setShotLoraError(null);
    try {
      onProductionChanged?.(await updateRenderSettings(productionId, { shot_video_adapters: { [shotId]: next } }));
    } catch (err) {
      setShotLoraError(formatUiError(err?.response?.data?.error) || t('filmCrew.render.saveFailed'));
    } finally {
      setSavingLoras(false);
    }
  };
  const saveShotImageLoras = async (shotId, next) => {
    setSavingLoras(true);
    setShotLoraError(null);
    try {
      onProductionChanged?.(await updateRenderSettings(productionId, { shot_image_loras: { [shotId]: next } }));
    } catch (err) {
      setShotLoraError(formatUiError(err?.response?.data?.error) || t('filmCrew.render.saveFailed'));
    } finally {
      setSavingLoras(false);
    }
  };
  const [regenShot, setRegenShot] = useState(null);
  const [promptOverride, setPromptOverride] = useState('');
  const [loading, setLoading] = useState(false);
  const [regenError, setRegenError] = useState(null);
  const [confirmingRender, setConfirmingRender] = useState(false);

  const flaggedShots = shots.filter(isCuratorFlagged);

  // One confirmation covers both questions: what the render will take, and
  // whether shots the curator flagged are rendered as they are.
  const handleConfirmRender = () => {
    setConfirmingRender(false);
    if (flaggedShots.length > 0) {
      onApproveAll({ confirmFlagged: true });
    } else {
      onApproveAll();
    }
  };

  const handleRegenClick = (shot) => {
    setRegenShot(shot);
    setPromptOverride('');
    setRegenError(null);
  };

  const handleCloseRegen = () => {
    setRegenShot(null);
    setRegenError(null);
  };

  const handleConfirmRegen = async () => {
    setLoading(true);
    setRegenError(null);
    try {
      await onRegenerate(regenShot.id, { prompt_override: promptOverride });
      setRegenShot(null);
    } catch (err) {
      // Keep dialog open with the error visible — closing silently and not
      // regenerating leaves the user wondering why nothing happened.
      setRegenError(formatUiError(err.response?.data?.error) || t('filmCrew.storyboard.regenFailed'));
    } finally {
      setLoading(false);
    }
  };

  const canApprove = currentStage === 'awaiting_approval';
  const canRegenerate = currentStage === 'awaiting_approval';

  return (
    <Box sx={{ mt: 3 }}>
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2 }}>
        <Typography variant="h6">{t('filmCrew.storyboard.title')}</Typography>
        {canApprove && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            {productionId != null && (
              <ScheduleRequestButton
                disabled={isApproving}
                tooltip={t('filmCrew.schedule.renderHelp')}
                job={() => ({
                  type: 'film_crew',
                  variant: 'render',
                  name: t('filmCrew.schedule.renderName', { id: productionId }),
                  path: { prod_id: productionId },
                  // Scheduling it is the approval, flagged shots included.
                  request: { confirm_flagged: true },
                })}
              />
            )}
            <Button
              variant="contained"
              color="success"
              startIcon={<CheckCircleIcon />}
              onClick={() => setConfirmingRender(true)}
              disabled={isApproving}
            >
              {isApproving ? t('filmCrew.storyboard.approving') : t('filmCrew.storyboard.approveAll')}
            </Button>
          </Box>
        )}
      </Box>
      {shotLoraError && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setShotLoraError(null)}>{shotLoraError}</Alert>
      )}
      <Grid container spacing={2}>
        {shots.map((shot) => (
          <Grid key={shot.id} size={{ xs: 12, sm: 6, md: 4 }}>
            <Card sx={{ height: '100%', display: 'flex', flexDirection: 'column' }}>
              <Box sx={{ position: 'relative' }}>
                <CardMedia
                  component="img"
                  height="180"
                  image={shot.storyboard_image_url || shot.storyboard_image_path || noStoryboardPlaceholder()}
                  alt={t('filmCrew.storyboard.shotAlt', { scene: shot.scene_number, shot: shot.shot_number })}
                  sx={{ backgroundColor: '#000' }}
                />
                <Box sx={{ position: 'absolute', top: 8, right: 8, display: 'flex', gap: 1 }}>
                  {shot.approved && (
                    <Chip
                      label={shot.approved_by === 'curator' ? t('filmCrew.storyboard.preTicked') : t('filmCrew.storyboard.approved')}
                      color="success"
                      variant={shot.approved_by === 'curator' ? 'outlined' : 'filled'}
                      size="small"
                      sx={{ height: 24, bgcolor: shot.approved_by === 'curator' ? 'background.paper' : undefined }}
                    />
                  )}
                  <Tooltip title={canRegenerate ? t('filmCrew.storyboard.regenerateShot') : t('filmCrew.storyboard.regenerateUnavailable')}>
                    <span>
                      <IconButton
                        size="small"
                        aria-label={t('filmCrew.storyboard.regenerateShot')}
                        disabled={!canRegenerate}
                        sx={{ bgcolor: 'rgba(255,255,255,0.8)', '&:hover': { bgcolor: 'white' } }}
                        onClick={() => handleRegenClick(shot)}
                      >
                        <RefreshIcon fontSize="small" />
                      </IconButton>
                    </span>
                  </Tooltip>
                </Box>
              </Box>
              <CardContent sx={{ flexGrow: 1 }}>
                <Typography variant="caption" gutterBottom sx={{ color: "text.secondary" }}>
                  {t('filmCrew.storyboard.sceneShot', { scene: shot.scene_number, shot: shot.shot_number })}
                </Typography>
                <Typography variant="body2" sx={{ 
                  display: '-webkit-box',
                  WebkitLineClamp: 3,
                  WebkitBoxOrient: 'vertical',
                  overflow: 'hidden',
                  mt: 1
                }}>
                  {shot.description}
                </Typography>
                {currentStage === 'awaiting_approval' && (
                  <Box sx={{ mt: 1 }}>
                    <ShotImageLoraButton
                      families={stillFamiliesOf([shot])}
                      rows={imageLoraRows}
                      value={settings?.shot_image_loras?.[shot.id] ?? null}
                      disabled={savingLoras}
                      onChange={(next) => saveShotImageLoras(shot.id, next)}
                    />
                  </Box>
                )}
                {lipSyncChip(shot.lip_sync) && (
                  <Tooltip title={lipSyncChip(shot.lip_sync).tooltip}>
                    <Chip
                      size="small"
                      variant="outlined"
                      color={lipSyncChip(shot.lip_sync).color}
                      label={lipSyncChip(shot.lip_sync).label}
                      sx={{ mt: 1 }}
                    />
                  </Tooltip>
                )}
                {shot.image_loras_stale && (
                  <Typography variant="caption" sx={{ color: 'warning.main', display: 'block', mt: 1 }}>
                    {t('imagesBatch.keyframeLoras.stale')}
                  </Typography>
                )}
                {perShotLoras && (
                  <Box sx={{ mt: 1 }}>
                    <ShotLoraButton
                      models={shotModels}
                      rows={modelRows}
                      value={settings?.shot_video_adapters?.[shot.id] ?? null}
                      disabled={savingLoras}
                      onChange={(next) => saveShotLoras(shot.id, next)}
                    />
                  </Box>
                )}
                {shot.curator_advice?.verdict && (
                  <Typography
                    variant="caption"
                    sx={{
                      color: shot.curator_advice.verdict === 'flag' ? 'warning.main' : 'success.main',
                      display: "block",
                      mt: 1,
                    }}
                  >
                    {curatorLine(shot.curator_advice)}
                  </Typography>
                )}
              </CardContent>
            </Card>
          </Grid>
        ))}
      </Grid>

      <Dialog open={!!regenShot} onClose={handleCloseRegen}>
        <DialogTitle>{t('filmCrew.storyboard.regenTitle', { scene: regenShot?.scene_number, shot: regenShot?.shot_number })}</DialogTitle>
        <DialogContent>
          <Typography variant="body2" sx={{ mb: 2 }}>
            {t('filmCrew.storyboard.regenHint')}
          </Typography>
          {regenError && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setRegenError(null)}>
              {regenError}
            </Alert>
          )}
          <TextField
            fullWidth
            multiline
            rows={4}
            label={t('filmCrew.storyboard.promptOverride')}
            value={promptOverride}
            onChange={(e) => setPromptOverride(e.target.value)}
            placeholder={regenShot?.description}
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={handleCloseRegen}>{t('filmCrew.storyboard.cancel')}</Button>
          <Button
            onClick={handleConfirmRegen}
            variant="contained"
            disabled={loading}
          >
            {loading ? t('filmCrew.storyboard.rolling') : t('filmCrew.storyboard.regenerate')}
          </Button>
        </DialogActions>
      </Dialog>

      <RenderConfirmDialog
        open={confirmingRender}
        productionId={productionId}
        shotCount={shots.length}
        flaggedShots={flaggedShots}
        onConfirm={handleConfirmRender}
        onClose={() => setConfirmingRender(false)}
      />
    </Box>
  );
};

export default StoryboardGrid;
