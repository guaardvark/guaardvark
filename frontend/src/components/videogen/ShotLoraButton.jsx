// One cut's or shot's own video LoRAs: a chip that says whether it follows the
// video's choice, opening the LoRA chips for the model that cut renders on.

import React, { useMemo, useState } from "react";
import { Box, Button, Chip, Popover, Typography } from "@mui/material";
import VideoLoraPanel, { offeredFor } from "./VideoLoraPanel";
import { uniquePicks } from "../../utils/loraPicks";
import { useUiTranslation } from "../../i18n";

/**
 * The chip and its popover, for any kind of LoRA list a cut or shot can own.
 * @param {Array|null} value        the cut's own list; null or undefined follows the video
 * @param {function} onChange       called with null to follow the video again
 * @param {boolean} offered         whether there is anything to pick from
 * @param {{inherit: string, own: function, hint: string, reset: string}} labels
 * @param {React.ReactNode} children  the LoRA chips
 */
export const ShotLoraPopover = ({ value, onChange, offered, labels, disabled = false, children }) => {
  const [anchor, setAnchor] = useState(null);
  const own = Array.isArray(value);
  // Nothing to choose from and nothing chosen: the control stays out of the way.
  if (!offered && !own) return null;
  return (
    <>
      <Chip
        size="small"
        variant={own ? "filled" : "outlined"}
        color={own ? "secondary" : "default"}
        disabled={disabled}
        label={own ? labels.own(uniquePicks(value).length) : labels.inherit}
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
            {labels.hint}
          </Typography>
          {children}
          {own && (
            <Button size="small" sx={{ alignSelf: "flex-start" }} disabled={disabled} onClick={() => { onChange(null); setAnchor(null); }}>
              {labels.reset}
            </Button>
          )}
        </Box>
      </Popover>
    </>
  );
};

/**
 * @param {Array<string>} models         the model(s) this cut renders on
 * @param {Array<object>} rows           rows of GET /batch-video/models
 * @param {Array<{id: string}>|null} value  the cut's own list; null or undefined follows the video
 * @param {function} onChange            called with the next list, or null to follow the video again
 */
const ShotLoraButton = ({ models, rows, value, onChange, disabled = false }) => {
  const { t } = useUiTranslation();
  const offered = useMemo(() => offeredFor(rows, models), [rows, models]);
  return (
    <ShotLoraPopover
      value={value}
      onChange={onChange}
      offered={offered.adapters.length > 0}
      disabled={disabled}
      labels={{
        inherit: t("videoGenerator.loras.shotInherit"),
        own: (count) => t("videoGenerator.loras.shotOwn", { count }),
        hint: t("videoGenerator.loras.shotHint"),
        reset: t("videoGenerator.loras.shotReset"),
      }}
    >
      <VideoLoraPanel
        models={models}
        rows={rows}
        encoder={false}
        disabled={disabled}
        value={{ adapters: Array.isArray(value) ? value : [] }}
        onChange={(next) => onChange(next.adapters || [])}
      />
    </ShotLoraPopover>
  );
};

export default ShotLoraButton;
