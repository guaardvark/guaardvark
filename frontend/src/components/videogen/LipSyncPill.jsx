// A clip's lip-sync score (backend lip_sync_score) as a chip; nothing for a
// clip that was not rendered to a voice.
import React from "react";
import { Button, Chip, Tooltip } from "@mui/material";
import { lipSyncChip } from "../../utils/lipSync";
import { LIP_SYNC_CINEMA_SIZE, LIP_SYNC_SIZE } from "../../utils/videoSteps";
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
 * What a finished lip-sync clip can be made into on the same picture, voice
 * and seed: in full, or larger. Nothing for a clip with neither.
 *
 * @param {object}   result    a batch result with the server's `better_renders`
 * @param {Function} onRender  called with "full" or "cinema"
 */
export const BetterRenderButtons = ({ result, onRender }) => {
  const { t } = useUiTranslation();
  const offered = result?.better_renders || [];
  const size = LIP_SYNC_CINEMA_SIZE;
  // A quick clip is rendered in full before it is drawn larger, which takes both times.
  const cinemaHint = offered.includes("full")
    ? t("videoGenerator.lipSync.quickToCinemaHint", { size })
    : t("videoGenerator.lipSync.toCinemaHint", { size });
  return offered.map((better) => (
    <Tooltip key={better} arrow describeChild title={better === "cinema" ? cinemaHint : t("videoGenerator.lipSync.fullHint")}>
      <Button size="small" onClick={() => onRender(better)}>
        {better === "cinema" ? t("videoGenerator.lipSync.toCinema", { size }) : t("videoGenerator.lipSync.full")}
      </Button>
    </Tooltip>
  ));
};

/** Why a Cinema clip stayed at the smaller size; nothing for one that did not. */
export const CinemaNote = ({ cinema }) => {
  const { t } = useUiTranslation();
  if (!cinema?.problem) return null;
  return (
    <Tooltip arrow title={cinema.problem}>
      <Chip size="small" variant="outlined" color="warning" label={t("videoGenerator.lipSync.keptSize", { size: LIP_SYNC_SIZE })} />
    </Tooltip>
  );
};

export default LipSyncPill;
