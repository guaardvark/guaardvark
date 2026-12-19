// The Infographic Results card: what is rendering and what has been made. The
// queue (only while it holds something), the open batch with its pictures and
// tools, and the recent infographics, as plain sections of the one card.

import React, { memo, useMemo, useState } from 'react';
import {
  Alert,
  Box,
  Chip,
  Grid,
  IconButton,
  LinearProgress,
  Skeleton,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
} from '@mui/material';
import {
  Close as CloseIcon,
  Download,
  Settings as AdjustIcon,
  ViewList as ViewListIcon,
  ViewModule as ViewModuleIcon,
} from '@mui/icons-material';
import BatchHistoryCard from '../BatchHistoryCard';
import BatchHistoryRow from '../BatchHistoryRow';
import BatchQueuePanel from '../BatchQueuePanel';
import ResultsList, { RESULTS_KEY_ATTR, aboveListBodySx, aboveListSectionSx } from '../../results/ResultsList';
import { POLLABLE_STATUSES, TERMINAL_BATCH_STATUSES } from '../../../hooks/useImageBatchQueue';
import { useUiTranslation } from '../../../i18n';

const sectionHeadSx = { display: 'flex', alignItems: 'center', gap: 0.5, mb: 0.75, minHeight: 30 };
const sectionTitleSx = { color: 'text.secondary', lineHeight: 1.6, flex: 1, minWidth: 0 };

// Recent infographics drawn at first, and added each time the end of the list shows.
const HISTORY_PAGE = 12;

// Recent infographics as rows or thumbnails; the choice is kept per browser.
const VIEW_KEY = 'infographicBatchView';
const readView = () => {
  try {
    return localStorage.getItem(VIEW_KEY) === 'grid' ? 'grid' : 'rows';
  } catch {
    return 'rows';
  }
};

const ASPECT_CSS = { '16:9': '16 / 9', '1:1': '1', '9:16': '9 / 16', '4:5': '4 / 5', '3:2': '3 / 2' };

// Tile width by how many pictures the batch holds: one picture gets the card.
const tileMin = (count) => (count <= 1 ? '100%' : count <= 4 ? '240px' : '160px');

