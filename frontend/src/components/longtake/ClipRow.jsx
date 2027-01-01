// The row a clip-by-clip take is edited in: its pictures in order, each one
// the opening of a 5-second clip, and between each pair a small square for
// the note on what happens there (one more after the last picture, for the
// ending). A mark on each picture says where its clip stands. A click on a
// picture opens it with its clip and everything that can be done to it; a
// right-click asks the owner for a menu (onMenu). A click on a square opens
// its note to read or edit, with the owner's own buttons beside it
// (`noteTools(position, draft)`, the wand). `suggestions[position]`
// ({text, at}) puts a text the owner proposes into the open note; each `at`
// is taken once. A picture waiting to be used or discarded (painted between
// two others, or one redrawn in the take's style) sits after the picture it
// belongs to. The row ends with an empty frame that adds a picture.
// On a take with a song, each card also shows the part of the song under its
// clip and a note mark when the clip sings; the picture's dialog has the
// switch that makes its clip sing or not (onSing).
import React, { useEffect, useRef, useState } from "react";
import {
  Box, Button, ButtonBase, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, Menu, MenuItem,
  FormControlLabel, Switch, TextField, Tooltip, Typography,
} from "@mui/material";
import AddIcon from "@mui/icons-material/Add";
import CheckCircleIcon from "@mui/icons-material/CheckCircle";
import CloseIcon from "@mui/icons-material/Close";
import CompareArrowsIcon from "@mui/icons-material/CompareArrows";
import EastIcon from "@mui/icons-material/East";
import ErrorIcon from "@mui/icons-material/Error";
import FaceIcon from "@mui/icons-material/Face";
import MovieIcon from "@mui/icons-material/Movie";
import MusicNoteIcon from "@mui/icons-material/MusicNote";
import RadioButtonUncheckedIcon from "@mui/icons-material/RadioButtonUnchecked";
import UpdateIcon from "@mui/icons-material/Update";
import { startTakeClipDrag } from "./takeClipDrag";
import { useUiTranslation } from "../../i18n";
import { DirectionFields } from "./directions";
import { longTakeFileUrl } from "../../api/longTakeService";
import { orderAfterMove } from "./keyframeOrder";
import { canMakeClip, clipLabelKey, nextText, secondsText, songTime } from "./clips";
import { edgeLimits } from "./TakeTimeline";
import { lipSyncChip } from "../../utils/lipSync";

const STATE_COLOR = { ready: "success", out_of_date: "warning", making: "info", failed: "error" };
const CARD_WIDTH = 168;
const NOTE_MIN_H = 54;
const NOTE_W = 14;

// What a note's chip stands for, as its color and the words in its tooltip. A
// problem outranks a purpose, and a purpose outranks "ready". The warning about
// two unlike pictures is for a clip not made yet; the note itself still carries it. The chip is
// filled when the note has text and hollow when it has none.
const notePurpose = (seg, position, warn, t) => {
  const state = `${t("longTake.clips.clipNumber", { number: position + 1 })}: ${t(clipLabelKey(seg.state))}`;
  if (seg.state === "failed") return { kind: "failed", color: "error.main", label: state };
  if (seg.state === "out_of_date") return { kind: "out_of_date", color: "warning.main", label: state };
  if (seg.state === "making") return { kind: "making", color: "info.main", label: state };
  if (seg.own) return { kind: "own", color: "secondary.main", label: t("longTake.video.mark", { name: seg.own.name || "" }) };
  if (position > 0 && seg.bridge_point) {
    return { kind: "bridge", color: "primary.main",
      label: t("longTake.directions.bridgeOn", { before: position, number: position + 1, name: t(`longTake.directions.bridge.${seg.bridge_point}`) }) };
  }
  if (seg.state === "ready") return { kind: "ready", color: "success.main", label: state };
  if (warn) return { kind: "warn", color: "warning.main", label: t("longTake.clips.sharesLittle") };
  return { kind: "plain", color: "text.disabled", label: state };
};

// What to say when a picture, or the clip it opens, no longer shows the first picture's character; null when it does.
const faceChangedKey = (keyframe, segment) => {
  if (keyframe?.face_held === false) return "longTake.clips.faceChangedPicture";
  return segment?.face_held === false && segment.state === "ready" ? "longTake.clips.faceChangedClip" : null;
};

const plainButtons = { "& .MuiButton-root": { minWidth: 0, px: 0.75, textTransform: "none" } };

