import React from 'react';
import {
  Box,
  Typography,
  Paper,
  Divider,
  CircularProgress,
  Alert,
  Button,
  Stack,
  Tooltip,
} from '@mui/material';
import StageProgress from './StageProgress';
import CastingPanel from './CastingPanel';
import StoryboardGrid from './StoryboardGrid';
import VoiceFallbackNotice from './VoiceFallbackNotice';
import RenderSettings from './RenderSettings';
import ShareExportButton from '../share/ShareExportButton';
import { SaveTemplateButton } from '../common/ProjectTemplateButtons';
import { useUiTranslation, uiLocale } from '../../i18n';

const ProductionDetail = ({
  production,
  loading,
  error,
  notice,
  onDismissNotice,
  approving,
  onCastingConfirmed,
  onRegenerateShot,
  onApproveStoryboard,
  onRetry,
  onDelete,
  onCancel,
  cancelling,
  onRevise,
  onProductionChanged,
  retrying,
  deleting,
  revising,
}) => {
  const { t } = useUiTranslation();
  if (loading) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '100%' }}>
        <CircularProgress />
      </Box>
    );
  }

  if (error && !production) {
    return (
      <Box sx={{ p: 3 }}>
        <Alert severity="error">{error}</Alert>
      </Box>
    );
  }

  if (!production) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '100%' }}>
        <Typography variant="body1" sx={{ color: "text.secondary" }}>
          {t('filmCrew.detail.selectProduction')}
        </Typography>
      </Box>
    );
  }

  const isFailed = Boolean(production.status?.startsWith('failed'));
  const isCancelled = Boolean(production.status?.startsWith('cancelled'));
  // A finished film, or a render that failed or was cancelled, can go back to the storyboard gate.
  const canRevise = production.current_stage === 'complete'
    || (production.current_stage === 'rendering' && (isFailed || isCancelled));
  const errText =
    production.error_blob?.error
    || production.error_blob?.message
    || (typeof production.error_blob === 'string' ? production.error_blob : null)
    || (isFailed ? t('filmCrew.detail.failedAtStage', { stage: production.current_stage }) : null);

  return (
    <Box sx={{ p: 3, height: '100%', overflowY: 'auto' }}>
      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
      {notice && (
        <Alert severity="warning" sx={{ mb: 2 }} onClose={onDismissNotice}>
          {notice}
        </Alert>
      )}
      <Box sx={{ mb: 3, display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'flex-start', gap: 2 }}>
        <Box sx={{ minWidth: 0 }}>
          <Typography variant="h4" gutterBottom sx={{ overflowWrap: 'anywhere' }}>{production.name}</Typography>
          <Typography variant="body2" sx={{ color: "text.secondary" }}>
            {t('filmCrew.detail.id', { id: production.id })}
            {production.created_at ? ` | ${t('filmCrew.detail.created', { date: new Date(production.created_at).toLocaleString(uiLocale()) })}` : ''}
          </Typography>
        </Box>
        <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: 'wrap', '& .MuiButton-root': { whiteSpace: 'nowrap' } }}>
          {production.can_cancel && onCancel && (
            <Tooltip title={t('filmCrew.detail.cancelTooltip')}>
              <span>
                <Button size="small" variant="outlined" disabled={cancelling} onClick={() => onCancel(production.id)}>
                  {cancelling ? t('filmCrew.detail.cancelling') : t('filmCrew.detail.cancel')}
                </Button>
              </span>
            </Tooltip>
          )}
          {canRevise && onRevise && (
            <Tooltip title={t('filmCrew.detail.reviseTooltip')}>
              <span>
                <Button size="small" variant="outlined" disabled={revising} onClick={() => onRevise(production.id)}>
                  {revising ? t('filmCrew.detail.revising') : t('filmCrew.detail.revise')}
                </Button>
              </span>
            </Tooltip>
          )}
          <SaveTemplateButton kind="film" id={production.id} label />
          <Button
            size="small"
            variant="outlined"
            color="error"
            disabled={deleting}
            onClick={() => onDelete?.(production.id)}
          >
            {deleting ? t('filmCrew.detail.deleting') : t('filmCrew.detail.delete')}
          </Button>
        </Stack>
      </Box>

      {isFailed && (
        <Alert
          severity="error"
          sx={{ mb: 2 }}
          action={
            <Button color="inherit" size="small" disabled={retrying} onClick={() => onRetry?.(production.id)}>
              {retrying ? t('filmCrew.detail.retrying') : t('filmCrew.detail.retry')}
            </Button>
          }
        >
          <Typography variant="subtitle2" gutterBottom>{t('filmCrew.detail.failed')}</Typography>
          <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap' }}>
            {errText}
          </Typography>
        </Alert>
      )}

      {isCancelled && (
        <Alert
          severity="info"
          sx={{ mb: 2 }}
          action={
            <Button color="inherit" size="small" disabled={retrying} onClick={() => onRetry?.(production.id)}>
              {retrying ? t('filmCrew.detail.retrying') : t('filmCrew.detail.retry')}
            </Button>
          }
        >
          {t('filmCrew.detail.cancelled')}
        </Alert>
      )}

      {!isFailed && production.gpu_wait && (
        <Alert severity="info" sx={{ mb: 2 }}>
          {t('filmCrew.detail.waitingForGpu', { reason: production.gpu_wait.reason })}
        </Alert>
      )}

      {!isFailed && !production.gpu_wait && production.current_stage === 'screenwriting' && production.status === 'screenwriting' && (
        <Alert
          severity="info"
          sx={{ mb: 2 }}
          action={
            <Button color="inherit" size="small" disabled={retrying} onClick={() => onRetry?.(production.id)}>
              {retrying ? '…' : t('filmCrew.detail.redispatch')}
            </Button>
          }
        >
          {t('filmCrew.detail.screenwritingHint')}
        </Alert>
      )}

      {production.final_video && (
        <Paper sx={{ p: 2, mb: 3 }}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1 }}>
            <Typography variant="h6">{t('filmCrew.detail.finishedFilm')}</Typography>
            <Box sx={{ display: 'flex', gap: 1 }}>
              {production.final_video.document_id != null && (
                <ShareExportButton source={{ documentId: production.final_video.document_id }} variant="outlined" short />
              )}
              <Button
                size="small"
                variant="outlined"
                href={production.final_video.url}
                download={production.final_video.filename}
              >
                {t('filmCrew.detail.download')}
              </Button>
            </Box>
          </Box>
          <Box
            component="video"
            key={production.final_video.document_id}
            src={production.final_video.url}
            controls
            preload="metadata"
            aria-label={t('filmCrew.detail.filmAria', { name: production.name })}
            sx={{ width: '100%', maxHeight: 480, borderRadius: 1, bgcolor: 'common.black' }}
          />
        </Paper>
      )}

      <VoiceFallbackNotice shots={production.shots} />

      {/* Sound the last render went without (a score that could not be made). */}
      {production.current_stage === 'complete' && (production.settings_json?.sound_notes || []).length > 0 && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          {production.settings_json.sound_notes.map((note) => (
            <Typography key={note} variant="body2">{note}</Typography>
          ))}
        </Alert>
      )}

      <Paper sx={{ p: 2, mb: 3 }}>
        <Typography variant="h6" gutterBottom>{t('filmCrew.detail.pipeline')}</Typography>
        <StageProgress
          currentStage={production.current_stage}
          status={production.status}
          errorBlob={production.error_blob}
          waitingForGpu={Boolean(production.gpu_wait)}
        />
      </Paper>

      {production.current_stage === 'casting' && (
        <Paper sx={{ p: 2, mb: 3 }}>
          <CastingPanel
            productionId={production.id}
            onCastingConfirmed={onCastingConfirmed}
          />
        </Paper>
      )}

      {production.current_stage === 'awaiting_approval' && !isFailed && (
        <Paper sx={{ p: 2, mb: 3 }}>
          <RenderSettings production={production} onSaved={onProductionChanged} />
        </Paper>
      )}

      {['storyboard_gen', 'awaiting_approval', 'rendering', 'complete'].includes(production.current_stage) && (
        <Paper sx={{ p: 2, mb: 3 }}>
          <StoryboardGrid
            currentStage={production.current_stage}
            shots={production.shots || []}
            onRegenerate={onRegenerateShot}
            onApproveAll={onApproveStoryboard}
            isApproving={approving}
            productionId={production.id}
            settings={production.settings_json}
            onProductionChanged={onProductionChanged}
          />
        </Paper>
      )}

      <Paper sx={{ p: 2 }}>
        <Typography variant="h6" gutterBottom>{t('filmCrew.detail.script')}</Typography>
        <Divider sx={{ my: 1 }} />
        <Typography variant="body1" sx={{ whiteSpace: 'pre-wrap', fontFamily: 'monospace', fontSize: '0.9rem' }}>
          {production.script_text}
        </Typography>
      </Paper>
    </Box>
  );
};

export default ProductionDetail;
