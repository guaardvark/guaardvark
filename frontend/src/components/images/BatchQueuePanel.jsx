// frontend/src/components/images/BatchQueuePanel.jsx
//
// The image batch queue as a card: each batch in line with its place,
// progress, status and a cancel button while it can still be stopped. Image
// and infographic batches share one worker, so both pages list every batch
// and name the infographic ones. Rows come from useImageBatchQueue.

import React from 'react';
import {
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  IconButton,
  LinearProgress,
  Stack,
  Tooltip,
  Typography,
} from '@mui/material';
import { Close as CloseIcon } from '@mui/icons-material';
import { POLLABLE_STATUSES, TERMINAL_BATCH_STATUSES } from '../../hooks/useImageBatchQueue';
import { useUiTranslation } from '../../i18n';

const statusColor = (status) => {
  if (status === 'running') return 'primary';
  if (status === 'completed') return 'success';
  if (status === 'cancelled') return 'warning';
  if (status === 'error') return 'error';
  return 'default';
};

/**
 * @param {Object} props
 * @param {Object[]} props.queue - rows from useImageBatchQueue
 * @param {(batchId: string) => void} props.onCancel
 * @param {() => void} props.onClearCompleted
 * @param {boolean} [props.dense]  a plain section with a small heading and one line per
 *   batch, for sitting at the top of another card instead of being a card of its own
 */
