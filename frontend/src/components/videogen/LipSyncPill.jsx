// A clip's lip-sync score (backend lip_sync_score) as a chip; nothing for a
// clip that was not rendered to a voice.
import React from "react";
import { Button, Chip, Tooltip } from "@mui/material";
import { lipSyncChip } from "../../utils/lipSync";
import { useUiTranslation } from "../../i18n";

/** @param {object|null} record  the clip's `metadata.lip_sync` */
const LipSyncPill = ({ record }) => {
  const chip = lipSyncChip(record);
  if (!chip) return null;
  return (
    <Tooltip arrow title={chip.tooltip}>
      <Chip size="small" variant="outlined" color={chip.color} label={chip.label} data-testid="lip-sync-pill" />
    </Tooltip>
  );
};

/**
 * Renders a quick lip-sync clip again at the talking model's full settings, on
 * the same picture, voice and seed. Nothing for a clip that has no fuller render.
 *
 * @param {object}   result    a batch result
 * @param {Function} onRender
 */
export const FullRenderButton = ({ result, onRender }) => {
  const { t } = useUiTranslation();
  if (!result?.success || !result.metadata?.can_render_full) return null;
  return (
    <Tooltip arrow describeChild title={t("videoGenerator.lipSync.fullHint")}>
      <Button size="small" onClick={onRender}>{t("videoGenerator.lipSync.full")}</Button>
    </Tooltip>
  );
};

export default LipSyncPill;
