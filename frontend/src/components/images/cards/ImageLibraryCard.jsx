// The Image Gen Results card: what is rendering and what has been made. The
// queue (only while it holds something), the open batch's images, and the
// recent batches, as plain sections of the one card.

import React, { memo, useMemo, useState } from "react";
import {
  Box,
  Typography,
  Button,
  Grid,
  Alert,
  ImageList,
  ImageListItem,
  ImageListItemBar,
  IconButton,
  Stack,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
} from '@mui/material';
import {
  Image as ImageIcon,
  ViewList as ViewListIcon,
  ViewModule as ViewModuleIcon,
  VisibilityOff as HideAllIcon,
  Download,
  Settings as SettingsIcon,
} from '@mui/icons-material';
import BatchHistoryCard from '../BatchHistoryCard';
import BatchHistoryRow from '../BatchHistoryRow';
import BatchQueuePanel from '../BatchQueuePanel';
import BatchSamplingNotice from '../BatchSamplingNotice';
import ResultsList, { RESULTS_KEY_ATTR, aboveListBodySx, aboveListSectionSx } from '../../results/ResultsList';
import { TERMINAL_BATCH_STATUSES } from '../../../hooks/useImageBatchQueue';
import { useUiTranslation } from '../../../i18n';
import { API_BASE, HISTORY_PAGE, encodeFilename } from "../imageGenPage";

const sectionHeadSx = { display: 'flex', alignItems: 'center', gap: 0.5, mb: 0.75, minHeight: 30 };
// The list keeps at least this much room when the sections above it run long.
const listMinHeight = 200;
const sectionTitleSx = { color: 'text.secondary', lineHeight: 1.6, flex: 1, minWidth: 0 };

// Recent batches as rows or as the thumbnail grid; the choice is kept per browser.
const BATCH_VIEW_KEY = 'imageGenBatchView';
const readBatchView = () => {
  try {
    return localStorage.getItem(BATCH_VIEW_KEY) === 'grid' ? 'grid' : 'rows';
  } catch {
    return 'rows';
  }
};

