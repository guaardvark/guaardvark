// frontend/src/components/share/RecipeDropOverlay.jsx
import React from "react";
import { Box, Typography } from "@mui/material";
import { alpha } from "@mui/material/styles";
import ReplayIcon from "@mui/icons-material/Replay";

/**
 * Page-wide highlight while a file is dragged over a generator page
 * (hooks/usePageFileDrop.js). It ignores the pointer, so the drag keeps
 * reaching the page underneath.
 *
 * @param {boolean} active
 * @param {string} label what a drop will do
 * @param {string} [hint]
 */
const RecipeDropOverlay = ({ active, label, hint }) => {
  if (!active) return null;
  return (
    <Box
      data-testid="recipe-drop-overlay"
      sx={(theme) => ({
        position: "fixed",
        inset: 12,
        zIndex: theme.zIndex.modal - 1,
        pointerEvents: "none",
        border: `2px dashed ${theme.palette.primary.main}`,
        borderRadius: 2,
        bgcolor: alpha(theme.palette.background.default, 0.72),
        backdropFilter: "blur(2px)",
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        gap: 1,
        textAlign: "center",
        px: 3,
      })}
    >
      <ReplayIcon color="primary" sx={{ fontSize: 44 }} />
      <Typography variant="h6" color="primary" sx={{ fontWeight: 600 }}>{label}</Typography>
      {hint && <Typography variant="body2" sx={{ color: "text.secondary", maxWidth: 520 }}>{hint}</Typography>}
    </Box>
  );
};

export default RecipeDropOverlay;