const clamp = (lines) => ({ display: "-webkit-box", WebkitLineClamp: lines, WebkitBoxOrient: "vertical", overflow: "hidden" });

// Where a picture's clip stands, as a mark in the picture's corner.
const StateMark = ({ state }) => {
  const { t } = useUiTranslation();
  const label = t(clipLabelKey(state));
  let mark = <RadioButtonUncheckedIcon sx={{ fontSize: 16, color: "grey.400" }} />;
  if (state === "ready") mark = <CheckCircleIcon sx={{ fontSize: 16, color: "success.light" }} />;
  else if (state === "out_of_date") mark = <UpdateIcon sx={{ fontSize: 16, color: "warning.light" }} />;
  else if (state === "failed") mark = <ErrorIcon sx={{ fontSize: 16, color: "error.light" }} />;
  else if (state === "making") mark = <CircularProgress size={13} sx={{ color: "info.light" }} />;
  return (
    <Tooltip title={label}>
      <Box data-testid="clip-state" data-state={state || "not_made"} role="img" aria-label={label}
        sx={{ position: "absolute", right: 4, bottom: 4, width: 22, height: 22, borderRadius: "50%", bgcolor: "rgba(0,0,0,0.6)",
          display: "flex", alignItems: "center", justifyContent: "center" }}>
        {mark}
      </Box>
    </Tooltip>
  );
};

const Frame = ({ keyframe, aspect, alt, lines = 4 }) => {
  const { t } = useUiTranslation();
  return (
  <Box sx={{ position: "relative", width: "100%", aspectRatio: String(aspect), borderRadius: 1.5, overflow: "hidden", bgcolor: "action.hover" }}>
    {keyframe?.url ? (
      <img src={longTakeFileUrl(keyframe.url)} alt={alt} draggable={false}
        style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }} />
    ) : (
      <Typography variant="caption" sx={{ p: 1, pt: 3.25, opacity: 0.8, lineHeight: 1.3, ...clamp(lines) }}>
        {keyframe?.source === "carry" ? t("longTake.clips.carryWaiting") : keyframe?.says || keyframe?.frame}
      </Typography>
    )}
  </Box>
  );
};

// One note opened to read or edit. Enter or Save keeps the text (an emptied
// note is saved empty), Shift+Enter starts a new line, Escape or Cancel
// closes without saving.
const NoteDialog = ({ title, help, remakeHint, from, to, aspect, saved, draft, prevDraft, onKeepMine, onDraft, disabled, tools, warning, onSave, onClose }) => {
  const { t } = useUiTranslation();
  const save = () => {
    if (disabled) return;
    if (draft.trim() !== (saved || "").trim()) onSave(draft.trim());
    onClose();
  };
  return (
    <Dialog open onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle sx={{ pb: 1 }}>{title}</DialogTitle>
      <DialogContent>
        <Box sx={{ display: "flex", alignItems: "center", gap: 1, mb: 1.5 }}>
          <Box sx={{ flex: 1, maxWidth: to ? "none" : "50%" }}><Frame keyframe={from} aspect={aspect} alt="" /></Box>
          {to && <EastIcon sx={{ opacity: 0.6 }} />}
          {to && <Box sx={{ flex: 1 }}><Frame keyframe={to} aspect={aspect} alt="" /></Box>}
        </Box>
        <TextField
          autoFocus
          fullWidth
          multiline
          minRows={3}
          maxRows={10}
          value={draft}
          placeholder={t("longTake.clips.notePlaceholder")}
          helperText={[help, remakeHint].filter(Boolean).join(" ")}
          onChange={(e) => onDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              save();
            }
          }}
          slotProps={{ htmlInput: { "aria-label": title, readOnly: disabled } }}
        />
        {(tools || prevDraft != null) && (
          <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, mt: 1, flexWrap: "wrap" }}>
            {tools}
            {prevDraft != null && (
              <Button size="small" color="inherit" onClick={onKeepMine} sx={{ textTransform: "none" }}>
                {t("longTake.clips.keepMine")}
              </Button>
            )}
          </Box>
        )}
        {warning}
      </DialogContent>
      <DialogActions>
        <Button color="inherit" onClick={onClose}>{t("longTake.strip.cancel")}</Button>
        <Button variant="contained" onClick={save} disabled={disabled}>{t("longTake.strip.save")}</Button>
      </DialogActions>
    </Dialog>
  );
};

