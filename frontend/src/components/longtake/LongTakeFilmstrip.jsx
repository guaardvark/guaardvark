// The keyframe row of a long take, laid out like a strip of film: one card per
// keyframe in shot order, each keeping its picture's own shape (`aspect`), and
// between each pair a small square for the stretch the video model fills. The
// square shows the stretch's length, whether it has a note on what moves and
// whether it has a quick camera turn; hovering it shows the note, and a click
// opens the stretch in a dialog where the note is read and edited
// (onSaveMotion). What is saved there is what the render is told.
//
// In that dialog `stretchTools(index, draft)` puts the owner's own buttons
// (the wand) beside the note, given the text typed so far, and onEditTurn adds
// a button that sets a quick camera turn. `suggestions[index]` ({text, at})
// opens the stretch's dialog holding a text the owner proposes; each `at` is
// shown once, and suggestions already there when the strip mounts are taken as
// seen. A suggestion for another stretch waits while the open dialog holds
// unsaved typing, and opens when that dialog closes. Cards are dragged to reorder; the owner supplies the right-click
// menu and what the edits do. A dropped card takes its new place at once; if
// the owner's reorder fails, the row goes back to the take's order. A wheel
// turn over the row makes the keyframes bigger or smaller (useStripZoom).

import React, { useEffect, useRef, useState } from "react";
import PropTypes from "prop-types";
import {
  Box,
  Button,
  ButtonBase,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import MoreVertIcon from "@mui/icons-material/MoreVert";
import EastIcon from "@mui/icons-material/East";
import ThreeSixtyIcon from "@mui/icons-material/ThreeSixty";
import ZoomInIcon from "@mui/icons-material/ZoomIn";
import { longTakeFileUrl } from "../../api/longTakeService";
import { orderAfterDrop, previewOrder } from "./keyframeOrder";
import useStripZoom from "./useStripZoom";
import { useUiTranslation } from "../../i18n";

// At zoom 1 about eight keyframes and their stretch squares fit a 1800 px row.
const CARD_BASE_WIDTH = 176;
const SQUARE = 30;
const SQUARE_MARGIN = 8;
const BAR_WIDTH = 3;

const STATUS_COLOR = { done: "success", stale: "warning", running: "info", failed: "error" };

const seconds = (value) => String(Math.round(Number(value) * 100) / 100);

const clamp = (lines) => ({
  display: "-webkit-box",
  WebkitLineClamp: lines,
  WebkitBoxOrient: "vertical",
  overflow: "hidden",
});

// A keyframe's picture in its own shape, or the "no picture" text.
const Picture = ({ keyframe, aspect, children }) => {
  const { t } = useUiTranslation();
  const url = longTakeFileUrl(keyframe?.url);
  return (
    <Box sx={{ position: "relative", width: "100%", bgcolor: "#000", flexShrink: 0 }} style={{ aspectRatio: String(aspect) }}>
      {url ? (
        <img
          src={url}
          alt={keyframe.frame || ""}
          draggable={false}
          style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover" }}
        />
      ) : (
        <Typography
          variant="caption"
          sx={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center", color: "grey.500", textAlign: "center" }}
        >
          {t("longTake.strip.noPicture")}
        </Typography>
      )}
      {children}
    </Box>
  );
};

Picture.propTypes = {
  keyframe: PropTypes.object,
  aspect: PropTypes.number.isRequired,
  children: PropTypes.node,
};

// The square between two keyframes: the stretch's length, a filled dot when it
// has a note and an empty one when not, and a turn mark when it has a turn.
const StretchSquare = ({ segment, number, length, top, onOpen }) => {
  const { t } = useUiTranslation();
  const note = segment.motion || "";
  const shortLength = seconds(Math.round(Number(length) * 10) / 10);
  return (
    <Box sx={{ position: "relative", flexShrink: 0, alignSelf: "flex-start", px: `${SQUARE_MARGIN}px` }} style={{ marginTop: top }}>
      <Box sx={{ position: "absolute", left: 0, right: 0, top: SQUARE / 2, height: "1px", bgcolor: "text.secondary", opacity: 0.5 }} />
      <Tooltip title={note || t("longTake.strip.noMotion")} placement="top">
        <ButtonBase
          aria-label={t("longTake.strip.openStretch", { n: number, seconds: length })}
          onClick={onOpen}
          sx={{
            position: "relative",
            width: SQUARE,
            height: SQUARE,
            flexDirection: "column",
            gap: "3px",
            border: 1,
            borderColor: note ? "primary.main" : "divider",
            borderRadius: 1,
            bgcolor: "background.paper",
            "&:hover": { bgcolor: "action.hover" },
          }}
        >
          <Typography component="span" sx={{ fontSize: 9, lineHeight: 1, fontWeight: "bold", opacity: 0.8, whiteSpace: "nowrap" }}>
            {t("longTake.strip.stretch", { seconds: shortLength })}
          </Typography>
          <Box
            component="span"
            sx={{ width: 7, height: 7, borderRadius: "50%", border: 1, borderColor: note ? "primary.main" : "text.disabled", bgcolor: note ? "primary.main" : "transparent" }}
          />
          {segment.turn && (
            <ThreeSixtyIcon sx={{ position: "absolute", top: -7, right: -7, fontSize: 13, color: "info.main", bgcolor: "background.paper", borderRadius: "50%" }} />
          )}
        </ButtonBase>
      </Tooltip>
    </Box>
  );
};

StretchSquare.propTypes = {
  segment: PropTypes.object.isRequired,
  number: PropTypes.number.isRequired,
  length: PropTypes.string.isRequired,
  top: PropTypes.number.isRequired,
  onOpen: PropTypes.func.isRequired,
};

// One stretch opened to read or edit its note. Enter or Save keeps the text,
// Shift+Enter starts a new line, Escape or Cancel closes without saving.
// While the take is busy the note can be read but not changed.
const StretchDialog = ({ segment, number, from, to, length, aspect, draft, onDraft, disabled, onSave, onClose, onTurn, tools }) => {
  const { t } = useUiTranslation();
  const save = () => {
    if (disabled) return;
    const text = draft.trim();
    if (text && text !== (segment.motion || "")) onSave(segment.index, text);
    onClose();
  };
  return (
    <Dialog open onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle sx={{ pb: 1 }}>
        {t("longTake.strip.stretchTitle", { n: number, from: number, to: number + 1, seconds: length })}
      </DialogTitle>
      <DialogContent>
        <Box sx={{ display: "flex", alignItems: "center", gap: 1, mb: 1.5 }}>
          <Box sx={{ flex: 1, borderRadius: 1, overflow: "hidden" }}><Picture keyframe={from} aspect={aspect} /></Box>
          <EastIcon sx={{ opacity: 0.6 }} />
          <Box sx={{ flex: 1, borderRadius: 1, overflow: "hidden" }}><Picture keyframe={to} aspect={aspect} /></Box>
        </Box>
        <TextField
          autoFocus
          fullWidth
          multiline
          minRows={3}
          maxRows={10}
          value={draft}
          placeholder={t("longTake.strip.noMotion")}
          onChange={(e) => onDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              save();
            }
          }}
          slotProps={{ htmlInput: { "aria-label": t("longTake.strip.editMotion"), readOnly: disabled } }}
        />
        <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, mt: 1, flexWrap: "wrap" }}>
          {tools}
          {onTurn && (
            <Tooltip title={t("longTake.strip.editTurn")}>
              <span>
                <IconButton size="small" disabled={disabled} aria-label={t("longTake.strip.editTurn")} onClick={() => onTurn(segment.index)}>
                  <ThreeSixtyIcon fontSize="small" />
                </IconButton>
              </span>
            </Tooltip>
          )}
          {segment.turn && (
            <Chip
              size="small"
              color="info"
              variant="outlined"
              label={t("longTake.turn.chip", { from: seconds(segment.turn.start_s), to: seconds(segment.turn.start_s + segment.turn.length_s) })}
              sx={{ height: 22 }}
            />
          )}
        </Box>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{t("longTake.strip.cancel")}</Button>
        <Button variant="contained" onClick={save} disabled={disabled}>{t("longTake.strip.save")}</Button>
      </DialogActions>
    </Dialog>
  );
};

