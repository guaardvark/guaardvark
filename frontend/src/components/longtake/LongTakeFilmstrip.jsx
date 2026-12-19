// The keyframe row of a long take: one card per keyframe in shot order, and
// between each pair the stretch the video model fills (its length and the
// planner's note on what moves there). The note is a button only when the
// owner passes onEditMotion, which it does for engines that prompt each
// stretch on its own; otherwise onEditTurn makes the stretch a button that
// sets a quick camera turn inside it. A stretch with a turn shows when it is. Cards are dragged to reorder; the owner supplies the
// right-click menu and what the edits do. A dropped card takes its new place
// at once; if the owner's reorder fails, the row goes back to the take's order.

import React, { useState } from "react";
import PropTypes from "prop-types";
import { Box, ButtonBase, Chip, IconButton, Tooltip, Typography } from "@mui/material";
import MoreVertIcon from "@mui/icons-material/MoreVert";
import EastIcon from "@mui/icons-material/East";
import { longTakeFileUrl } from "../../api/longTakeService";
import { orderAfterDrop, previewOrder } from "./keyframeOrder";
import { useUiTranslation } from "../../i18n";

const CARD_WIDTH = 184;
const GAP_WIDTH = 136;

const STATUS_COLOR = { done: "success", stale: "warning", running: "info", failed: "error" };

const seconds = (value) => String(Math.round(Number(value) * 100) / 100);

const clamp = (lines) => ({
  display: "-webkit-box",
  WebkitLineClamp: lines,
  WebkitBoxOrient: "vertical",
  overflow: "hidden",
});