const BatchQueuePanel = ({ queue, onCancel, onClearCompleted, dense = false }) => {
  const { t } = useUiTranslation();
  if (!queue.length) return null;

  const Frame = dense ? React.Fragment : Card;
  const Inner = dense ? React.Fragment : CardContent;
  const frameProps = dense ? {} : { sx: { mb: 3, boxShadow: 2, borderRadius: 2 } };
  const innerProps = dense ? {} : { sx: { p: { xs: 2, sm: 3 } } };

  return (
    <Frame {...frameProps}>
      <Inner {...innerProps}>
        <Stack direction="row" sx={{ alignItems: "center", justifyContent: "space-between", mb: dense ? 0.75 : 2 }}>
          <Typography
            variant={dense ? "overline" : "h6"}
            sx={dense ? { color: 'text.secondary', lineHeight: 1.6 } : { fontWeight: 600 }}
          >
            {t('imagesBatch.queue.title')}
          </Typography>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            {queue.some((q) => TERMINAL_BATCH_STATUSES.has(q.status)) && (
              <Button
                size="small"
                variant="outlined"
                color="inherit"
                onClick={onClearCompleted}
                sx={{ textTransform: 'none', borderRadius: 1 }}
              >
                {t('imagesBatch.queue.clearCompleted')}
              </Button>
            )}
            <Chip
              label={t('imagesBatch.queue.active', { count: queue.filter((q) => POLLABLE_STATUSES.has(q.status)).length })}
              size="small"
              color="primary"
              variant="outlined"
            />
          </Stack>
        </Stack>
        <Stack
          spacing={dense ? 0.5 : 1}
          // About five lines, then it scrolls, so the queue never pushes the results down.
          sx={dense ? { maxHeight: 172, overflowY: 'auto', pr: 0.25 } : undefined}
          data-testid="image-queue-strip"
        >
          {queue.map((q, idx) => {
            const total = q.total_images || 0;
            const done = (q.completed_images || 0) + (q.failed_images || 0);
            const pct = total > 0 ? Math.round((done / total) * 100) : 0;
            const cancellable = POLLABLE_STATUSES.has(q.status);
            if (dense) {
              const progress = q.failed_images > 0
                ? t('imagesBatch.queue.progressFailed', { done, total, failed: q.failed_images })
                : t('imagesBatch.queue.progress', { done, total });
              return (
                <Box
                  key={q.batch_id}
                  sx={{
                    position: 'relative',
                    overflow: 'hidden',
                    // A row that hides its overflow may be shrunk to nothing by the
                    // capped list around it; the list scrolls instead.
                    flexShrink: 0,
                    px: 0.75,
                    border: '1px solid',
                    borderColor: q.is_running ? 'primary.main' : 'divider',
                    borderRadius: 1,
                    bgcolor: q.is_running ? 'action.hover' : 'transparent',
                  }}
                >
                  <Stack direction="row" spacing={1} sx={{ alignItems: 'center', minHeight: 28 }}>
                    <Typography variant="caption" sx={{ fontFamily: 'monospace', color: 'text.secondary', minWidth: 22 }}>
                      #{idx + 1}
                    </Typography>
                    <Typography
                      variant="body2"
                      noWrap
                      title={q.kind === 'infographic' ? `${q.display_name || q.batch_id} · ${t('imagesBatch.queue.infographic')}` : (q.display_name || q.batch_id)}
                      sx={{ flex: 1, minWidth: 0, fontSize: '0.8rem' }}
                    >
                      {q.display_name || q.batch_id}
                    </Typography>
                    <Typography variant="caption" noWrap sx={{ color: 'text.secondary' }}>
                      {progress}
                    </Typography>
                    <Typography
                      variant="caption"
                      noWrap
                      sx={{
                        fontWeight: 600,
                        letterSpacing: 0.3,
                        color: statusColor(q.status) === 'default' ? 'text.secondary' : `${statusColor(q.status)}.main`,
                      }}
                    >
                      {(q.status || '').toUpperCase()}
                    </Typography>
                    {cancellable && (
                      <Tooltip
                        title={q.status === 'running' ? t('imagesBatch.queue.cancelRunning') : t('imagesBatch.queue.remove')}
                        arrow
                      >
                        <IconButton
                          size="small"
                          onClick={() => onCancel(q.batch_id)}
                          aria-label={t('imagesBatch.queue.cancelAria')}
                          sx={{ p: 0.25 }}
                        >
                          <CloseIcon sx={{ fontSize: 16 }} />
                        </IconButton>
                      </Tooltip>
                    )}
                  </Stack>
                  {q.status === 'running' && (
                    <LinearProgress
                      variant="determinate"
                      value={pct}
                      sx={{ position: 'absolute', left: 0, right: 0, bottom: 0, height: 2 }}
                    />
                  )}
                </Box>
              );
            }
            return (
              <Box
                key={q.batch_id}
                sx={{
                  p: dense ? 0.75 : 1.5,
                  border: '1px solid',
                  borderColor: q.is_running ? 'primary.main' : 'divider',
                  borderRadius: 1,
                  bgcolor: q.is_running ? 'action.hover' : 'transparent',
                }}
              >
                <Stack direction="row" spacing={1.5} sx={{ alignItems: "center" }}>
                  <Chip
                    label={`#${idx + 1}`}
                    size="small"
                    variant="outlined"
                    sx={{ minWidth: 44, fontFamily: 'monospace' }}
                  />
                  <Box sx={{ flex: 1, minWidth: 0 }}>
                    <Typography variant="body2" noWrap title={q.display_name || q.batch_id}>
                      {q.display_name || q.batch_id}
                    </Typography>
                    <Typography variant="caption" sx={{ color: "text.secondary" }}>
                      {q.failed_images > 0
                        ? t('imagesBatch.queue.progressFailed', { done, total, failed: q.failed_images })
                        : t('imagesBatch.queue.progress', { done, total })}
                    </Typography>
                  </Box>
                  {q.kind === 'infographic' && (
                    <Chip label={t('imagesBatch.queue.infographic')} size="small" variant="outlined" />
                  )}
                  <Chip label={(q.status || '').toUpperCase()} size="small" color={statusColor(q.status)} />
                  {cancellable && (
                    <Tooltip
                      title={q.status === 'running' ? t('imagesBatch.queue.cancelRunning') : t('imagesBatch.queue.remove')}
                      arrow
                    >
                      <IconButton
                        size="small"
                        onClick={() => onCancel(q.batch_id)}
                        aria-label={t('imagesBatch.queue.cancelAria')}
                      >
                        <CloseIcon fontSize="small" />
                      </IconButton>
                    </Tooltip>
                  )}
                </Stack>
                {q.status === 'running' && (
                  <LinearProgress variant="determinate" value={pct} sx={{ mt: 1, height: 4, borderRadius: 2 }} />
                )}
              </Box>
            );
          })}
        </Stack>
      </Inner>
    </Frame>
  );
};

export default BatchQueuePanel;
