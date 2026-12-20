// The take's queued renders, newest first: each is the take as it stood when
// Render was pressed. A finished one becomes the take's newest render and can
// be played here; the take stays editable while they wait and run, so a person
// can render, change something, render again, and compare.

import React from "react";
import PropTypes from "prop-types";
import { Box, Chip, IconButton, Stack, Tooltip, Typography } from "@mui/material";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import StopIcon from "@mui/icons-material/Stop";
import CloseIcon from "@mui/icons-material/Close";
import { useUiTranslation } from "../../i18n";

const STATUS_COLOR = { done: "success", rendering: "info", queued: "default", failed: "error", stopped: "warning", missing: "warning" };

const clock = (totalSeconds) => {
  const s = Math.max(0, Math.floor(totalSeconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

const RenderQueue = ({ rows, playingUrl, versionUrl, now, onPlay, onStop, onRemove }) => {
  const { t } = useUiTranslation();
  if (!rows?.length) return null;
  return (
    <Stack spacing={0.5} sx={{ maxHeight: 180, overflowY: "auto" }}>
      <Typography variant="caption" sx={{ fontWeight: "bold", opacity: 0.7 }}>{t("longTake.queue.title")}</Typography>
      {rows.map((row) => {
        const url = row.version_id ? versionUrl(row.version_id) : null;
        const active = row.status === "queued" || row.status === "rendering";
        const elapsed = row.status === "rendering" && row.started_at ? clock(now / 1000 - Number(row.started_at)) : null;
        return (
          <Box key={row.id} sx={{ display: "flex", alignItems: "center", gap: 0.75, px: 0.75, py: 0.25, borderRadius: 1,
            bgcolor: url && url === playingUrl ? "action.selected" : "transparent" }}>
            <Typography variant="body2" sx={{ fontWeight: 600, minWidth: 28 }}>#{row.number}</Typography>
            <Chip size="small" variant="outlined" color={STATUS_COLOR[row.status] || "default"} sx={{ height: 20 }}
              label={t(`longTake.queue.status.${row.status}`, { defaultValue: row.status })} />
            <Typography variant="caption" noWrap title={row.error || ""} sx={{ flex: 1, minWidth: 0, opacity: 0.75 }}>
              {row.status === "done" && row.version_number
                ? t("longTake.queue.version", { number: row.version_number, time: row.seconds ? clock(row.seconds) : "–" })
                : row.error
                  ? row.error
                  : elapsed
                    ? [elapsed, row.phase ? t(`longTake.progress.phase.${row.phase}`, { defaultValue: "" }) : ""].filter(Boolean).join(" · ")
                    : ""}
            </Typography>
            {url && (
              <Tooltip title={t("longTake.queue.play")}>
                <IconButton size="small" aria-label={t("longTake.queue.play")} onClick={() => onPlay(url)} sx={{ p: 0.25 }}>
                  <PlayArrowIcon fontSize="small" />
                </IconButton>
              </Tooltip>
            )}
            {active && (
              <Tooltip title={t("longTake.queue.stop")}>
                <IconButton size="small" aria-label={t("longTake.queue.stop")} onClick={() => onStop(row.id)} sx={{ p: 0.25 }}>
                  <StopIcon fontSize="small" />
                </IconButton>
              </Tooltip>
            )}
            <Tooltip title={t("longTake.queue.remove")}>
              <IconButton size="small" aria-label={t("longTake.queue.remove")} onClick={() => onRemove(row.id)} sx={{ p: 0.25 }}>
                <CloseIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          </Box>
        );
      })}
    </Stack>
  );
};

RenderQueue.propTypes = {
  rows: PropTypes.array,
  playingUrl: PropTypes.string,
  versionUrl: PropTypes.func.isRequired,
  now: PropTypes.number.isRequired,
  onPlay: PropTypes.func.isRequired,
  onStop: PropTypes.func.isRequired,
  onRemove: PropTypes.func.isRequired,
};

export default RenderQueue;
