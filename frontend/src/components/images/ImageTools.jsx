// frontend/src/components/images/ImageTools.jsx
// The Image Edit page's tools. Most choose what the settings beside the picture
// are for; rotate and flip act on the picture at once.

import React from "react";
import { Box, Button, IconButton, Stack, Tooltip, Typography } from "@mui/material";
import {
  AutoFixHigh as EditIcon,
  ContentCut as CutOutIcon,
  Crop as CropIcon,
  Face as FaceIcon,
  Flip as FlipIcon,
  OpenWith as ExpandIcon,
  PhotoSizeSelectLarge as UpscaleIcon,
  RotateLeft as RotateLeftIcon,
  RotateRight as RotateRightIcon,
} from "@mui/icons-material";

const GROUPS = [
  { id: "make", modes: ["identity"] },
  { id: "change", modes: ["edit", "crop", "expand", "upscale", "background"] },
];
const ICONS = { identity: FaceIcon, edit: EditIcon, crop: CropIcon, expand: ExpandIcon, upscale: UpscaleIcon, background: CutOutIcon };
const TURNS = [
  ["left", RotateLeftIcon],
  ["right", RotateRightIcon],
  ["mirror", FlipIcon],
  ["flip", FlipIcon, { transform: "rotate(90deg)" }],
];

/** The arrow keys step through the tools; Tab still reaches each one. */
const stepFocus = (e) => {
  const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
  if (!step) return;
  const buttons = Array.from(e.currentTarget.querySelectorAll("button:not([disabled])"));
  const at = buttons.indexOf(document.activeElement);
  if (at < 0) return;
  e.preventDefault();
  buttons[(at + step + buttons.length) % buttons.length].focus();
};

/**
 * @param {string} mode  the tool in use
 * @param {object} modes  capabilities by mode; null until they are read
 * @param {boolean} canTurn  there is a picture to rotate or flip, and nothing is being saved
 * @param {boolean} across  the tools in rows, for a narrow page
 */
const ImageTools = ({ mode, modes, onMode, onTurn, canTurn, across = false, t }) => (
  <Box role="toolbar" aria-label={t("imageEdit.tools.title")} onKeyDown={stepFocus}
    sx={{ display: "flex", flexDirection: across ? "row" : "column", flexWrap: across ? "wrap" : "nowrap", gap: across ? 0.5 : 1.5, p: across ? 0 : 1 }}>
    {GROUPS.map((group) => (
      <Box key={group.id} sx={across ? { display: "contents" } : undefined}>
        {!across && (
          <Typography variant="overline" sx={{ color: "text.secondary", lineHeight: 1.8, px: 0.5 }}>
            {t(`imageEdit.tools.${group.id}`)}
          </Typography>
        )}
        <Stack direction={across ? "row" : "column"} spacing={0.25} useFlexGap sx={across ? { display: "contents" } : undefined}>
          {group.modes.map((m) => {
            const Icon = ICONS[m];
            const missing = modes && !modes[m]?.available;
            return (
              <Button key={m} size="small" color="inherit" onClick={() => onMode(m)} aria-pressed={m === mode}
                variant={across ? "outlined" : "text"} startIcon={<Icon fontSize="small" />}
                sx={{ justifyContent: "flex-start", textAlign: "left", textTransform: "none", letterSpacing: 0, lineHeight: 1.25, py: 0.75,
                  borderColor: "divider", bgcolor: m === mode ? "action.selected" : "transparent",
                  color: m === mode ? "text.primary" : "text.secondary" }}>
                <span>
                  {t(`imageEdit.modes.${m}`)}
                  {missing && (
                    <Typography component="span" variant="caption" sx={{ display: "block", color: "text.secondary", lineHeight: 1.2 }}>
                      {t("imageEdit.unavailable")}
                    </Typography>
                  )}
                </span>
              </Button>
            );
          })}
        </Stack>
      </Box>
    ))}
    <Box>
      {!across && (
        <Typography variant="overline" sx={{ color: "text.secondary", lineHeight: 1.8, px: 0.5 }}>{t("imageEdit.tools.turn")}</Typography>
      )}
      <Stack direction="row" useFlexGap sx={{ flexWrap: "wrap" }}>
        {TURNS.map(([how, Icon, sx]) => (
          <Tooltip key={how} title={t(`imageEdit.tools.turns.${how}`)}>
            <span>
              <IconButton size="small" disabled={!canTurn} onClick={() => onTurn(how)} aria-label={t(`imageEdit.tools.turns.${how}`)}>
                <Icon fontSize="small" sx={sx} />
              </IconButton>
            </span>
          </Tooltip>
        ))}
      </Stack>
    </Box>
  </Box>
);

export default ImageTools;
