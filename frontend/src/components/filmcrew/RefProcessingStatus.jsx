import React, { useEffect, useRef } from 'react';
import { Box, LinearProgress, Typography } from '@mui/material';
import { useOptionalProgressSelector } from '../../contexts/UnifiedProgressContext';
import { useUiTranslation } from '../../i18n';

// Uploaded reference photos are captioned in the background (character.process_refs).
// The subject carries the last saved record as `ref_processing`; the footer job for
// the upload carries the same record live in additional_data.

const ACTIVE = new Set(['queued', 'running']);
const TERMINAL_JOB = new Set(['complete', 'end', 'error', 'cancelled', 'failed']);

const isRefJob = (p, subjectId) => {
  const ad = p?.additional_data || {};
  return ad.operation === 'process_refs' && String(ad.subject_id) === String(subjectId);
};

const jobFinished = (p) => TERMINAL_JOB.has(String(p?.status || '').toLowerCase());

/** Whether a processing record still has photos to read. */
export const refProcessingActive = (record) => ACTIVE.has(record?.status);

/**
 * The newest processing record for a subject: the live one from its upload job
 * when that is newer than the subject's saved one. `onSettled` runs once for
 * each upload job that finishes, so the caller can reload the subject.
 */
export function useRefProcessing(subject, onSettled) {
  const subjectId = subject?.id;
  // Running jobs first: a finished job lingers in the list for a while after a new upload starts.
  const job = useOptionalProgressSelector((state) => {
    if (subjectId == null) return null;
    let finished = null;
    for (const p of state.activeProcesses.values()) {
      if (!isRefJob(p, subjectId)) continue;
      if (!jobFinished(p)) return p;
      finished = finished || p;
    }
    return finished;
  });

  const settled = useRef(new Set());
  const onSettledRef = useRef(onSettled);
  onSettledRef.current = onSettled;
  useEffect(() => {
    if (!job || !jobFinished(job)) return;
    const key = job.job_id || job.id;
    if (settled.current.has(key)) return;
    settled.current.add(key);
    onSettledRef.current?.();
  }, [job]);

  const saved = subject?.ref_processing || null;
  const live = job?.additional_data?.ref_processing || null;
  if (live && (!saved || (live.updated_at || 0) >= (saved.updated_at || 0))) return live;
  return saved;
}

/**
 * "Reading photos 12 / 82" with a bar while photos are processed, or the reason
 * when they could not be read. Renders nothing once they were read cleanly.
 */
export default function RefProcessingStatus({ record, dense = false, sx }) {
  const { t } = useUiTranslation();
  if (!record) return null;

  if (refProcessingActive(record)) {
    const total = record.total || 0;
    const done = Math.min(record.done || 0, total);
    const counting = record.phase === 'captioning' && total > 0;
    let label;
    if (record.phase === 'identity') label = t('filmCrew.refProcessing.identity');
    else if (record.status === 'queued') label = t('filmCrew.refProcessing.queued', { count: total });
    else label = t('filmCrew.refProcessing.reading', { done, total });
    return (
      <Box sx={{ mt: dense ? 0.75 : 1, ...sx }} role="status">
        <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', mb: 0.25 }}>
          {label}
        </Typography>
        <LinearProgress
          variant={counting ? 'determinate' : 'indeterminate'}
          value={counting ? (100 * done) / total : undefined}
          aria-label={label}
        />
      </Box>
    );
  }

  const note = (color, text, role) => (
    <Typography variant="caption" role={role}
                sx={{ color, display: 'block', mt: dense ? 0.75 : 1, ...sx }}>
      {text}
    </Typography>
  );

  if (record.status === 'failed') {
    return note('error.main', t('filmCrew.refProcessing.failed', {
      reason: record.error || t('filmCrew.refProcessing.unknownReason'),
    }), 'alert');
  }

  const lines = [];
  if (record.failed > 0) {
    lines.push(t('filmCrew.refProcessing.someFailed', {
      count: record.failed,
      reason: record.failed_reason || t('filmCrew.refProcessing.unknownReason'),
    }));
  }
  if (record.identity_error) {
    lines.push(t('filmCrew.refProcessing.identityFailed', { reason: record.identity_error }));
  }
  return lines.length ? note('warning.main', lines.join(' ')) : null;
}