const LongTakeFilmstrip = ({ keyframes: takeKeyframes, segments: takeSegments, segmentSeconds, disabled, onReorder, onMenu, onEditMotion, onEditTurn, cardRef }) => {
  const { t } = useUiTranslation();
  const [dragIndex, setDragIndex] = useState(null);
  // The slot the dragged card would take: 0 is before the first card.
  const [dropSlot, setDropSlot] = useState(null);
  // A reorder on its way, shown over the keyframes it was made from. Once the
  // take comes back (a new keyframes array) or the call fails, it is dropped.
  const [pending, setPending] = useState(null);
  const shown = pending && pending.base === takeKeyframes
    ? previewOrder(takeKeyframes, takeSegments, pending.order)
    : { keyframes: takeKeyframes, segments: takeSegments };
  const { keyframes, segments } = shown;
  const busy = disabled || Boolean(pending && pending.base === takeKeyframes);

  const endDrag = () => {
    setDragIndex(null);
    setDropSlot(null);
  };

  const drop = () => {
    const from = takeKeyframes.findIndex((k) => k.index === dragIndex);
    const moved = busy || from < 0 || dropSlot == null ? null : orderAfterDrop(takeKeyframes.length, from, dropSlot);
    endDrag();
    if (!moved) return;
    const order = moved.map((position) => takeKeyframes[position].index);
    const entry = { base: takeKeyframes, order };
    setPending(entry);
    Promise.resolve()
      .then(() => onReorder(order))
      .catch(() => {})
      .finally(() => setPending((current) => (current === entry ? null : current)));
  };

  const bar = (active) => ({
    width: 3,
    alignSelf: "stretch",
    borderRadius: 1,
    flexShrink: 0,
    bgcolor: active ? "primary.main" : "transparent",
  });

  return (
    <Box
      sx={{ display: "flex", alignItems: "stretch", height: "100%", overflowX: "auto", overflowY: "hidden", p: 1.5, gap: 0.5 }}
      onDragOver={(e) => { if (dragIndex != null) e.preventDefault(); }}
      onDrop={(e) => { e.preventDefault(); drop(); }}
    >
      {keyframes.map((k, i) => {
        const url = longTakeFileUrl(k.url);
        const status = k.status || "pending";
        const segment = segments[i];
        return (
          <React.Fragment key={`${k.index}-${k.path || "none"}`}>
            <Box sx={bar(dragIndex != null && dropSlot === i)} />
            <Box
              ref={(el) => cardRef(k.index, el)}
              draggable={!busy}
              onDragStart={(e) => {
                e.dataTransfer.effectAllowed = "move";
                e.dataTransfer.setData("text/plain", String(k.index));
                setDragIndex(k.index);
              }}
              onDragEnd={endDrag}
              onDragOver={(e) => {
                if (dragIndex == null) return;
                e.preventDefault();
                const rect = e.currentTarget.getBoundingClientRect();
                setDropSlot(e.clientX < rect.left + rect.width / 2 ? i : i + 1);
              }}
              onContextMenu={(e) => onMenu(e, k.index)}
              sx={{
                width: CARD_WIDTH,
                flexShrink: 0,
                display: "flex",
                flexDirection: "column",
                borderRadius: 2,
                border: 1,
                borderColor: "divider",
                bgcolor: "background.paper",
                overflow: "hidden",
                cursor: busy ? "default" : "grab",
                opacity: dragIndex === k.index ? 0.4 : 1,
              }}
            >
              <Box sx={{ position: "relative", flex: 1, minHeight: 56, bgcolor: "#000" }}>
                {url ? (
                  <img
                    src={url}
                    alt={k.frame || ""}
                    draggable={false}
                    style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover" }}
                  />
                ) : (
                  <Typography
                    variant="caption"
                    sx={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center", color: "grey.500" }}
                  >
                    {t("longTake.strip.noPicture")}
                  </Typography>
                )}
                <Chip
                  size="small"
                  label={t("longTake.strip.at", { seconds: seconds(k.t ?? i * segmentSeconds) })}
                  sx={{ position: "absolute", top: 6, left: 6, bgcolor: "rgba(0,0,0,0.65)", color: "#fff", height: 20 }}
                />
                <Tooltip title={t("longTake.strip.menu")}>
                  <IconButton
                    size="small"
                    aria-label={t("longTake.strip.menu")}
                    onClick={(e) => onMenu(e, k.index)}
                    sx={{ position: "absolute", top: 2, right: 2, color: "#fff", bgcolor: "rgba(0,0,0,0.45)", p: 0.25, "&:hover": { bgcolor: "rgba(0,0,0,0.7)" } }}
                  >
                    <MoreVertIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              </Box>
              <Box sx={{ p: 0.75, flexShrink: 0 }}>
                <Typography variant="caption" title={k.frame || ""} sx={{ ...clamp(2), lineHeight: 1.3, minHeight: "2.6em" }}>
                  {k.frame || ""}
                </Typography>
                <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, mt: 0.5 }}>
                  <Tooltip title={status === "failed" && k.error ? k.error : ""}>
                    <Chip
                      size="small"
                      variant="outlined"
                      color={STATUS_COLOR[status] || "default"}
                      label={t(`longTake.keyframeStatus.${status}`, { defaultValue: status })}
                      sx={{ height: 20 }}
                    />
                  </Tooltip>
                  <Typography variant="caption" noWrap sx={{ opacity: 0.6 }}>
                    {t(`longTake.source.${k.source}`, { defaultValue: "" })}
                  </Typography>
                  {k.source === "edit" && k.edit_check?.ignored && status === "done" && (
                    <Tooltip title={t("longTake.editCheck.ignoredHelp", { tries: k.edit_check.tries })}>
                      <Chip size="small" variant="outlined" color="warning" label={t("longTake.editCheck.ignored")} sx={{ height: 20 }} />
                    </Tooltip>
                  )}
                </Box>
              </Box>
            </Box>
            {i === keyframes.length - 1 && <Box sx={bar(dragIndex != null && dropSlot === keyframes.length)} />}
            {segment && (
              <ButtonBase
                  disabled={busy || !(onEditMotion || onEditTurn)}
                  title={t(onEditMotion ? "longTake.strip.editMotion" : onEditTurn ? "longTake.strip.editTurn" : "longTake.strip.note")}
                  onClick={() => (onEditMotion || onEditTurn)?.(segment.index)}
                  sx={{
                    width: GAP_WIDTH,
                    flexShrink: 0,
                    alignSelf: "center",
                    flexDirection: "column",
                    alignItems: "stretch",
                    textAlign: "left",
                    borderRadius: 1.5,
                    p: 0.75,
                    "&:hover": { bgcolor: "action.hover" },
                    // The note stays readable when it is not a button.
                    "&.Mui-disabled": { pointerEvents: "auto", cursor: "default" },
                  }}
                >
                  <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, opacity: 0.7 }}>
                    <Box sx={{ flex: 1, height: "1px", bgcolor: "text.secondary" }} />
                    <Typography variant="caption" sx={{ fontWeight: "bold" }}>
                      {t("longTake.strip.stretch", { seconds: seconds((takeKeyframes[i + 1]?.t - takeKeyframes[i]?.t) || segmentSeconds) })}
                    </Typography>
                    <EastIcon sx={{ fontSize: 14 }} />
                  </Box>
                  <Typography variant="caption" sx={{ ...clamp(3), lineHeight: 1.3, mt: 0.5, opacity: segment.motion ? 0.85 : 0.5 }}>
                    {segment.motion || t("longTake.strip.noMotion")}
                  </Typography>
                  {segment.turn && (
                    <Chip
                      size="small"
                      color="info"
                      variant="outlined"
                      label={t("longTake.turn.chip", { from: seconds(segment.turn.start_s), to: seconds(segment.turn.start_s + segment.turn.length_s) })}
                      sx={{ height: 20, mt: 0.5, alignSelf: "flex-start" }}
                    />
                  )}
              </ButtonBase>
            )}
          </React.Fragment>
        );
      })}
    </Box>
  );
};

LongTakeFilmstrip.propTypes = {
  keyframes: PropTypes.array.isRequired,
  segments: PropTypes.array.isRequired,
  segmentSeconds: PropTypes.number.isRequired,
  disabled: PropTypes.bool,
  onReorder: PropTypes.func.isRequired,
  onMenu: PropTypes.func.isRequired,
  onEditMotion: PropTypes.func,
  onEditTurn: PropTypes.func,
  cardRef: PropTypes.func.isRequired,
};

export default LongTakeFilmstrip;