// Whether a clip's measured join with the clip before it stands out: a jump across it, or a change of pace.
export const joinStandsOut = (seg) => Boolean(seg?.state === "ready" && seg.join && (seg.join.flagged || seg.join.pace?.flagged));

// A clip's length, typed: the same change as dragging its edge on the timeline.
export const LengthField = ({ length, limits, disabled, onSet }) => {
  const { t } = useUiTranslation();
  const [text, setText] = useState(String(length));
  useEffect(() => { setText(String(length)); }, [length]);
  const value = Number(text);
  const ok = text.trim() !== "" && Number.isFinite(value) && value >= limits.low && value <= limits.high;
  return (
    <Box sx={{ display: "flex", alignItems: "flex-start", gap: 1, mt: 1.5 }}>
      <TextField size="small" type="number" label={t("longTake.clips.lengthLabel")} value={text} disabled={disabled}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter" && ok && value !== length) onSet(value); }}
        inputProps={{ min: limits.low, max: limits.high, step: limits.step }}
        helperText={t("longTake.clips.lengthHelp", { min: limits.low, max: limits.high })}
        sx={{ flex: 1 }} />
      <Button size="small" variant="outlined" disabled={disabled || !ok || value === length} onClick={() => onSet(value)}
        sx={{ mt: 0.25, textTransform: "none", whiteSpace: "nowrap" }}>
        {t("longTake.clips.lengthSet")}
      </Button>
    </Box>
  );
};

