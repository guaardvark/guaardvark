// frontend/src/components/models/CommercialBlock.jsx
import React from "react";
import { Chip, Tooltip, Typography } from "@mui/material";
import BlockIcon from "@mui/icons-material/Block";
import { useUiTranslation } from "../../i18n";

/**
 * How a model list shows a row that Commercial-safe models (Settings >
 * Generation) refuses. The backend sets `commercial_blocked` and writes the
 * sentence in `commercial_block_reason`, naming the licence; a list shows
 * the chip where its Install or Select control would be and the sentence
 * under the row, so the model stays visible with the reason beside it.
 */
export const isCommercialBlocked = (row) => Boolean(row?.commercial_blocked);

export const CommercialBlockChip = ({ row, sx }) => {
  const { t } = useUiTranslation();
  if (!isCommercialBlocked(row)) return null;
  return (
    <Tooltip title={row.commercial_block_reason || ""}>
      <Chip
        icon={<BlockIcon />}
        label={t("models.shared.notCommercial")}
        size="small"
        color="warning"
        variant="outlined"
        data-testid="commercial-blocked-chip"
        sx={sx}
      />
    </Tooltip>
  );
};

export const CommercialBlockNote = ({ row, sx }) => {
  if (!isCommercialBlocked(row) || !row.commercial_block_reason) return null;
  return (
    <Typography
      component="span"
      variant="caption"
      data-testid="commercial-blocked-reason"
      sx={{ color: "warning.main", display: "block", mt: 0.5, ...sx }}
    >
      {row.commercial_block_reason}
    </Typography>
  );
};
