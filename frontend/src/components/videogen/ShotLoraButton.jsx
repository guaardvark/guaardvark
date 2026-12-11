// One cut's or shot's own video LoRAs: a chip that says whether it follows the
// video's choice, opening the LoRA chips for the model that cut renders on.

import React, { useMemo, useState } from "react";
import { Box, Button, Chip, Popover, Typography } from "@mui/material";
import VideoLoraPanel, { offeredFor } from "./VideoLoraPanel";
import { useUiTranslation } from "../../i18n";

/**
 * @param {Array<string>} models         the model(s) this cut renders on
 * @param {Array<object>} rows           rows of GET /batch-video/models
 * @param {Array<{id: string}>|null} value  the cut's own list; null or undefined follows the video
 * @param {function} onChange            called with the next list, or null to follow the video again
 */
const ShotLoraButton = ({ models, rows, value, onChange, disabled = false }) => {
  const { t } = useUiTranslation();
  const [anchor, setAnchor] = useState(null);
  const offered = useMemo(() => offeredFor(rows, models), [rows, models]);
  const own = Array.isArray(value);
  // Nothing to choose from and nothing chosen: the control stays out of the way.
  if (!offered.adapters.length && !own) return null;
  return (
    <>
      <Chip
        size="small"
        variant={own ? "filled" : "outlined"}
        color={own ? "secondary" : "default"}
        disabled={disabled}
        label={own ? t("videoGenerator.loras.shotOwn", { count: value.length }) : t("videoGenerator.loras.shotInherit")}
        onClick={(e) => setAnchor(e.currentTarget)}
        aria-haspopup="dialog"
      />
      <Popover
        open={Boolean(anchor)}
        anchorEl={anchor}
        onClose={() => setAnchor(null)}
        anchorOrigin={{ vertical: "bottom", horizontal: "left" }}
      >
        <Box sx={{ p: 1.5, maxWidth: 420, display: "flex", flexDirection: "column", gap: 1 }}>
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {t("videoGenerator.loras.shotHint")}
          </Typography>
          <VideoLoraPanel
            models={models}
            rows={rows}
            encoder={false}
            disabled={disabled}
            value={{ adapters: own ? value : [] }}
            onChange={(next) => onChange(next.adapters || [])}
          />
          {own && (
            <Button size="small" sx={{ alignSelf: "flex-start" }} disabled={disabled} onClick={() => { onChange(null); setAnchor(null); }}>
              {t("videoGenerator.loras.shotReset")}
            </Button>
          )}
        </Box>
      </Popover>
    </>
  );
};

export default ShotLoraButton;
