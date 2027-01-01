// Play or pause, and the moment shown over the whole length: on the timeline
// and under its preview. Kept apart so that only these are drawn while it plays.
import React from "react";
import { IconButton, Tooltip, Typography } from "@mui/material";
import PauseIcon from "@mui/icons-material/Pause";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import { usePlayerNow, usePlayerState } from "./useCutPlayer";
import { useUiTranslation } from "../../i18n";

/** A moment of the video, as 0:07.4. */
export const momentText = (s) => {
  const tenths = Math.round(Math.max(0, s) * 10);
  return `${Math.floor(tenths / 600)}:${String(Math.floor(tenths / 10) % 60).padStart(2, "0")}.${tenths % 10}`;
};

export const PlayButton = ({ player, disabled }) => {
  const { t } = useUiTranslation();
  const { playing } = usePlayerState(player);
  const label = t(playing ? "videoEditor.timeline.pause" : "videoEditor.timeline.play");
  return (
    <Tooltip title={label}>
      <span>
        <IconButton size="small" aria-label={label} disabled={disabled} onClick={player.toggle}>{playing ? <PauseIcon /> : <PlayArrowIcon />}</IconButton>
      </span>
    </Tooltip>
  );
};

export const PlayTime = ({ player, testid }) => {
  const now = usePlayerNow(player);
  return <Typography variant="caption" data-testid={testid} sx={{ fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" }}>{`${momentText(now)} / ${momentText(player.total)}`}</Typography>;
};