const ClipRow = ({
  take, locked, selected, noteTools, suggestions,
  onSelect, onNote, onAddPicture, onReplacePicture, onDelete, onMove, onRedo, onMakeOne, onPick, onDeleteVersion, onBetween, onCarryOn,
  onSettleBetween, onMenu, onFromPrevious, onDraw, onRestyle, onSing, onLength, onHeading, onBridge, onClipAfter,
}) => {
  const { t } = useUiTranslation();
  const [addAnchor, setAddAnchor] = useState(null);
  // The picture opened with its clip, by place in the row.
  const [detail, setDetail] = useState(null);
  // The note that is open and the text typed in it: { position, draft }.
  const [note, setNote] = useState(null);
  const keyframes = take?.plan?.keyframes || [];
  const segments = take?.plan?.segments || [];
  // A take with a song: each clip has its part of the song under it and sings it unless switched off.
  // A clip stored before the switch existed sings when it has a part of the song.
  const song = Boolean(take?.song);
  const sings = (seg) => song && (typeof seg?.sing === "boolean" ? seg.sing : Array.isArray(seg?.voice));
  const aspect = (take?.settings?.width || 16) / (take?.settings?.height || 9);
  // Pictures waiting for the person to use or discard them: painted between two others, or one redrawn in the take's style.
  const proposals = take?.plan?.proposals || [];
  const clipSeconds = Math.round(Number(take?.layout?.segment_s || 5) * 100) / 100;
  const noteTop = Math.max(0, Math.round(CARD_WIDTH / aspect / 2 - NOTE_MIN_H / 2));

  // A proposed text goes into the note that is open; one that arrives for a
  // note that is closed is dropped, so it never replaces a later draft.
  const taken = useRef({});
  useEffect(() => {
    Object.entries(suggestions || {}).forEach(([key, s]) => {
      if (!s?.text || taken.current[key] === s.at) return;
      taken.current[key] = s.at;
      setNote((current) => (current && String(current.position) === key
        ? { ...current, prevDraft: current.draft.trim() ? current.draft : current.prevDraft, draft: s.text }
        : current));
    });
  }, [suggestions]);

  const move = (position, step) => {
    const order = orderAfterMove(keyframes.length, position, step);
    if (order) onMove(order.map((p) => keyframes[p].index));
  };
  const noteTitle = (position) => {
    if (sings(segments[position])) return t("longTake.song.noteTitle", { number: position + 1 });
    return position === keyframes.length - 1
      ? t("longTake.clips.ending")
      : t("longTake.clips.noteBetween", { from: position + 1, to: position + 2 });
  };

  const shown = detail != null ? keyframes[detail] : null;
  const shownSeg = (detail != null && segments[detail]) || {};
  const closeDetail = () => setDetail(null);
  // Runs one of the picture's actions and closes the picture.
  const act = (run) => (e) => {
    const k = shown;
    const at = detail;
    closeDetail();
    run(k, at, e);
  };

  const openNote = note && segments[note.position] ? note : null;
  const openLast = openNote ? openNote.position === keyframes.length - 1 : false;
  // A clip that sings runs from its own picture; one that does not lands on the next, song or no song.
  const openSings = openNote ? sings(segments[openNote.position]) : false;

  return (
    <Box sx={{ display: "flex", alignItems: "flex-start", gap: 0.75, p: 1.5, overflowX: "auto", height: "100%", boxSizing: "border-box" }}>
      {keyframes.map((k, position) => {
        const seg = segments[position] || {};
        const last = position === keyframes.length - 1;
        const text = seg.motion || "";
        const segSings = sings(seg);
        const warn = !last && (!segSings || seg.travels) && seg.shares_little;
        const purpose = notePurpose(seg, position, warn, t);
        return (
          <React.Fragment key={k.id || k.index}>
            <Box data-testid="clip-card" data-drop-at={position} sx={{ width: CARD_WIDTH, flexShrink: 0 }}>
              <ButtonBase
                aria-label={t("longTake.clips.openPicture", { number: position + 1 })}
                onClick={() => setDetail(position)}
                onContextMenu={(e) => { if (onMenu) onMenu(e, k.index); }}
                draggable={Boolean(seg.url) && seg.state === "ready"}
                onDragStart={(e) => { e.dataTransfer.effectAllowed = "copy"; if (!startTakeClipDrag(e, take?.id, seg)) e.preventDefault(); }}
                sx={{ display: "block", width: "100%", textAlign: "left", borderRadius: 1.5, position: "relative",
                  outline: selected === position ? "2px solid" : "none", outlineColor: "primary.main" }}
              >
                <Frame keyframe={k} aspect={aspect} alt={t("longTake.clips.pictureNumber", { number: position + 1 })} />
                <Box sx={{ position: "absolute", left: 4, top: 4, px: 0.6, borderRadius: 1, bgcolor: "rgba(0,0,0,0.6)", color: "#fff",
                  fontSize: 11, fontWeight: "bold", lineHeight: "18px" }}>
                  {position + 1}
                </Box>
                <StateMark state={seg.state} />
                {faceChangedKey(k, seg) && (
                  <Tooltip title={t(faceChangedKey(k, seg))}>
                    <Box data-testid="face-changed" role="img" aria-label={t(faceChangedKey(k, seg))}
                      sx={{ position: "absolute", left: 4, bottom: 4, width: 22, height: 22, borderRadius: "50%", bgcolor: "rgba(0,0,0,0.6)",
                        display: "flex", alignItems: "center", justifyContent: "center" }}>
                      <FaceIcon sx={{ fontSize: 16, color: "warning.light" }} />
                    </Box>
                  </Tooltip>
                )}
                {position > 0 && joinStandsOut(seg) && (
                  <Tooltip title={t("longTake.clips.joinMark")}>
                    <Box data-testid="join-stands-out" role="img" aria-label={t("longTake.clips.joinMark")}
                      sx={{ position: "absolute", right: 4, bottom: 4, width: 22, height: 22, borderRadius: "50%", bgcolor: "rgba(0,0,0,0.6)",
                        display: "flex", alignItems: "center", justifyContent: "center" }}>
                      <CompareArrowsIcon sx={{ fontSize: 16, color: "warning.light" }} />
                    </Box>
                  </Tooltip>
                )}
                {seg.own && (
                  <Tooltip title={t("longTake.video.mark", { name: seg.own.name || "" })}>
                    <Box data-testid="clip-own" role="img" aria-label={t("longTake.video.mark", { name: seg.own.name || "" })}
                      sx={{ position: "absolute", right: 4, top: 4, width: 22, height: 22, borderRadius: "50%", bgcolor: "rgba(0,0,0,0.6)",
                        display: "flex", alignItems: "center", justifyContent: "center" }}>
                      <MovieIcon sx={{ fontSize: 15, color: "#fff" }} />
                    </Box>
                  </Tooltip>
                )}
                {sings(seg) && (
                  <Tooltip title={t("longTake.song.singsMark")}>
                    <Box data-testid="clip-sings" role="img" aria-label={t("longTake.song.singsMark")}
                      sx={{ position: "absolute", right: 4, top: 4, width: 22, height: 22, borderRadius: "50%", bgcolor: "rgba(0,0,0,0.6)",
                        display: "flex", alignItems: "center", justifyContent: "center" }}>
                      <MusicNoteIcon sx={{ fontSize: 15, color: "primary.light" }} />
                    </Box>
                  </Tooltip>
                )}
              </ButtonBase>
              {song && Array.isArray(seg.voice) && (
                <Typography variant="caption" data-testid="clip-song-time" sx={{ display: "block", mt: 0.25, opacity: 0.8 }}>
                  {t("longTake.song.stretch", { from: songTime(seg.voice[0]), to: songTime(seg.voice[1]) })}
                </Typography>
              )}
            </Box>
            <Tooltip placement="top" title={(
              <>
                <Box component="span" sx={{ display: "block", fontWeight: 600 }}>{purpose.label}</Box>
                <Box component="span" sx={{ display: "block" }}>{text || t("longTake.clips.noNote")}</Box>
              </>
            )}>
              <ButtonBase
                data-testid="note-square"
                data-filled={text ? "yes" : "no"}
                data-purpose={purpose.kind}
                aria-label={noteTitle(position)}
                onClick={() => setNote({ position, draft: text, prevDraft: null })}
                style={{ marginTop: noteTop }}
                sx={{ width: NOTE_W, height: NOTE_MIN_H, flexShrink: 0, borderRadius: 1, border: 2,
                  borderColor: purpose.color, bgcolor: text ? purpose.color : "transparent",
                  opacity: 0.85, "&:hover": { opacity: 1 } }}
              />
            </Tooltip>
            {proposals.filter((x) => x.after_index === position).map((x) => (
              <Box key={x.id} sx={{ width: CARD_WIDTH, flexShrink: 0, p: 0.75, borderRadius: 1.5, border: "1px dashed", borderColor: "divider" }}>
                <img src={longTakeFileUrl(x.url)} alt="" style={{ width: "100%", display: "block", borderRadius: 4 }} />
                <Typography variant="caption" sx={{ display: "block", mt: 0.5 }}>
                  {x.kind === "restyle"
                    ? t("longTake.clips.restyleHelp", { number: position + 1 })
                    : t("longTake.clips.proposalHelp", { from: position + 1, to: position + 2, seconds: clipSeconds })}
                </Typography>
                <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.5, mt: 0.5, ...plainButtons, "& .MuiButton-root": { ...plainButtons["& .MuiButton-root"], whiteSpace: "nowrap", letterSpacing: 0 } }}>
                  <Button size="small" variant="contained" disabled={locked} onClick={() => onSettleBetween(x.id, true)}>
                    {x.kind === "restyle" ? t("longTake.clips.restyleUse") : t("longTake.clips.proposalUse")}
                  </Button>
                  <Button size="small" color="inherit" disabled={locked} onClick={() => onSettleBetween(x.id, false)}>
                    {t("longTake.clips.proposalDiscard")}
                  </Button>
                </Box>
              </Box>
            ))}
          </React.Fragment>
        );
      })}
      <Tooltip title={t("longTake.clips.addHelp")}>
        <ButtonBase
          aria-label={t("longTake.clips.addPicture")}
          onClick={(e) => setAddAnchor(e.currentTarget)}
          onContextMenu={(e) => { e.preventDefault(); setAddAnchor(e.currentTarget); }}
          sx={{ width: CARD_WIDTH, aspectRatio: String(aspect), flexShrink: 0, flexDirection: "column", gap: 0.5, borderRadius: 1.5,
            border: "1px dashed", borderColor: "divider", opacity: 0.8, "&:hover": { opacity: 1, bgcolor: "action.hover" } }}
        >
          <AddIcon />
          <Typography variant="caption" aria-hidden>{t("longTake.clips.addPicture")}</Typography>
        </ButtonBase>
      </Tooltip>
      <Menu anchorEl={addAnchor} open={Boolean(addAnchor)} onClose={() => setAddAnchor(null)}>
        <MenuItem onClick={() => { setAddAnchor(null); onAddPicture("library"); }}>{t("longTake.clips.addFromLibrary")}</MenuItem>
        <MenuItem onClick={() => { setAddAnchor(null); onAddPicture("describe"); }}>{t("longTake.clips.addDescribe")}</MenuItem>
        {keyframes.length > 0 && (
          <MenuItem disabled={locked} onClick={() => { setAddAnchor(null); onAddPicture("continue"); }}>
            {t("longTake.clips.addContinue")}
          </MenuItem>
        )}
        {keyframes.length > 0 && (
          <MenuItem onClick={() => { setAddAnchor(null); onAddPicture("carry"); }}>{t("longTake.clips.addCarry")}</MenuItem>
        )}
      </Menu>

      {shown && (
        <Dialog open onClose={closeDetail} maxWidth="sm" fullWidth>
          <DialogTitle sx={{ display: "flex", alignItems: "center", gap: 1, pb: 1 }}>
            <Box sx={{ flex: 1 }}>{t("longTake.clips.pictureNumber", { number: detail + 1 })}</Box>
            <Chip size="small" color={STATE_COLOR[shownSeg.state] || "default"} variant={shownSeg.state === "ready" ? "filled" : "outlined"}
              label={`${t("longTake.clips.clipNumber", { number: detail + 1 })}: ${t(clipLabelKey(shownSeg.state))}`} />
          </DialogTitle>
          <DialogContent>
            {shownSeg.url ? (
              <Box sx={{ width: "100%", aspectRatio: String(aspect), borderRadius: 1.5, overflow: "hidden", bgcolor: "#000" }}>
                <video
                  key={shownSeg.url}
                  src={longTakeFileUrl(shownSeg.url)}
                  poster={shown.url ? longTakeFileUrl(shown.url) : undefined}
                  controls
                  loop
                  muted
                  style={{ width: "100%", height: "100%", objectFit: "contain", display: "block" }}
                />
              </Box>
            ) : (
              <Frame keyframe={shown} aspect={aspect} alt={t("longTake.clips.pictureNumber", { number: detail + 1 })} lines={8} />
            )}
            {shownSeg.lip_sync && (() => {
              const chip = lipSyncChip(shownSeg.lip_sync);
              return chip ? (
                <Box sx={{ mt: 0.75 }}>
                  <Tooltip title={chip.tooltip || ""}>
                    <Chip size="small" color={chip.color || "default"} variant="outlined" label={chip.label} />
                  </Tooltip>
                </Box>
              ) : null;
            })()}
            {faceChangedKey(shown, shownSeg) && (
              <Typography variant="caption" color="warning.main" sx={{ display: "block", mt: 0.5 }}>{t(faceChangedKey(shown, shownSeg))}</Typography>
            )}
            {!shown.url && shown.source !== "carry" && <Typography variant="caption" sx={{ display: "block", mt: 0.5, opacity: 0.7 }}>{t("longTake.clips.notDrawn")}</Typography>}
            {shown.status === "failed" && shown.error && <Typography variant="caption" color="error" sx={{ display: "block", mt: 0.5 }}>{shown.error}</Typography>}
            {shownSeg.state === "failed" && shownSeg.error && (
              <Typography variant="caption" color="error" sx={{ display: "block", mt: 0.5 }}>{shownSeg.error}</Typography>
            )}
            <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.5, mt: 1.5, ...plainButtons }}>
              <Button size="small" variant="outlined" disabled={locked} onClick={act((k) => onReplacePicture(k.index))}>
                {t("longTake.clips.change")}
              </Button>
              {shown.url && onRestyle && (
                <Tooltip title={t("longTake.clips.restyleTip")}>
                  <span>
                    <Button size="small" variant="outlined" disabled={locked} onClick={act((k) => onRestyle(k.index))}>
                      {t("longTake.clips.restyle")}
                    </Button>
                  </span>
                </Tooltip>
              )}
              {!shown.url && detail > 0 && onFromPrevious && (
                <Button size="small" variant="outlined" disabled={locked} onClick={act((k) => onFromPrevious(k.index))}>
                  {t("longTake.clips.fromPrevious")}
                </Button>
              )}
              {detail > 0 && shown.source !== "carry" && !shownSeg.own && onCarryOn && (
                <Tooltip title={t("longTake.clips.carryOnTip")}>
                  <span>
                    <Button size="small" variant="outlined" disabled={locked} onClick={act((k) => onCarryOn(k.index))}>
                      {t("longTake.clips.carryOn")}
                    </Button>
                  </span>
                </Tooltip>
              )}
              {!shown.url && shown.frame && shown.source !== "carry" && onDraw && (
                <Button size="small" variant="outlined" disabled={locked} onClick={act((k) => onDraw(k.index))}>
                  {t("longTake.clips.drawPicture")}
                </Button>
              )}
              <Button size="small" variant="outlined" disabled={locked || detail === 0} onClick={act((_k, at) => move(at, -1))}>
                {t("longTake.clips.moveEarlier")}
              </Button>
              <Button size="small" variant="outlined" disabled={locked || detail === keyframes.length - 1} onClick={act((_k, at) => move(at, 1))}>
                {t("longTake.clips.moveLater")}
              </Button>
            </Box>
            {shownSeg.own && (
              <Typography variant="body2" sx={{ mt: 1 }}>{t("longTake.video.detail", { name: shownSeg.own.name || "" })}</Typography>
            )}
            {song && !shownSeg.own && (
              <Box sx={{ display: "flex", flexWrap: "wrap", alignItems: "center", columnGap: 1.5, mt: 1 }}>
                <FormControlLabel
                  sx={{ mr: 0 }}
                  control={<Switch size="small" checked={sings(shownSeg)} disabled={locked || !onSing}
                    onChange={(e) => onSing(detail, e.target.checked)} />}
                  label={t("longTake.song.sings")}
                />
                {Array.isArray(shownSeg.voice) && (
                  <Typography variant="caption" data-testid="clip-detail-song-time" sx={{ opacity: 0.8 }}>
                    {t("longTake.song.under", { from: songTime(shownSeg.voice[0]), to: songTime(shownSeg.voice[1]) })}
                  </Typography>
                )}
              </Box>
            )}
            {sings(shownSeg) && shownSeg.state === "ready" && shownSeg.lip_sync && (
              <Typography variant="body2" sx={{ mt: 1 }}>
                {shownSeg.lip_sync.scored_window === "kept" && Number.isFinite(shownSeg.lip_sync.r)
                  ? t("longTake.song.measurements", {
                    r: shownSeg.lip_sync.r, share: Math.round(shownSeg.lip_sync.open_share * 100),
                    attempts: shownSeg.lip_sync.tries,
                  })
                  : t("longTake.song.unverified")}
              </Typography>
            )}
            {shownSeg.state === "ready" && shownSeg.face_second && (
              <Typography variant="body2" data-testid="clip-face-second" sx={{ mt: 1 }}>{t("longTake.clips.faceSecond")}</Typography>
            )}
            {detail > 0 && shownSeg.state === "ready" && shownSeg.join && (
              <Typography variant="body2" data-testid="clip-join" sx={{ mt: 1 }}>
                {shownSeg.join.flagged && Number.isFinite(shownSeg.join.ratio)
                  ? t("longTake.clips.joinJumps", { before: detail, ratio: shownSeg.join.ratio })
                  : t("longTake.clips.joinEven", { before: detail })}
                {shownSeg.join.pace?.flagged && Number.isFinite(shownSeg.join.pace.ratio)
                  ? ` ${t("longTake.clips.joinPace", { before: detail, ratio: shownSeg.join.pace.ratio })}` : ""}
              </Typography>
            )}
            {shownSeg.url && shownSeg.made && (
              <Typography variant="body2" data-testid="clip-made" sx={{ mt: 1 }}>
                {shownSeg.made.length_s != null
                  ? t("longTake.clips.madeWith", { seconds: secondsText(shownSeg.made.length_s), seed: shownSeg.made.seed })
                  : t("longTake.clips.madeWithSeed", { seed: shownSeg.made.seed })}
              </Typography>
            )}
            {shownSeg.next && (
              <Typography variant="body2" data-testid="clip-next" sx={{ mt: shownSeg.made ? 0.25 : 1 }}>
                {nextText(t, detail + 1, shownSeg.next, Boolean(shownSeg.url))}
              </Typography>
            )}
            {onLength && edgeLimits(take, shownSeg, sings(shownSeg)) && (
              <LengthField
                length={Number(shownSeg.length_s) > 0 ? Number(shownSeg.length_s) : Number(take?.layout?.segment_s) || 5}
                limits={edgeLimits(take, shownSeg, sings(shownSeg))} disabled={locked}
                onSet={(seconds) => { const at = detail; closeDetail(); onLength(at, seconds); }} />
            )}
            {(onHeading || onBridge) && (
              <DirectionFields take={take} seg={shownSeg} position={detail} disabled={locked}
                onHeading={onHeading && ((name) => { const at = detail; closeDetail(); onHeading(at, name); })}
                onBridge={onBridge && ((name) => { const at = detail; closeDetail(); onBridge(at, name); })} />
            )}
            {(shownSeg.url || canMakeClip(shownSeg)) && (
              <Box sx={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 0.5, mt: 1, ...plainButtons }}>
                {shownSeg.url && <Button size="small" variant="outlined" onClick={act((_k, at) => onSelect(at))}>{t("longTake.clips.playClip")}</Button>}
                {canMakeClip(shownSeg) && onMakeOne && (
                  <Button size="small" variant="contained" disabled={locked} onClick={act((_k, at) => onMakeOne(at))}>{t("longTake.clips.makeOne")}</Button>
                )}
                {shownSeg.url && !shownSeg.own && (
                  <Tooltip title={t("longTake.clips.redoHelp")}>
                    <span>
                      <Button size="small" variant="outlined" disabled={locked} onClick={act((_k, at) => onRedo(at))}>{t("longTake.clips.redoClip")}</Button>
                    </span>
                  </Tooltip>
                )}
              </Box>
            )}
            {(shownSeg.versions || []).map((v, n) => (
              <Box key={v.id} sx={{ display: "flex", alignItems: "center", gap: 0.5, mt: 0.5, ...plainButtons }}>
                <Typography variant="caption" sx={{ flex: 1, opacity: 0.8 }}>
                  {t("longTake.clips.versionNumber", { number: n + 1 })}
                  {Number(v.length_s) > 0 ? ` · ${t("longTake.clips.versionLength", { seconds: v.length_s })}` : ""}
                </Typography>
                <Button size="small" disabled={locked} aria-label={t("longTake.clips.useVersion", { number: n + 1 })}
                  onClick={act((_k, at) => onPick(at, v.id))}>
                  {t("longTake.clips.versionUse")}
                </Button>
                <Button size="small" color="inherit" disabled={locked} aria-label={t("longTake.clips.deleteVersion", { number: n + 1 })}
                  onClick={act((_k, at) => onDeleteVersion(at, v.id))}>
                  {t("longTake.clips.delete")}
                </Button>
              </Box>
            ))}
          </DialogContent>
          <DialogActions>
            <Button color="inherit" startIcon={<CloseIcon fontSize="small" />} disabled={locked || keyframes.length <= 1} onClick={act((k, _at, e) => onDelete(k.index, e.currentTarget))}
              sx={{ mr: "auto", textTransform: "none" }}>
              {t("longTake.clips.deletePicture")}
            </Button>
            <Button onClick={closeDetail}>{t("longTake.tools.close")}</Button>
          </DialogActions>
        </Dialog>
      )}

      {openNote && (
        <NoteDialog
          title={noteTitle(openNote.position)}
          help={openSings ? t("longTake.song.noteHelp") : openLast ? t("longTake.clips.endingHelp", { seconds: clipSeconds }) : undefined}
          remakeHint={segments[openNote.position].state === "ready"
            ? t("longTake.clips.noteRemakeHint", { number: openNote.position + 1 }) : undefined}
          from={keyframes[openNote.position]}
          to={openLast || (openSings && !segments[openNote.position].travels) ? null : keyframes[openNote.position + 1]}
          aspect={aspect}
          saved={segments[openNote.position].motion}
          draft={openNote.draft}
          prevDraft={openNote.prevDraft}
          onKeepMine={() => setNote((current) => (current ? { ...current, draft: current.prevDraft ?? current.draft, prevDraft: null } : current))}
          onDraft={(draft) => setNote((current) => (current ? { ...current, draft } : current))}
          disabled={locked}
          tools={noteTools ? noteTools(openNote.position, openNote.draft) : null}
          warning={segments[openNote.position].own ? onClipAfter && (
            <Box sx={{ mt: 1 }}>
              <Typography variant="caption" sx={{ display: "block", opacity: 0.8 }}>
                {t(openLast ? "longTake.video.cutsToEnd" : "longTake.video.cutsToNext")}
              </Typography>
              <Button size="small" data-testid="clip-after-video" disabled={locked} sx={{ textTransform: "none", px: 0.75 }}
                onClick={() => { const at = openNote.position; setNote(null); onClipAfter(at); }}>
                {t("longTake.video.clipAfter")}
              </Button>
            </Box>
          ) : !openLast && (!openSings || segments[openNote.position].travels) && segments[openNote.position].shares_little && (
            <Box sx={{ mt: 1 }}>
              <Typography variant="caption" color="warning.main" sx={{ display: "block" }}>{t("longTake.clips.sharesLittle")}</Typography>
              <Button size="small" disabled={locked} sx={{ textTransform: "none", px: 0.75 }}
                onClick={() => { const at = openNote.position; setNote(null); onBetween(at); }}>
                {t("longTake.clips.between")}
              </Button>
            </Box>
          )}
          onSave={(text) => onNote(openNote.position, text)}
          onClose={() => setNote(null)}
        />
      )}
    </Box>
  );
};

export default ClipRow;
