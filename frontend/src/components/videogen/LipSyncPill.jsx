// A clip's lip-sync score (backend lip_sync_score) as a chip; nothing for a
// clip that was not rendered to a voice.
import React from "react";
import { Chip, Tooltip } from "@mui/material";
import { lipSyncChip } from "../../utils/lipSync";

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

export default LipSyncPill;