function ImageLibraryCard({
  activeBatch,
  batchHistory,
  cancelQueued,
  deleteBatch,
  downloadResults,
  formatImageDate,
  generatedImages,
  handleAdjustRetry,
  handleClearBatchList,
  handleClearCompletedQueue,
  hideBatch,
  historyError,
  historyShown,
  imageListCols,
  liveBatchHistory,
  loadBatchById,
  loadBatchHistory,
  modelName,
  openHistoryBatchGallery,
  openImageViewer,
  queue,
  setHistoryShown,
}) {
  const { t } = useUiTranslation();
  const [batchView, setBatchView] = useState(readBatchView);
  const chooseBatchView = (event, view) => {
    if (!view) return;
    setBatchView(view);
    try {
      localStorage.setItem(BATCH_VIEW_KEY, view);
    } catch {
      // The view still changes for this visit.
    }
  };
  const shownBatches = liveBatchHistory.slice(0, historyShown);
  // Batches the queue still holds unfinished cannot be deleted yet.
  const queuedIds = useMemo(
    () => new Set(queue.filter((q) => !TERMINAL_BATCH_STATUSES.has(q.status)).map((q) => q.batch_id)),
    [queue],
  );
  const batchProps = (batch) => ({
    batch,
    dateStr: formatImageDate(batch.created_at || batch.start_time || batch.end_time),
    onOpen: openHistoryBatchGallery,
    onLoad: loadBatchById,
    onHide: hideBatch,
    onDelete: deleteBatch,
    live: queuedIds.has(batch.batch_id),
    onDownload: downloadResults,
    onAdjustRetry: handleAdjustRetry,
  });
  const finished = activeBatch && ['completed', 'error', 'cancelled'].includes(activeBatch.status);
  return (
    <Box sx={{ p: 1.5, display: 'flex', flexDirection: 'column', gap: 2, flex: 1, minHeight: 0 }}>
    {queue.length > 0 && (
      <Box>
        <BatchQueuePanel dense queue={queue} onClearCompleted={handleClearCompletedQueue} onCancel={cancelQueued} />
      </Box>
    )}
    {/* Steps or guidance the backend changed for the open batch: a model's
        floor, or Auto's sampling for the model it rendered with. */}
    {activeBatch && (
      <BatchSamplingNotice
        batch={activeBatch}
        keyBase="imagesBatch.progress"
        modelName={modelName}
        sx={{ borderRadius: 1 }}
      />
    )}
    {/* A batch that ended before its first image has no gallery to carry its
        outcome or its retry, so both are said here. */}
    {finished && activeBatch.status !== 'completed' && generatedImages.length === 0 &&
      !(activeBatch.results || []).some((r) => r.success && r.image_path) && (
      <Alert
        severity={activeBatch.status === 'error' ? 'error' : 'warning'}
        sx={{ borderRadius: 1 }}
        action={
          <Button color="inherit" size="small" onClick={() => handleAdjustRetry(activeBatch.batch_id)} sx={{ textTransform: 'none', whiteSpace: 'nowrap' }}>
            {t('imagesBatch.progress.adjustRetry')}
          </Button>
        }
      >
        {activeBatch.status === 'error' ? t('imagesBatch.progress.endedFailed') : t('imagesBatch.progress.endedCancelled')}
        {activeBatch.status === 'error' && activeBatch.error && (
          <Typography variant="body2" sx={{ mt: 0.5, overflowWrap: 'anywhere' }}>{String(activeBatch.error)}</Typography>
        )}
      </Alert>
    )}
    {/* The open batch's images, with its download and retry on the heading. At
        most half the card; the images scroll under the heading. */}
    {
      (generatedImages.length > 0 || (activeBatch && activeBatch.results && activeBatch.results.some(r => r.success && r.image_path))) && (
        <Box sx={aboveListSectionSx} data-testid="image-open-batch">
            <Box sx={sectionHeadSx}>
              <Typography variant="overline" noWrap sx={sectionTitleSx}>
                {t('imagesBatch.gallery.title', { count: generatedImages.length || (activeBatch?.results?.filter(r => r.success && r.image_path).length || 0) })}
              </Typography>
              {activeBatch?.status === 'completed' && (
                <Tooltip title={t('imagesBatch.progress.download')}>
                  <IconButton size="small" onClick={() => downloadResults(activeBatch.batch_id)} aria-label={t('imagesBatch.progress.download')}>
                    <Download fontSize="small" />
                  </IconButton>
                </Tooltip>
              )}
              {finished && (
                <Tooltip title={t('imagesBatch.progress.adjustRetry')}>
                  <IconButton size="small" onClick={() => handleAdjustRetry(activeBatch.batch_id)} aria-label={t('imagesBatch.progress.adjustRetry')}>
                    <SettingsIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              )}
            </Box>

            <Box sx={aboveListBodySx}>
            <ImageList
              component="div"
              cols={imageListCols}
              gap={8}
              sx={{
                '& .MuiImageListItem-root': {
                  borderRadius: 1,
                  overflow: 'hidden',
                  cursor: 'pointer',
                },
                '& .MuiImageListItem-root:focus-visible': {
                  outline: '2px solid',
                  outlineColor: 'primary.main',
                  outlineOffset: -2,
                },
              }}
            >
              {generatedImages.map((image) => {
                // Prefer embedded batchId (from the result that created this image) to avoid
                // race conditions between setActiveBatch and setGeneratedImages during live polling.
                // Falls back to activeBatch for older data.
                const batchIdForUrl = image.batchId || (activeBatch && activeBatch.batch_id);
                // Always try thumbnail first if we have a filename for it.
                // Otherwise use the main image name (serving logic will fallback if needed).
                let thumbnailUrl = '';
                if (batchIdForUrl) {
                  const thumbName = image.thumbnailFilename || image.imageFilename;
                  if (thumbName) {
                    thumbnailUrl = `${API_BASE}/batch-image/image/${batchIdForUrl}/${encodeFilename(thumbName)}?thumbnail=true`;
                  }
                }

                return (
                  // The whole tile opens the picture, its caption bar included.
                  <ImageListItem
                    key={image.id}
                    component="div"
                    role="button"
                    tabIndex={0}
                    aria-label={t('imagesBatch.gallery.viewFull', { name: image.prompt || t('imagesBatch.gallery.generatedImage') })}
                    onClick={() => openImageViewer(image)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        openImageViewer(image);
                      }
                    }}
                  >
                    <img
                      src={thumbnailUrl}
                      alt={image.prompt || t('imagesBatch.gallery.generatedImage')}
                      loading="lazy"
                      decoding="async"
                      onError={(e) => {
                        console.error('Failed to load image thumbnail:', image.id, thumbnailUrl);
                        const batchIdForUrl = image.batchId || (activeBatch && activeBatch.batch_id);
                        // Robust fallback: always try the full original image (no ?thumbnail) before hiding.
                        // This ensures we show *something* even if dedicated thumbnail is missing or 404s.
                        if (image.imageFilename && batchIdForUrl && !e.target.dataset.fallbackAttempted) {
                          e.target.src = `${API_BASE}/batch-image/image/${batchIdForUrl}/${encodeFilename(image.imageFilename)}`;
                          e.target.dataset.fallbackAttempted = 'true';
                        } else if (!e.target.dataset.hidden) {
                          // Only hide as last resort
                          e.target.style.display = 'none';
                          e.target.dataset.hidden = 'true';
                        }
                      }}
                    />
                    <ImageListItemBar
                      title={image.prompt ? image.prompt.substring(0, 30) + '...' : t('imagesBatch.gallery.noPrompt')}
                      subtitle={[
                        image.metadata?.seed_used != null ? t('imagesBatch.gallery.seed', { seed: image.metadata.seed_used }) : null,
                        image.rewrittenPrompt ? t('imagesBatch.gallery.rewritten') : null,
                      ].filter(Boolean).join(' · ') || undefined}
                    />
                  </ImageListItem>
                );
              })}
            </ImageList>
            </Box>
        </Box>
      )
    }
    {/* Recent batches, as rows or thumbnails. Only this list scrolls; it reloads
        itself as batches finish, so there is no refresh button. */}
    <Box sx={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: listMinHeight }}>
        <Stack direction="row" sx={sectionHeadSx}>
          <Typography variant="overline" noWrap sx={sectionTitleSx}>
            {t('imagesBatch.history.title')}
          </Typography>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            {batchHistory.length > 0 && (
              <Tooltip title={t('imagesBatch.history.hideAll')}>
                <IconButton size="small" onClick={handleClearBatchList} aria-label={t('imagesBatch.history.hideAll')}>
                  <HideAllIcon fontSize="small" />
                </IconButton>
              </Tooltip>
            )}
            <ToggleButtonGroup
              size="small"
              exclusive
              value={batchView}
              onChange={chooseBatchView}
              sx={{ '& .MuiToggleButton-root': { px: 0.75, py: 0.4 } }}
            >
              <ToggleButton value="rows" aria-label={t('imagesBatch.history.viewRows')} title={t('imagesBatch.history.viewRows')}>
                <ViewListIcon sx={{ fontSize: 18 }} />
              </ToggleButton>
              <ToggleButton value="grid" aria-label={t('imagesBatch.history.viewGrid')} title={t('imagesBatch.history.viewGrid')}>
                <ViewModuleIcon sx={{ fontSize: 18 }} />
              </ToggleButton>
            </ToggleButtonGroup>
          </Stack>
        </Stack>

        <ResultsList
          hasMore={liveBatchHistory.length > historyShown}
          onLoadMore={() => setHistoryShown((n) => n + HISTORY_PAGE)}
          itemCount={shownBatches.length}
          moreLabel={t('imagesBatch.history.showMore', { count: Math.min(HISTORY_PAGE, liveBatchHistory.length - historyShown) })}
        >
          {batchView === 'rows' ? (
            <Box>
              {shownBatches.map((batch) => (
                <Box key={batch.batch_id} {...{ [RESULTS_KEY_ATTR]: batch.batch_id }}>
                  <BatchHistoryRow {...batchProps(batch)} />
                </Box>
              ))}
            </Box>
          ) : (
            // Top padding: the scroll area would clip the first row's hover lift.
            <Grid container spacing={2} sx={{ pt: 0.5 }}>
              {shownBatches.map((batch) => (
                <Grid key={batch.batch_id} size={{ xs: 6, sm: 4, md: 3 }} {...{ [RESULTS_KEY_ATTR]: batch.batch_id }}>
                  <BatchHistoryCard {...batchProps(batch)} />
                </Grid>
              ))}
            </Grid>
          )}

          {historyError && (
            <Alert
              severity="error"
              sx={{ mb: 1 }}
              action={<Button color="inherit" size="small" onClick={loadBatchHistory}>{t('imagesBatch.history.retry')}</Button>}
            >
              {t('imagesBatch.history.loadFailed', { reason: historyError })}
            </Alert>
          )}
          {batchHistory.length === 0 && !historyError && (
            <Box sx={{ textAlign: 'center', py: 4 }}>
              <ImageIcon sx={{ fontSize: 48, color: 'text.disabled', mb: 1 }} />
              <Typography variant="body2" sx={{ color: "text.secondary" }}>
                {t('imagesBatch.history.empty')}
              </Typography>
            </Box>
          )}
        </ResultsList>
    </Box>
    </Box>
  );
}

export default memo(ImageLibraryCard);