StretchDialog.propTypes = {
  segment: PropTypes.object.isRequired,
  number: PropTypes.number.isRequired,
  from: PropTypes.object,
  to: PropTypes.object,
  length: PropTypes.string.isRequired,
  aspect: PropTypes.number.isRequired,
  draft: PropTypes.string.isRequired,
  onDraft: PropTypes.func.isRequired,
  disabled: PropTypes.bool,
  onSave: PropTypes.func.isRequired,
  onClose: PropTypes.func.isRequired,
  onTurn: PropTypes.func,
  tools: PropTypes.node,
};

const LongTakeFilmstrip = ({
  keyframes: takeKeyframes,
  segments: takeSegments,
  segmentSeconds,
  disabled,
  onReorder,
  onMenu,
  onSaveMotion,
  onEditTurn,
  stretchTools,
  suggestions,
  cardRef,
  aspect = 16 / 9,
}) => {
  const { t } = useUiTranslation();
  const root = useRef(null);
  // The zoom at which every keyframe fits the strip's width and height; the
  // strip starts there until the person zooms with the wheel.
  const fitZoom = (el) => {
    const count = Math.max(1, takeKeyframes.length);
    const shape = Number(aspect) > 0 ? Number(aspect) : 16 / 9;
    const style = getComputedStyle(el);
    const width = el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    const height = el.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
    const card = el.querySelector("[data-strip-card]");
    // What a card needs below its picture (caption and chips), measured when a card is there.
    const below = card ? Math.max(0, card.offsetHeight - card.offsetWidth / shape) : 80;
    const gaps = (count - 1) * (SQUARE + 2 * SQUARE_MARGIN) + (count + 1) * BAR_WIDTH;
    const byWidth = (width - gaps) / (count * CARD_BASE_WIDTH);
    const byHeight = ((height - below) * shape) / CARD_BASE_WIDTH;
    return 0.97 * Math.min(byWidth, byHeight);
  };
  const [zoom] = useStripZoom(root, fitZoom, `${takeKeyframes.length}:${aspect}`);
  const [dragIndex, setDragIndex] = useState(null);
  // The slot the dragged card would take: 0 is before the first card.
  const [dropSlot, setDropSlot] = useState(null);
  // A reorder on its way, shown over the keyframes it was made from. Once the
  // take comes back (a new keyframes array) or the call fails, it is dropped.
  const [pending, setPending] = useState(null);
  // The stretch whose dialog is open, by segment index, and the text typed in it.
  const [open, setOpen] = useState(null);
  // The last suggestion shown per stretch. It lives here, not in a child that a
  // new keyframe picture remounts, and starts with the suggestions present at
  // mount, so hiding and showing the strip never reopens an old one.
  const shownSuggestions = useRef(null);
  if (shownSuggestions.current === null) {
    shownSuggestions.current = Object.fromEntries(
      Object.entries(suggestions || {}).map(([key, s]) => [key, { at: s?.at, text: s?.text }]),
    );
  }
  // A suggestion that arrived while another stretch's dialog held unsaved typing.
  const heldSuggestion = useRef(null);
  const openRef = useRef(open);
  openRef.current = open;

  const shown = pending && pending.base === takeKeyframes
    ? previewOrder(takeKeyframes, takeSegments, pending.order)
    : { keyframes: takeKeyframes, segments: takeSegments };
  const { keyframes, segments } = shown;
  const busy = disabled || Boolean(pending && pending.base === takeKeyframes);

  const ratio = Number(aspect) > 0 ? Number(aspect) : 16 / 9;
  const cardWidth = Math.round(CARD_BASE_WIDTH * zoom);
  // The square sits on the middle of the picture (the card's border is 1 px).
  const squareTop = Math.max(0, Math.round(1 + cardWidth / ratio / 2 - SQUARE / 2));
  // A stretch's length comes from the take's own keyframe times.
  const stretchSeconds = (position) => seconds((takeKeyframes[position + 1]?.t - takeKeyframes[position]?.t) || segmentSeconds);

  useEffect(() => {
    if (!suggestions) return;
    let latest = null;
    Object.entries(suggestions).forEach(([key, suggestion]) => {
      if (!suggestion?.text) return;
      const seen = shownSuggestions.current[key];
      if (seen && seen.at === suggestion.at && seen.text === suggestion.text) return;
      shownSuggestions.current[key] = { at: suggestion.at, text: suggestion.text };
      if (!latest || (suggestion.at ?? 0) >= (latest.at ?? 0)) latest = { index: Number(key), text: suggestion.text, at: suggestion.at };
    });
    if (!latest) return;
    const current = openRef.current;
    if (current && current.index !== latest.index) {
      const saved = takeSegments.find((s) => s.index === current.index)?.motion || "";
      if (current.draft.trim() !== saved.trim()) {
        heldSuggestion.current = latest;
        return;
      }
    }
    heldSuggestion.current = null;
    setOpen({ index: latest.index, draft: latest.text });
    // Only a new suggestion opens the dialog; the segments are read as they are then.
  }, [suggestions]);

  // Closing a dialog opens a suggestion that waited for it.
  const closeDialog = () => {
    const held = heldSuggestion.current;
    heldSuggestion.current = null;
    setOpen(held ? { index: held.index, draft: held.text } : null);
  };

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
    width: BAR_WIDTH,
    alignSelf: "stretch",
    borderRadius: 1,
    flexShrink: 0,
    bgcolor: active ? "primary.main" : "transparent",
  });

  const openPosition = open ? segments.findIndex((s) => s.index === open.index) : -1;
  const openSegment = openPosition >= 0 ? segments[openPosition] : null;

  return (
    <Box sx={{ position: "relative", height: "100%", "&:hover .strip-zoom, &:focus-within .strip-zoom": { opacity: 0.9 } }}>
      <Box
        ref={root}
        sx={{ display: "flex", alignItems: "flex-start", height: "100%", boxSizing: "border-box", overflowX: "auto", overflowY: "auto", p: 1.5 }}
        onDragOver={(e) => { if (dragIndex != null) e.preventDefault(); }}
        onDrop={(e) => { e.preventDefault(); drop(); }}
      >
        {keyframes.map((k, i) => {
          const status = k.status || "pending";
          const segment = segments[i];
          return (
            <React.Fragment key={`${k.index}-${k.path || "none"}`}>
              <Box sx={bar(dragIndex != null && dropSlot === i)} />
              <Box
                ref={(el) => cardRef(k.index, el)}
                data-strip-card=""
                data-drop-at={i}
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
                style={{ width: cardWidth }}
                sx={{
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
                <Picture keyframe={k} aspect={ratio}>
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
                </Picture>
                <Box sx={{ p: 0.75, flexShrink: 0 }}>
                  <Typography variant="caption" title={k.frame || ""} sx={{ ...clamp(2), lineHeight: 1.3, minHeight: "2.6em" }}>
                    {k.frame || ""}
                  </Typography>
                  <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, mt: 0.5, flexWrap: "wrap" }}>
                    <Tooltip title={status === "failed" && k.error ? k.error : ""}>
                      <Chip
                        size="small"
                        variant="outlined"
                        color={STATUS_COLOR[status] || "default"}
                        label={t(`longTake.keyframeStatus.${status}`, { defaultValue: status })}
                        sx={{ height: 20 }}
                      />
                    </Tooltip>
                    <Typography variant="caption" noWrap sx={{ opacity: 0.6, minWidth: 0 }}>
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
                <StretchSquare
                  segment={segment}
                  number={i + 1}
                  length={stretchSeconds(i)}
                  top={squareTop}
                  onOpen={() => setOpen({ index: segment.index, draft: segment.motion || "" })}
                />
              )}
            </React.Fragment>
          );
        })}
      </Box>
      <Tooltip title={t("longTake.strip.zoomHint")}>
        <Chip
          className="strip-zoom"
          size="small"
          icon={<ZoomInIcon />}
          label={`${Math.round(zoom * 100)}%`}
          sx={{ position: "absolute", right: 8, bottom: 6, opacity: 0, transition: "opacity 0.2s", bgcolor: "background.paper", boxShadow: 1 }}
        />
      </Tooltip>
      {openSegment && (
        <StretchDialog
          segment={openSegment}
          number={openPosition + 1}
          from={keyframes[openPosition]}
          to={keyframes[openPosition + 1]}
          length={stretchSeconds(openPosition)}
          aspect={ratio}
          draft={open.draft}
          onDraft={(draft) => setOpen((current) => (current ? { ...current, draft } : current))}
          disabled={busy}
          onSave={onSaveMotion}
          onClose={closeDialog}
          onTurn={onEditTurn}
          tools={stretchTools ? stretchTools(openSegment.index, open.draft) : null}
        />
      )}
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
  onSaveMotion: PropTypes.func.isRequired,
  onEditTurn: PropTypes.func,
  stretchTools: PropTypes.func,
  suggestions: PropTypes.object,
  cardRef: PropTypes.func.isRequired,
  aspect: PropTypes.number,
};

export default LongTakeFilmstrip;
