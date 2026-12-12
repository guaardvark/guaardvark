// The confirmation behind "Approve & Render": what the render will queue, on
// which video model, and how long the clips take when the model records a
// measured time (GET /production/<id>/render-plan).

import React, { useEffect, useState } from 'react';
import { Alert, Box, Typography } from '@mui/material';
import { ConfirmActionDialog } from '../settings/ui';
import { getRenderPlan } from '../../api/productionService';
import { useUiTranslation, translate } from '../../i18n';

const durationText = (seconds) => {
  const minutes = Math.max(1, Math.ceil(seconds / 60));
  return minutes < 60
    ? translate('filmCrew.renderConfirm.durationMinutes', { minutes })
    : translate('filmCrew.renderConfirm.durationHours', { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
};

// The measured time of one clip, to the second: rounded to minutes it would
// not add up to the total beside it.
const perClipText = (seconds) => {
  const whole = Math.round(seconds);
  return whole < 60
    ? translate('filmCrew.renderConfirm.durationSeconds', { seconds: whole })
    : translate('filmCrew.renderConfirm.durationMinutesSeconds', { minutes: Math.floor(whole / 60), seconds: whole % 60 });
};

const estimateBasis = (estimate) => {
  const measured = estimate.measured || {};
  const values = {
    perClip: perClipText(estimate.seconds_per_clip),
    width: measured.width,
    height: measured.height,
    frames: measured.frames,
    steps: measured.steps,
    vram: measured.card_vram_gb,
  };
  return measured.card_vram_gb
    ? translate('filmCrew.renderConfirm.basis', values)
    : translate('filmCrew.renderConfirm.basisNoCard', values);
};

const planFacts = (plan, shotCount) => {
  const clips = plan?.clips ?? shotCount;
  const facts = [{
    label: translate('filmCrew.renderConfirm.clips'),
    value: plan?.unit === 'scene'
      ? translate('filmCrew.renderConfirm.clipsScene', { clips, shots: plan.shots })
      : translate('filmCrew.renderConfirm.clipsShot', { clips }),
  }];
  if (!plan) return facts;
  if (plan.kept > 0) {
    facts.push({
      label: translate('filmCrew.renderConfirm.kept'),
      value: translate('filmCrew.renderConfirm.keptValue', { kept: plan.kept, clips }),
    });
  }
  if (plan.model_name) {
    facts.push({ label: translate('filmCrew.renderConfirm.model'), value: plan.model_name });
  }
  if (plan.talking > 0) {
    facts.push({
      label: translate('filmCrew.renderConfirm.talking'),
      value: translate('filmCrew.renderConfirm.talkingValue', { count: plan.talking, model: plan.talking_model_name }),
    });
  }
  if (plan.speed_profile === 'standard') {
    facts.push({
      label: translate('filmCrew.renderConfirm.profile'),
      value: translate('filmCrew.renderConfirm.profileStandard'),
    });
  }
  if (plan.steps) {
    facts.push({ label: translate('filmCrew.renderConfirm.steps'), value: plan.steps });
  }
  if (plan.width && plan.height) {
    facts.push({
      label: translate('filmCrew.renderConfirm.size'),
      value: translate('filmCrew.renderConfirm.sizeValue', {
        width: plan.width, height: plan.height, frames: plan.max_frames, fps: plan.fps,
      }),
    });
  }
  if (plan.model_name) {
    const duration = plan.estimate ? durationText(plan.estimate.seconds) : null;
    let value = translate('filmCrew.renderConfirm.timeNone');
    if (duration) {
      value = plan.estimate.upper_bound
        ? translate('filmCrew.renderConfirm.timeUpTo', { duration })
        : translate('filmCrew.renderConfirm.timeAbout', { duration });
    }
    facts.push({ label: translate('filmCrew.renderConfirm.time'), value });
  }
  return facts;
};

const RenderConfirmDialog = ({ open, productionId, shotCount, flaggedShots = [], onConfirm, onClose }) => {
  const { t } = useUiTranslation();
  const [plan, setPlan] = useState(null);
  const [loading, setLoading] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);

  useEffect(() => {
    if (!open || productionId == null) return undefined;
    let current = true;
    setPlan(null);
    setLoadFailed(false);
    setLoading(true);
    getRenderPlan(productionId)
      .then((data) => { if (current) setPlan(data); })
      .catch(() => { if (current) setLoadFailed(true); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [open, productionId]);

  const flagged = flaggedShots.length > 0;
  // Clips an earlier render left standing are not rendered again.
  const count = (plan?.clips ?? shotCount) - (plan?.kept || 0);

  return (
    <ConfirmActionDialog
      open={open}
      // Starting a render removes nothing, so the neutral form: no red, no "cannot be undone".
      reversible
      title={flagged ? t('filmCrew.storyboard.renderAnywayTitle') : t('filmCrew.renderConfirm.title')}
      description={plan?.unit === 'scene'
        ? t('filmCrew.renderConfirm.descriptionScene', { count })
        : t('filmCrew.renderConfirm.descriptionShot', { count })}
      facts={planFacts(plan, shotCount)}
      confirmLabel={flagged ? t('filmCrew.storyboard.renderAnyway') : t('filmCrew.storyboard.approveAll')}
      confirmDisabled={loading}
      onConfirm={onConfirm}
      onClose={onClose}
      extra={(
        <>
          {loading && (
            <Typography variant="caption" sx={{ color: 'text.secondary' }}>
              {t('filmCrew.renderConfirm.loading')}
            </Typography>
          )}
          {plan?.estimate && (
            <Typography variant="caption" sx={{ color: 'text.secondary' }}>
              {estimateBasis(plan.estimate)}
            </Typography>
          )}
          {plan?.problem && (
            <Alert severity="warning">{t('filmCrew.renderConfirm.problem', { reason: plan.problem })}</Alert>
          )}
          {loadFailed && <Alert severity="warning">{t('filmCrew.renderConfirm.loadFailed')}</Alert>}
          {flagged && (
            <Box>
              <Typography variant="body2" sx={{ mb: 1 }}>
                {t('filmCrew.storyboard.flaggedCount', { count: flaggedShots.length })}
              </Typography>
              {flaggedShots.map((shot) => (
                <Typography key={shot.id} variant="body2" sx={{ ml: 2 }}>
                  {t('filmCrew.storyboard.sceneShot', { scene: shot.scene_number, shot: shot.shot_number })}
                  {shot.curator_advice?.reason ? `: ${shot.curator_advice.reason}` : ''}
                </Typography>
              ))}
              <Typography variant="body2" sx={{ mt: 1 }}>
                {t('filmCrew.storyboard.renderAnywayHint')}
              </Typography>
            </Box>
          )}
        </>
      )}
    />
  );
};

export default RenderConfirmDialog;
