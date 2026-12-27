// The symbols a clip-by-clip take is directed with: a heading on a clip (which
// way its character goes relative to the camera) and a bridge point on the
// join where a clip begins (how the take crosses from the clip before). The
// take view lists which exist (take.directions); these draw them.
import React from "react";
import { Box, MenuItem, TextField } from "@mui/material";
import CameraswitchIcon from "@mui/icons-material/Cameraswitch";
import DirectionsWalkIcon from "@mui/icons-material/DirectionsWalk";
import EastIcon from "@mui/icons-material/East";
import NorthIcon from "@mui/icons-material/North";
import PauseCircleIcon from "@mui/icons-material/PauseCircle";
import PlayCircleIcon from "@mui/icons-material/PlayCircle";
import SouthIcon from "@mui/icons-material/South";
import TrendingFlatIcon from "@mui/icons-material/TrendingFlat";
import UTurnLeftIcon from "@mui/icons-material/UTurnLeft";
import WestIcon from "@mui/icons-material/West";
import { useUiTranslation } from "../../i18n";

const ARROWS = { toward: SouthIcon, away: NorthIcon, left: WestIcon, right: EastIcon };
const BRIDGE_ICONS = {
  continue: TrendingFlatIcon, character_turn: UTurnLeftIcon, camera_turn: CameraswitchIcon,
  come_to_rest: PauseCircleIcon, start_moving: PlayCircleIcon,
};

// A walking figure with the arrow of the way it goes: down is toward the camera, up is away from it.
export const HeadingSymbol = ({ heading, size = 14 }) => {
  const Arrow = ARROWS[heading];
  if (!Arrow) return null;
  return (
    <Box component="span" data-heading={heading} sx={{ display: "inline-flex", alignItems: "center", lineHeight: 0 }}>
      <DirectionsWalkIcon sx={{ fontSize: size }} />
      <Arrow sx={{ fontSize: size * 0.8, ml: "-3px" }} />
    </Box>
  );
};

export const BridgeSymbol = ({ bridge, size = 14 }) => {
  const Icon = BRIDGE_ICONS[bridge];
  return Icon ? <Icon data-bridge={bridge} sx={{ fontSize: size }} /> : null;
};

// What the clip as made did against its heading, as a sentence; empty until it is read.
export const headingVerdict = (t, seg) => {
  if (seg?.state !== "ready" || !seg.heading || seg.heading_kept == null) return "";
  return seg.heading_kept ? t("longTake.directions.headingKept")
    : t("longTake.directions.headingMissed", { read: t(`longTake.directions.reads.${seg.heading_read}`) });
};

export const bridgeVerdict = (t, seg) => {
  // The take view judges a bridge point only on clips made since it was placed.
  if (!seg?.bridge_point || seg.bridge_kept == null) return "";
  return t(seg.bridge_kept ? "longTake.directions.bridgeKept" : "longTake.directions.bridgeMissed");
};

// The same two choices as fields, for the clip's dialog: no dragging needed.
export const DirectionFields = ({ take, seg, position, disabled, onHeading, onBridge }) => {
  const { t } = useUiTranslation();
  const offered = take?.directions;
  if (!offered || !seg || seg.own) return null;
  const field = (label, value, names, kind, onSet, testid) => (
    <TextField select size="small" label={label} value={value || ""} disabled={disabled} sx={{ flex: 1, minWidth: 180 }}
      data-testid={testid} onChange={(e) => onSet(e.target.value || null)}>
      <MenuItem value="">{t("longTake.directions.none")}</MenuItem>
      {names.map((name) => (
        <MenuItem key={name} value={name}>
          <Box sx={{ display: "inline-flex", alignItems: "center", gap: 1 }}>
            {kind === "heading" ? <HeadingSymbol heading={name} size={18} /> : <BridgeSymbol bridge={name} size={18} />}
            {t(`longTake.directions.${kind}.${name}`)}
          </Box>
        </MenuItem>
      ))}
    </TextField>
  );
  const verdicts = [headingVerdict(t, seg), position > 0 ? bridgeVerdict(t, seg) : ""].filter(Boolean);
  return (
    <Box sx={{ mt: 1.5 }}>
      <Box sx={{ display: "flex", flexWrap: "wrap", gap: 1 }}>
        {onHeading && field(t("longTake.directions.headingLabel"), seg.heading, offered.headings || [], "heading", onHeading, "clip-heading")}
        {onBridge && position > 0 && field(t("longTake.directions.bridgeLabel", { before: position }), seg.bridge_point,
          offered.bridges || [], "bridge", onBridge, "clip-bridge")}
      </Box>
      {verdicts.length > 0 && (
        <Box data-testid="clip-directions-verdict" sx={{ mt: 0.75, fontSize: 13, opacity: 0.85 }}>{verdicts.join(" ")}</Box>
      )}
    </Box>
  );
};