function InfographicResultsCard({
  currentBatch,
  currentBatchId,
  formatDate,
  history,
  imageUrl,
  modelName,
  onAdjustRetry,
  onCancel,
  onClearCompleted,
  onCloseBatch,
  onDeleteBatch,
  onDownloadBatch,
  onHideBatch,
  onOpenBatch,
  onOpenImage,
  queue,
  results,
}) {
  const { t } = useUiTranslation();
  const [view, setView] = useState(readView);
  const [shown, setShown] = useState(HISTORY_PAGE);
  const chooseView = (_e, next) => {
    if (!next) return;
    setView(next);
    try {
      localStorage.setItem(VIEW_KEY, next);
    } catch {
      // The view still changes for this visit.
    }
  };

  const total = currentBatch?.total_images || 0;
  const failed = currentBatch?.failed_images || 0;
  const done = (currentBatch?.completed_images || 0) + failed;
  const running = !currentBatch || POLLABLE_STATUSES.has(currentBatch.status);
  // Pictures still to come hold their place in the batch's own shape.
  const pending = currentBatch && running ? Math.max(0, total - done) : 0;
  const shape = ASPECT_CSS[currentBatch?.retry_data?.specs?.[0]?.aspect] || ASPECT_CSS['16:9'];
  const tiles = results.length + pending;
  const single = tiles <= 1;

  // Batches the queue still holds unfinished cannot be deleted yet.
  const queuedIds = useMemo(
    () => new Set(queue.filter((q) => !TERMINAL_BATCH_STATUSES.has(q.status)).map((q) => q.batch_id)),
    [queue],
  );
  const batchProps = (batch) => ({
    batch,
    dateStr: formatDate(batch.start_time),
    onOpen: onOpenBatch,
    onLoad: (batchId) => onOpenBatch({ batch_id: batchId }),
    onHide: onHideBatch,
    onDelete: onDeleteBatch,
    live: queuedIds.has(batch.batch_id),
    onDownload: onDownloadBatch,
    onAdjustRetry,
  });
  const shownHistory = history.slice(0, shown);

  return (
    <Box sx={{ p: 1.5, display: 'flex', flexDirection: 'column', gap: 2, flex: 1, minHeight: 0 }}>
      {queue.length > 0 && (
        <Box>
          <BatchQueuePanel dense queue={queue} onCancel={onCancel} onClearCompleted={onClearCompleted} />
        </Box>
      )}

      {/* The open batch: its name, state and tools on the heading, then its pictures.
          At most half the card; the pictures scroll under the heading. */}
      {currentBatchId && (
        <Box sx={aboveListSectionSx} data-testid="infographic-open-batch">
          <Box sx={sectionHeadSx}>
            <Typography variant="subtitle2" noWrap title={currentBatch?.display_name || currentBatchId} sx={{ flex: 1, minWidth: 0 }}>
              {currentBatch?.display_name || currentBatchId}
            </Typography>
            {currentBatch && (
              <Chip size="small" variant="outlined" label={t('images.infographic.progress', { done, total })} />
            )}
            {failed > 0 && (
              <Chip size="small" color="error" variant="outlined" label={t('images.infographic.failedCount', { count: failed })} />
            )}
            {currentBatch?.status === 'completed' && (
              <Tooltip title={t('imagesBatch.progress.download')}>
                <IconButton size="small" onClick={() => onDownloadBatch(currentBatchId)} aria-label={t('imagesBatch.progress.download')}>
                  <Download fontSize="small" />
                </IconButton>
              </Tooltip>
            )}
            {currentBatch && !running && currentBatch.retry_data && (
              <Tooltip title={t('images.batchCard.adjustRetry')}>
                <IconButton size="small" onClick={() => onAdjustRetry(currentBatchId)} aria-label={t('images.batchCard.adjustRetry')}>
                  <AdjustIcon fontSize="small" />
                </IconButton>
              </Tooltip>
            )}
            <Tooltip title={t('images.infographic.closeBatch')}>
              <IconButton size="small" onClick={onCloseBatch} aria-label={t('images.infographic.closeBatch')}>
                <CloseIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          </Box>

          <Box sx={aboveListBodySx}>
          {running && (
            <Box sx={{ mb: 1 }}>
              <LinearProgress
                variant={total ? 'determinate' : 'indeterminate'}
                value={total ? Math.round((done / total) * 100) : 0}
                sx={{ height: 4, borderRadius: 2 }}
              />
              <Typography variant="caption" sx={{ color: 'text.secondary' }}>
                {currentBatch?.status === 'running'
                  ? t('images.infographic.generatingHint', { model: modelName })
                  : t('images.infographic.waiting')}
              </Typography>
            </Box>
          )}
          {currentBatch?.error && !running && (
            <Alert severity="error" sx={{ py: 0, mb: 1 }}>{currentBatch.error}</Alert>
          )}

          {tiles > 0 && (
            <Box
              sx={{
                display: 'grid',
                gridTemplateColumns: single ? 'minmax(0, 1fr)' : `repeat(auto-fill, minmax(${tileMin(tiles)}, 1fr))`,
                gap: 1,
              }}
            >
              {results.map((r, idx) => (
                <Box
                  key={r.id}
                  component="button"
                  type="button"
                  onClick={() => onOpenImage(idx)}
                  sx={{
                    p: 0, border: 1, borderColor: 'divider', borderRadius: 1, overflow: 'hidden',
                    cursor: 'pointer', bgcolor: 'grey.900', position: 'relative', display: 'flex',
                    justifyContent: 'center',
                  }}
                >
                  <img
                    // One picture is shown at reading size, so it gets the full render.
                    src={imageUrl(currentBatchId, r.path, !single)}
                    alt={t('images.infographic.resultAlt')}
                    loading="lazy"
                    style={single
                      ? { maxWidth: '100%', maxHeight: '40vh', display: 'block', objectFit: 'contain' }
                      : { width: '100%', display: 'block' }}
                  />
                  {r.seed != null && (
                    <Chip
                      size="small"
                      label={t('images.infographic.seed', { seed: r.seed })}
                      sx={{ position: 'absolute', bottom: 4, left: 4, height: 18, fontSize: '0.65rem', bgcolor: 'rgba(0,0,0,0.7)', color: 'white' }}
                    />
                  )}
                </Box>
              ))}
              {Array.from({ length: pending }, (_unused, idx) => (
                <Skeleton
                  key={`pending-${idx}`}
                  variant="rounded"
                  animation={idx === 0 && currentBatch?.status === 'running' ? 'wave' : false}
                  sx={{ width: '100%', height: 'auto', aspectRatio: shape, maxHeight: single ? '40vh' : undefined }}
                />
              ))}
            </Box>
          )}
          </Box>
        </Box>
      )}

      {/* Recent infographics, as rows or thumbnails. Only this list scrolls; it
          reloads itself as batches finish, so there is no refresh button. */}
      <Box sx={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 200 }}>
        <Box sx={sectionHeadSx}>
          <Typography variant="overline" noWrap sx={sectionTitleSx}>
            {t('images.infographic.recent')}
          </Typography>
          <ToggleButtonGroup
            size="small"
            exclusive
            value={view}
            onChange={chooseView}
            sx={{ '& .MuiToggleButton-root': { px: 0.75, py: 0.4 } }}
          >
            <ToggleButton value="rows" aria-label={t('imagesBatch.history.viewRows')} title={t('imagesBatch.history.viewRows')}>
              <ViewListIcon sx={{ fontSize: 18 }} />
            </ToggleButton>
            <ToggleButton value="grid" aria-label={t('imagesBatch.history.viewGrid')} title={t('imagesBatch.history.viewGrid')}>
              <ViewModuleIcon sx={{ fontSize: 18 }} />
            </ToggleButton>
          </ToggleButtonGroup>
        </Box>

        <ResultsList
          hasMore={history.length > shown}
          onLoadMore={() => setShown((n) => n + HISTORY_PAGE)}
          itemCount={shownHistory.length}
          moreLabel={t('imagesBatch.history.showMore', { count: Math.min(HISTORY_PAGE, history.length - shown) })}
        >
          {history.length === 0 && (
            <Typography variant="body2" sx={{ color: 'text.secondary', textAlign: 'center', py: 3 }}>
              {currentBatchId ? t('images.infographic.noRecent') : t('images.infographic.previewEmpty')}
            </Typography>
          )}
          {view === 'rows' ? (
            <Box>
              {shownHistory.map((batch) => (
                <Box key={batch.batch_id} {...{ [RESULTS_KEY_ATTR]: batch.batch_id }}>
                  <BatchHistoryRow {...batchProps(batch)} />
                </Box>
              ))}
            </Box>
          ) : (
            // Top padding: the scroll area would clip the first row's hover lift.
            <Grid container spacing={1.5} sx={{ pt: 0.5 }}>
              {shownHistory.map((batch) => (
                <Grid key={batch.batch_id} size={{ xs: 6, sm: 4, md: 3 }} {...{ [RESULTS_KEY_ATTR]: batch.batch_id }}>
                  <BatchHistoryCard {...batchProps(batch)} />
                </Grid>
              ))}
            </Grid>
          )}
        </ResultsList>
      </Box>
    </Box>
  );
}

export default memo(InfographicResultsCard);
