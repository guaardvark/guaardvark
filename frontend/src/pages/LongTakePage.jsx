// A long take: one continuous shot rendered in a single pass, with a picture
// (keyframe) pinned every few seconds. The page plans a take from a brief,
// shows its keyframes as a row that can be reordered and edited, and starts
// the two GPU stages (make keyframes, render the take). The backend keeps the
// take; every edit answers with the whole take and the page shows that. A
// single pass gives the video model one prompt, so the take has one Motion
// text; the notes between keyframes are the planner's breakdown of it.
//
// A take made clip by clip (take.method "clips", the way new takes are made)
// shows a simpler page: its pictures in a row with a note between each pair,
// Make clips and Finish. Each picture opens one stored clip, so nothing here
// can discard a clip that is done; choices that would remake clips ask first.
//
// ?take=<id> opens a take.
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import axios from "axios";
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Divider,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  FormControlLabel,
  IconButton,
  InputLabel,
  LinearProgress,
  ListItemText,
  MenuItem,
  Select,
  Stack,
  Switch,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
} from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import AutoFixHighIcon from "@mui/icons-material/AutoFixHigh";
import TuneIcon from "@mui/icons-material/Tune";
import PageLayout from "../components/layout/PageLayout";
import { CardWorkspace } from "../components/board";
import EntityContextMenu from "../components/common/EntityContextMenu";
import ConfirmPopover from "../components/common/ConfirmPopover";
import MediaPickerDialog from "../components/common/MediaPickerDialog";
import CameraPreview from "../components/longtake/CameraPreview";
import FollowBuilder from "../components/longtake/FollowBuilder";
import ForkTake from "../components/longtake/ForkTake";
import { LoadTemplateButton, SaveTemplateButton } from "../components/common/ProjectTemplateButtons";
import RenderReview from "../components/longtake/RenderReview";
import { stripMarks } from "../components/longtake/timeline";
import RenderQueue from "../components/longtake/RenderQueue";
import LongTakeFilmstrip from "../components/longtake/LongTakeFilmstrip";
import LongTakeJoinSettings from "../components/longtake/LongTakeJoinSettings";
import TakeTitleBar from "../components/longtake/TakeTitleBar";
import ClipRow, { LengthField } from "../components/longtake/ClipRow";
import TakeSong from "../components/longtake/TakeSong";
import TakeTimeline, { clipTimes, edgeLimits } from "../components/longtake/TakeTimeline";
import {
  canMakeClip, dropPlace, droppedRow, lengthText, makeCount, needsConfirm, reachLines, rendersClips, rowDocuments, rowInserts, sizeText,
  songClipCount, songTime, sortDropped,
} from "../components/longtake/clips";
import { kindForFile, uploadDroppedMedia } from "../components/videoeditor/useExternalDrop";
import useEditorTools from "../components/videoeditor/useEditorTools";
import { carriesLibraryItem, droppedLibraryItems } from "../components/videoeditor/LibraryCard";
import ScheduleRequestButton from "../components/jobs/ScheduleRequestButton";
import { orderAfterMove } from "../components/longtake/keyframeOrder";
import VideoLoraPanel, { loraChoicePayload, offeredFor, useVideoModelRows } from "../components/videogen/VideoLoraPanel";
import ImageLoraPanel, { imageLoraPayload, useImageLoraRows, useKeyframeLoraFamilies } from "../components/images/ImageLoraPanel";
import useContextMenu from "../hooks/useContextMenu";
import useFileDropZone from "../hooks/useFileDropZone";
import {
  changeLongTakeHistory,
  createLongTake,
  createLongTakeFromPictures,
  createLongTakeFromTemplate,
  deleteLongTakeClipVersion,
  finishLongTake,
  makeLongTakeClips,
  paintLongTakeBetween,
  restyleLongTakePicture,
  settleLongTakeBetween,
  pickLongTakeClip,
  previewLongTakePlan,
  previewLongTakeRow,
  deleteLongTake,
  deleteLongTakeKeyframe,
  forkLongTake,
  getLongTake,
  insertLongTakeKeyframe,
  listLongTakes,
  longTakeFileUrl,
  makeLongTakeKeyframes,
  patchLongTakePlan,
  queueLongTakeRender,
  removeQueuedRender,
  reorderLongTakeKeyframes,
  replanLongTake,
  stopLongTake,
  stopQueuedRender,
  suggestLongTakeNote,
  writeLongTakeNotes,
} from "../api/longTakeService";
import { formatUiError } from "../utils/uiError";
import { offerComfyInstall } from "../api/pluginsService";
import DescribeVideo from "../components/longtake/DescribeVideo";
import MissingModelAlert, { missingModelOf } from "../components/longtake/MissingModelAlert";
import { useUiTranslation } from "../i18n";

const LIGHTNING = "lightx2v-4";
const STANDARD = "standard";
const POLL_MS = 2500;
// Used until GET /long-shot answers with the backend's own limits.
const FALLBACK_LIMITS = { min_s: 4, max_s: 60, segment_s: 5, lengths: [] };
const FALLBACK_NEST = { default_zoom: 1.63, min_zoom: 1.1, max_zoom: 4, moves: ["pull_back", "push_in"] };
const FALLBACK_SHIFT = { default_steps: {}, min_step: 0.1, max_step: 0.9, moves: [] };
// Moves whose keyframes can each be an edit of the one before, and whether the editor is installed.
const FALLBACK_EDIT = { moves: ["follow", "static", "other"], installed: true, editors: [] };
const FALLBACK_MOVES = ["push_in", "pull_back", "pan_left", "pan_right", "crane_up", "crane_down", "follow", "static", "other"];
// Where a nested zoom travels toward, as fractions of the frame across and down.
const ANCHORS = [
  ["topLeft", 0.25, 0.25], ["top", 0.5, 0.25], ["topRight", 0.75, 0.25],
  ["left", 0.25, 0.5], ["center", 0.5, 0.5], ["right", 0.75, 0.5],
  ["bottomLeft", 0.25, 0.75], ["bottom", 0.5, 0.75], ["bottomRight", 0.75, 0.75],
];

const apiError = (e) => formatUiError(e?.response?.data || e);

const clock = (totalSeconds) => {
  const s = Math.max(0, Math.floor(totalSeconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

const trimSeconds = (value) => String(Math.round(Number(value) * 100) / 100);

const pictureName = (doc) => doc?.filename || doc?.title || doc?.name || `#${doc?.id}`;

// The marks under the player: keyframe joins and the hardest jumps measured in
// the take. A click plays from just before that frame.
// The stretch of the take the joined video shows, in seconds from the start: all of it, or the clips joined so far.
const joinedSpan = (take, rows) => {
  const joined = Number(take?.finish?.clips);
  const last = rows[joined > 0 && joined < rows.length ? joined - 1 : rows.length - 1];
  return last.start + last.length;
};

const JumpTimeline = ({ seams, videoRef, duration, described }) => {
  const { t } = useUiTranslation();
  const frames = Number(seams?.frames) || 0;
  const { marks, standOut } = stripMarks(seams, described);
  if (!frames || (described && marks.length === 0)) return null;
  const cuts = seams.cuts || [];
  const flagRatio = Number(seams.flag_ratio);
  // duration is the loaded file's length in seconds; null until its metadata is read.
  const timeOf = (frame) => (duration ? (frame / frames) * duration : null);
  const seek = (frame) => {
    const video = videoRef.current;
    const at = timeOf(frame);
    if (!video || at == null) return;
    video.currentTime = Math.max(0, at - 0.5);
    video.play().catch(() => {});
  };
  return (
    <Box>
      <Box sx={{ position: "relative", height: 18, borderRadius: 1, bgcolor: "action.hover" }}>
        {marks.map((mark) => {
          const at = timeOf(mark.frame);
          return (
            <Tooltip
              key={`${mark.kind}-${mark.frame}`}
              title={t(`longTake.player.${mark.kind}`, { time: at == null ? `#${mark.frame}` : clock(at), ratio: mark.ratio })}
            >
              <Box
                component="button"
                type="button"
                onClick={() => seek(mark.frame)}
                sx={{
                  position: "absolute",
                  top: 0,
                  bottom: 0,
                  left: `${(mark.frame / frames) * 100}%`,
                  width: 10,
                  ml: "-5px",
                  p: 0,
                  border: 0,
                  background: "none",
                  cursor: "pointer",
                  "&::before": {
                    content: '""',
                    position: "absolute",
                    left: 4,
                    width: 2,
                    top: mark.kind === "join" ? 6 : 0,
                    bottom: 0,
                    borderRadius: 1,
                    ...(mark.kind === "cut"
                      ? { color: "text.primary", background: "repeating-linear-gradient(to bottom, currentColor 0 3px, transparent 3px 6px)" }
                      : { bgcolor: mark.hot ? "warning.main" : mark.kind === "join" ? "text.disabled" : "text.secondary" }),
                  },
                }}
              />
            </Tooltip>
          );
        })}
      </Box>
      <Typography variant="caption" sx={{ display: "block", mt: 0.25, opacity: 0.7 }}>
        {standOut > 0 && t("longTake.player.jumpsSome", { count: standOut, ratio: flagRatio })}
        {standOut === 0 && !described && t("longTake.player.jumpsNone", { ratio: flagRatio })}
        {cuts.length > 0 && ` ${t("longTake.player.cuts", { count: cuts.length })}`}
      </Typography>
    </Box>
  );
};

// A titled group of settings that folds away. It opens on its own when `open`
// turns true (keyframe pictures still missing) and otherwise keeps the
// person's choice.
const FoldSection = ({ title, open = false, children }) => {
  const [shown, setShown] = useState(open);
  useEffect(() => {
    if (open) setShown(true);
  }, [open]);
  return (
    <Box sx={{ borderTop: 1, borderColor: "divider", pt: 0.5 }}>
      <Button
        size="small"
        color="inherit"
        onClick={() => setShown((v) => !v)}
        endIcon={<ExpandMoreIcon sx={{ transform: shown ? "rotate(180deg)" : "none", transition: "transform 0.15s" }} />}
        aria-expanded={shown}
        sx={{ textTransform: "none", fontWeight: 600, px: 0.5, opacity: 0.85 }}
      >
        {title}
      </Button>
      {shown && <Stack spacing={1.25} sx={{ mt: 0.75 }}>{children}</Stack>}
    </Box>
  );
};

// One multi-line text box: keyframe descriptions, motion prompts, new keyframes.
// A quick camera turn inside one stretch: the shot holds on the keyframe before
// it until the turn starts, turns, and holds on the keyframe after it.
const TurnDialog = ({ dialog, onClose, onSubmit }) => {
  const { t } = useUiTranslation();
  const [on, setOn] = useState(false);
  const [start, setStart] = useState("");
  const [length, setLength] = useState("");
  useEffect(() => {
    if (!dialog) return;
    const turn = dialog.turn || dialog.fallback;
    setOn(Boolean(dialog.turn));
    setStart(String(turn.start_s));
    setLength(String(turn.length_s));
  }, [dialog]);
  const s = Number(start);
  const l = Number(length);
  const valid = !on || (Number.isFinite(s) && Number.isFinite(l) && s >= 0 && l > 0 && s + l < (dialog?.seconds ?? 0));
  return (
    <Dialog open={Boolean(dialog)} onClose={onClose} maxWidth="xs" fullWidth>
      <DialogTitle>{dialog?.title}</DialogTitle>
      <DialogContent>
        <FormControlLabel
          control={<Checkbox checked={on} onChange={(e) => setOn(e.target.checked)} />}
          label={t("longTake.turn.label")}
        />
        <Box sx={{ display: "flex", gap: 1.25, mt: 1 }}>
          <TextField variant="filled" size="small" type="number" disabled={!on} label={t("longTake.turn.start")}
            value={start} onChange={(e) => setStart(e.target.value)} error={on && !valid}
            slotProps={{ htmlInput: { min: 0, step: 0.25 } }} sx={{ flex: 1 }} />
          <TextField variant="filled" size="small" type="number" disabled={!on} label={t("longTake.turn.length")}
            value={length} onChange={(e) => setLength(e.target.value)} error={on && !valid}
            slotProps={{ htmlInput: { min: 0.25, step: 0.25 } }} sx={{ flex: 1 }} />
        </Box>
        <Typography variant="caption" sx={{ display: "block", mt: 1, opacity: 0.7 }}>
          {t("longTake.turn.help", { seconds: dialog?.seconds })}
        </Typography>
      </DialogContent>
      <DialogActions>
        <Button color="inherit" onClick={onClose}>{t("common.cancel")}</Button>
        <Button variant="contained" disabled={!valid} onClick={() => onSubmit(on ? { start_s: s, length_s: l } : null)}>
          {t("longTake.dialogs.save")}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

const TextDialog = ({ dialog, onClose, onSubmit }) => {
  const { t } = useUiTranslation();
  const [value, setValue] = useState("");
  const [kind, setKind] = useState("other");
  useEffect(() => {
    if (dialog) {
      setValue(dialog.value || "");
      setKind(dialog.changeKind || "other");
    }
  }, [dialog]);
  const text = value.trim();
  return (
    <Dialog open={Boolean(dialog)} onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle>{dialog?.title}</DialogTitle>
      <DialogContent>
        <TextField
          autoFocus
          fullWidth
          multiline
          minRows={3}
          maxRows={8}
          variant="filled"
          label={dialog?.label}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          sx={{ mt: 0.5 }}
        />
        {dialog?.kind === "change" && (
          <TextField select fullWidth size="small" sx={{ mt: 1.5 }} label={t("longTake.follow.kind")}
            value={kind} onChange={(e) => setKind(e.target.value)}>
            {["place", "pose", "object", "expression", "other"].map((type) =>
              <MenuItem key={type} value={type}>{t("longTake.follow." + type)}</MenuItem>)}
          </TextField>
        )}
        {dialog?.note && (
          <Typography variant="caption" sx={{ display: "block", mt: 1, opacity: 0.7 }}>
            {dialog.kind === "change" && (kind !== dialog.changeKind || value !== dialog.value)
              ? t("longTake.dialogs.changeNoteEmpty") : dialog.note}
          </Typography>
        )}
      </DialogContent>
      <DialogActions>
        <Button color="inherit" onClick={onClose}>{t("common.cancel")}</Button>
        <Button variant="contained" disabled={!text} onClick={() => onSubmit(text, kind)}>
          {dialog?.submitLabel}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

const LongTakePage = () => {
  const { t } = useUiTranslation();
  const [searchParams, setSearchParams] = useSearchParams();
  const takeId = searchParams.get("take") || "";

  const [takes, setTakes] = useState([]);
  const [limits, setLimits] = useState(FALLBACK_LIMITS);
  const [nest, setNest] = useState(FALLBACK_NEST);
  const [shift, setShift] = useState(FALLBACK_SHIFT);
  const [editInfo, setEditInfo] = useState(FALLBACK_EDIT);
  const [moves, setMoves] = useState(FALLBACK_MOVES);
  // Ranges of the settings that work on a take's joins; none until the backend lists them.
  const [joins, setJoins] = useState({});
  // Aspect ratios a take is offered at; the choice shows once there is more than one.
  const [canvases, setCanvases] = useState({});
  const [newRatio, setNewRatio] = useState("");
  // No size chosen yet: the largest the shape is offered at, or draft for a take that sings.
  const [newSize, setNewSize] = useState("");
  // null until the backend says whether the Lightning LoRAs are on disk.
  const [lightningInstalled, setLightningInstalled] = useState(null);
  const [singerModels, setSingerModels] = useState([]);
  const [tool, setTool] = useState(null);
  const [take, setTake] = useState(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  // A press held for a model that is not installed: {message, model, install, again}.
  const [needModel, setNeedModel] = useState(null);
  // The stock picture model when it is not installed ({id, label}); another installed one stands in.
  const [modelWanted, setModelWanted] = useState(null);

  const [brief, setBrief] = useState("");
  // The name typed for a take not made yet; it goes with the take when it is planned.
  const [newTitle, setNewTitle] = useState("");
  // A template file in use for the next take (checked by the backend), or null.
  const [loadedTemplate, setLoadedTemplate] = useState(null);
  const [duration, setDuration] = useState("30");
  const [look, setLook] = useState("");
  const [newSpeed, setNewSpeed] = useState(LIGHTNING);
  // The video model every take's segments render with, and the LoRAs and text
  // encoder a new take adds to it.
  const [segmentModel, setSegmentModel] = useState("");
  const [newLoras, setNewLoras] = useState({ adapters: [], text_encoder: "" });
  const { rows: videoModelRows } = useVideoModelRows();
  // Image LoRAs a new take adds to its keyframe pictures.
  const [newImageLoras, setNewImageLoras] = useState([]);
  const imageLoraRows = useImageLoraRows();
  // Image models and Cast Library members a take's keyframes can render with.
  const [keyframeModels, setKeyframeModels] = useState([]);
  const [cast, setCast] = useState([]);
  const [newModel, setNewModel] = useState("");
  const [newEditor, setNewEditor] = useState("");
  const [newCast, setNewCast] = useState([]);
  // Library pictures the new take opens and ends on.
  const [startPicture, setStartPicture] = useState(null);
  const [endPicture, setEndPicture] = useState(null);

  const [briefDraft, setBriefDraft] = useState("");
  const [motionDraft, setMotionDraft] = useState("");
  const [cameraDraft, setCameraDraft] = useState("");
  const [lookDraft, setLookDraft] = useState("");
  const [zoomDraft, setZoomDraft] = useState("");
  const [stepDraft, setStepDraft] = useState("");
  const [replanAnchor, setReplanAnchor] = useState(null);
  const [deleteTakeAnchor, setDeleteTakeAnchor] = useState(null);
  const videoRef = useRef(null);
  // What the timeline reads and drives (see playerLink.current below): the same object for the life of the page.
  const playerLink = useRef({ timeOf: () => null, seek: () => {} });
  const takePlayer = useMemo(() => ({ timeOf: () => playerLink.current.timeOf(), seek: (s) => playerLink.current.seek(s) }), []);
  // The take time the playhead last had, and the seek still waiting for a video that is loading (0..1 of it).
  const headAt = useRef(null);
  const pendingSeek = useRef(null);
  // True once the timeline has put a clip in the player: it then plays on into the clip after it instead of
  // looping, so a join can be watched before the take is joined. A clip picked by itself loops as before.
  const [throughTake, setThroughTake] = useState(false);
  const playOnLoad = useRef(false);
  const pickClip = useCallback((position) => {
    pendingSeek.current = null;
    playOnLoad.current = false;
    setThroughTake(false);
    setSelectedClip(position);
  }, []);
  const [videoDuration, setVideoDuration] = useState(null);
  const [now, setNow] = useState(() => Date.now());

  const [textDialog, setTextDialog] = useState(null);
  const [turnDialog, setTurnDialog] = useState(null);
  const [turnDefault, setTurnDefault] = useState({ start_s: 1.5, length_s: 1.25 });
  const [pickerFor, setPickerFor] = useState(null);
  const [deleteFor, setDeleteFor] = useState(null);
  const menu = useContextMenu();
  const cardEls = useRef({});

  const running = take?.status === "running";
  // Made clip by clip: one stored clip per picture (the page's simpler view).
  const isClips = take?.method === "clips";
  // A new take starts from pictures unless the person asks to describe it instead.
  const [fromBrief, setFromBrief] = useState(false);
  // A song for a new take from pictures: every clip sings its part of it (lip sync).
  const [newSong, setNewSong] = useState(null);
  const [songPickerOpen, setSongPickerOpen] = useState(false);
  // The picked song's length in seconds, from the library's record or read by the browser; null until known.
  const [newSongLength, setNewSongLength] = useState(null);
  const [newPictures, setNewPictures] = useState([]);
  useEffect(() => {
    setNewSongLength(null);
    if (!newSong) return undefined;
    const known = Number(newSong.metadata?.duration_seconds ?? newSong.metadata?.duration);
    if (known > 0) {
      setNewSongLength(known);
      return undefined;
    }
    let alive = true;
    const audio = new Audio();
    audio.preload = "metadata";
    audio.onloadedmetadata = () => { if (alive && Number.isFinite(audio.duration)) setNewSongLength(audio.duration); };
    audio.src = longTakeFileUrl(`/api/files/document/${newSong.id}/download`);
    return () => {
      alive = false;
      audio.removeAttribute("src");
    };
  }, [newSong]);
  // The clip picked in the row to watch on its own; null plays the stitched take.
  const [selectedClip, setSelectedClip] = useState(null);
  // A change waiting for the person's yes: { preview: {clips_to_remake, pictures_to_remake}, run, text?, go? }.
  const [wideConfirm, setWideConfirm] = useState(null);
  // The pair of pictures a new one is about to be painted between: { index, direction }.
  const [betweenFor, setBetweenFor] = useState(null);
  // A finish is taken to have been lost, and Finish can be pressed again, when its beat is ten minutes old;
  // a backend that sends no beat is judged by when the finish started.
  const finishing = take?.finish?.status === "running"
    && (typeof take.finish.beat_age_s === "number"
      ? take.finish.beat_age_s < 600
      : Date.now() / 1000 - Number(take.finish.started_at || 0) < 600);
  const finishPhase = finishing && take.finish.phase
    ? t(`longTake.progress.phase.${take.finish.phase}`, { defaultValue: "" })
    : "";
  // Queued renders keep the page polling without locking the take.
  const queueActive = (take?.queue || []).some((row) => row.status === "queued" || row.status === "rendering");
  // A finished render picked from the queue to watch; cleared when the take changes or renders anew.
  const [playUrl, setPlayUrl] = useState(null);
  const plan = take?.plan || null;
  const keyframes = useMemo(() => plan?.keyframes || [], [plan]);
  const segments = plan?.segments || [];
  const segmentS = Number(take?.layout?.segment_s || limits.segment_s);
  const locked = running || saving;

  const refreshList = useCallback(async () => {
    try {
      const data = await listLongTakes();
      setTakes(data.long_shots || []);
      if (data.limits) setLimits(data.limits);
      if (data.nest) setNest(data.nest);
      if (data.shift) setShift(data.shift);
      if (data.turn_default) setTurnDefault(data.turn_default);
      if (data.edit) setEditInfo(data.edit);
      if (Array.isArray(data.moves)) setMoves(data.moves);
      if (data.joins) setJoins(data.joins);
      if (data.canvases) setCanvases(data.canvases);
      if (typeof data.lightning_installed === "boolean") setLightningInstalled(data.lightning_installed);
      setKeyframeModels(data.keyframe_models || []);
      setCast(data.cast || []);
      setSingerModels(data.singer_models || []);
      if (data.default_keyframe_model) setNewModel((current) => current || data.default_keyframe_model);
      setModelWanted(data.keyframe_model_wanted || null);
      if (data.segment_model) setSegmentModel(data.segment_model);
    } catch (e) {
      setError(apiError(e) || t("longTake.errors.list"));
    }
  }, [t]);

  useEffect(() => {
    refreshList();
  }, [refreshList]);

  useEffect(() => {
    if (!takeId) {
      setTake(null);
      return undefined;
    }
    let alive = true;
    setLoading(true);
    getLongTake(takeId)
      .then((data) => { if (alive) setTake(data); })
      .catch((e) => {
        if (!alive) return;
        setTake(null);
        setError(apiError(e) || t("longTake.errors.load"));
      })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [takeId, t]);

  // While a stage runs, or renders wait in the queue, the backend writes progress into the take.
  useEffect(() => {
    if (!(running || queueActive || finishing) || !take?.id) return undefined;
    const id = take.id;
    const poll = setInterval(async () => {
      try {
        const data = await getLongTake(id);
        setTake((current) => (current?.id === id ? data : current));
        if (data.status !== "running") refreshList();
      } catch {
        // A missed poll is retried on the next tick.
      }
    }, POLL_MS);
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      clearInterval(poll);
      clearInterval(tick);
    };
  }, [running, queueActive, finishing, take?.id, refreshList]);

  useEffect(() => setPlayUrl(null), [take?.id, take?.final_path]);
  useEffect(() => { setSelectedClip(null); headAt.current = null; pendingSeek.current = null; playOnLoad.current = false; setThroughTake(false); }, [take?.id]);

  // Each text box follows its own saved value, so a save that comes back for one box
  // never wipes what is being typed in another.
  useEffect(() => setBriefDraft(take?.brief || ""), [take?.id, take?.brief]);
  useEffect(() => setMotionDraft(plan?.motion || ""), [take?.id, plan?.motion]);
  useEffect(() => setCameraDraft(plan?.camera || ""), [take?.id, plan?.camera]);
  useEffect(() => setLookDraft(plan?.look || ""), [take?.id, plan?.look]);
  useEffect(() => {
    setZoomDraft(take?.settings?.nest_zoom != null ? String(take.settings.nest_zoom) : "");
    setStepDraft(String(take?.settings?.shift_step ?? shift.default_steps?.[plan?.move] ?? ""));
  }, [take?.id, plan?.move, take?.settings?.nest_zoom, take?.settings?.shift_step, shift.default_steps]);

  const openTake = (id) => {
    setError(null);
    setSearchParams(id ? { take: id } : {}, { replace: true });
  };

  // Shows a take an edit answered with, unless another take was opened while
  // the edit was on its way.
  const showTake = (data) => setTake((current) => (current && data?.id && current.id !== data.id ? current : data));

  // Brief, Motion, Camera and Look save on their own, without locking the page, so a
  // button pressed right after typing is never swallowed. Every text save waits for
  // the one before it, whatever the box: the backend changes the take by load, edit,
  // write, so two saves at once could lose one, and an answer arriving late would
  // put another box's old text back. `pendingSaves` holds each box's latest save
  // until it settles, so the same text is not sent twice and a flush can wait on it.
  const pendingSaves = useRef(new Map());
  const lastSave = useRef(Promise.resolve(""));
  const [savesInFlight, setSavesInFlight] = useState(0);
  const savedText = (key) => ((key === "brief" ? take?.brief : plan?.[key]) || "");
  const drafts = { brief: briefDraft, motion: motionDraft, camera: cameraDraft, look: lookDraft };
  const unsavedFields = take
    ? Object.keys(drafts).filter((key) => (key === "brief" || (plan && !isClips)) && drafts[key].trim() !== savedText(key).trim())
    : [];

  const saveText = (key, draft = drafts[key]) => {
    if (!take || running || draft.trim() === savedText(key).trim()) return null;
    const text = key === "brief" ? draft.trim() : draft;
    if (key === "brief" && !text) {
      setBriefDraft(take.brief || "");
      return null;
    }
    if (key !== "brief" && !plan) return null;
    // The same text already on its way is not sent twice.
    const waiting = pendingSaves.current.get(key);
    if (waiting && waiting.text === text) return waiting;
    const id = take.id;
    // Settles to "" when saved, or to the error message (also shown on the card).
    const before = lastSave.current;
    const promise = before
      .then(() => patchLongTakePlan(id, { [key]: text }))
      .then(
        (data) => {
          showTake(data);
          return "";
        },
        (e) => {
          const message = apiError(e) || t("longTake.errors.save");
          setError(message);
          return message;
        },
      );
    promise.text = text;
    lastSave.current = promise;
    pendingSaves.current.set(key, promise);
    setSavesInFlight((n) => n + 1);
    promise.finally(() => {
      if (pendingSaves.current.get(key) === promise) pendingSaves.current.delete(key);
      setSavesInFlight((n) => n - 1);
    });
    return promise;
  };

  // Saves every edit still in a box and waits for every save on its way: the
  // whole-take actions read the saved take, so they run only once it holds
  // what the person typed. Answers "" when all is saved, else the first error.
  const flushSaves = async () => {
    // Only the take's own boxes: a stretch note being edited in the strip keeps its focus and stays a draft.
    const focused = document.activeElement;
    if (focused?.dataset?.takeField) focused.blur();
    unsavedFields.filter((key) => !pendingSaves.current.has(key)).forEach((key) => saveText(key));
    const results = await Promise.all([...pendingSaves.current.values()]);
    return results.find(Boolean) || "";
  };

  // Runs a call that answers with the take, and shows what came back. It waits
  // for text saves already on their way, so the call lands after them. With
  // `flush`, unsaved text is saved first and the call is skipped if that fails.
  const apply = async (call, { flush = false } = {}) => {
    setSaving(true);
    setError(null);
    try {
      if (flush) {
        if (await flushSaves()) return null;
      } else await Promise.all([...pendingSaves.current.values()]);
      const data = await call();
      showTake(data);
      setNeedModel(null);
      return data;
    } catch (e) {
      // A model the press needs is not installed: nothing was started, so the
      // page offers the install and sends the same press again when it ends.
      const need = missingModelOf(e);
      if (need) setNeedModel({ ...need, again: () => apply(call, { flush }) });
      // The same for ComfyUI itself, which the pictures and clips render on.
      else if (!offerComfyInstall(e, () => apply(call, { flush }))) setError(apiError(e));
      return null;
    } finally {
      setSaving(false);
    }
  };

  // A change to the whole take (size, speed, look, LoRAs, picture model). On a
  // clip-by-clip take it is asked as a dry run first; when it would remake
  // clips or pictures that are ready, the person is told how many and decides.
  const patchWide = async (patch, text = "", go = "") => {
    if (!isClips) return apply(() => patchLongTakePlan(take.id, patch));
    let preview = null;
    try {
      preview = await previewLongTakePlan(take.id, patch);
    } catch (e) {
      setError(apiError(e));
      return null;
    }
    if (needsConfirm(preview)) {
      setWideConfirm({ preview, text, go, run: () => apply(() => patchLongTakePlan(take.id, patch)) });
      return null;
    }
    return apply(() => patchLongTakePlan(take.id, patch));
  };

  // A change to the row of a clip-by-clip take (move, delete, a picture added
  // between). `ask` is the same edit as a dry run; when it would send ready
  // clips back, or `text` says something the person should read first, they decide.
  const editRow = async (ask, run, { text = "", go = "", always = false } = {}) => {
    let preview = { clips_to_remake: [], pictures_to_remake: [] };
    try {
      if (ask) preview = await previewLongTakeRow(take.id, ask);
    } catch (e) {
      setError(apiError(e));
      return;
    }
    if (always || needsConfirm(preview)) setWideConfirm({ preview, run, text, go });
    else run();
  };
  // The same question for an edit whose reach is known on the page.
  const askFirst = (preview, run, options = {}) => {
    if (options.always || needsConfirm(preview)) setWideConfirm({ preview, run, text: options.text || "", go: options.go || "" });
    else run();
  };
  // Ready clips among `indices`, as a preview: for edits whose reach is known here.
  const readyAmong = (indices) => ({
    clips_to_remake: indices.filter((i) => segments[i]?.state === "ready"),
    pictures_to_remake: [],
  });

  const durationNumber = Number(duration);
  const durationValid = Number.isFinite(durationNumber) && durationNumber >= limits.min_s && durationNumber <= limits.max_s;

  // The video sizes of the take's shape (quick, draft, full); a take whose size was set by hand has no switch.
  const sizes = canvases[take ? take.aspect_ratio : newRatio || Object.keys(canvases)[0]] || {};
  // A new take falls back to the largest size its shape is offered at.
  const formSize = sizes[newSize] ? newSize
    : (newSong && !fromBrief && sizes.draft ? "draft" : ["full", "draft", "quick"].find((name) => sizes[name]) || "");
  const size = take ? take.size : formSize;
  const changeSize = (_e, value) => {
    if (!value || value === size) return;
    if (take) patchWide({ settings: { size: value } }, t("longTake.size.confirm", { size: t(`longTake.size.${value}`) }));
    else setNewSize(value);
  };

  // described: { brief, durationS } of a whole video, planned as separate shots; without it the form's one-shot brief.
  const handleCreate = async (described = null) => {
    // Opened inside the press, so a press sent again after an install opens its take too.
    await apply(async () => {
      const data = await createLongTake({
      brief: described?.brief || brief.trim(), durationS: described?.durationS || durationNumber, shots: Boolean(described),
      title: newTitle.trim(), style: look.trim(), speedProfile: newSpeed,
      keyframeModel: newModel, subjectIds: newCast, pictureEditor: newEditor,
      startImage: startPicture && !described ? String(startPicture.id) : null,
      endImage: endPicture && !described ? String(endPicture.id) : null,
      aspectRatio: newRatio,
      size: formSize,
      loras: {
        ...loraChoicePayload(newLoras, offeredFor(videoModelRows, [segmentModel])),
        ...(imageLoraPayload(newImageLoras, imageLoraRows, loraFamilies).length
          ? { image_loras: imageLoraPayload(newImageLoras, imageLoraRows, loraFamilies) }
          : {}),
      },
      });
      if (data?.id) {
        setNewTitle("");
        openTake(data.id);
        refreshList();
      }
      return data;
    });
  };

  const handleCreateFromTemplate = async () => {
    const data = await apply(() => createLongTakeFromTemplate(loadedTemplate, newTitle.trim()));
    if (data?.id) {
      setLoadedTemplate(null);
      setNewTitle("");
      openTake(data.id);
      refreshList();
    }
  };

  // A take from a row of library documents (`kind` "video" for a video, a picture otherwise), with the
  // form's settings. Videos make it a take that starts from media: it has the first file's shape when
  // that is a video, and a song goes under it once it is made.
  const createFromRow = async (row, song, title) => {
    const videos = row.some((doc) => doc.kind === "video");
    const data = await apply(() => createLongTakeFromPictures({
      title, style: look.trim(),
      ...(videos
        ? { media: row.map((doc) => (doc.kind === "video" ? { video: String(doc.id) } : { image: String(doc.id) })) }
        : { pictures: row.map((doc) => String(doc.id)) }),
      song: song && !videos ? String(song.id) : null,
      speedProfile: newSpeed, aspectRatio: row[0]?.kind === "video" ? undefined : newRatio, size: formSize,
      keyframeModel: newModel, subjectIds: newCast, pictureEditor: newEditor,
      loras: {
        ...loraChoicePayload(newLoras, offeredFor(videoModelRows, [segmentModel])),
        ...(imageLoraPayload(newImageLoras, imageLoraRows, loraFamilies).length
          ? { image_loras: imageLoraPayload(newImageLoras, imageLoraRows, loraFamilies) }
          : {}),
      },
    }));
    if (data?.id) {
      setNewTitle("");
      setNewPictures([]);
      setNewSong(null);
      openTake(data.id);
      refreshList();
    }
    return data;
  };
  const handleCreateFromPictures = () => createFromRow(newPictures, newSong, newTitle.trim());

  // A whole number of minutes, as "68 min" or "5 h 46 min".
  const span = (seconds) => {
    const minutes = Math.max(1, Math.round(seconds / 60));
    return minutes < 90
      ? t("longTake.estimate.minutes", { count: minutes })
      : t("longTake.estimate.hours", { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
  };
  const estimateText = (estimate) => {
    if (!estimate) return null;
    const values = { time: span(estimate.seconds), vram: estimate.card_vram_gb };
    if (estimate.measured) return t("longTake.estimate.measured", values);
    if (estimate.speed_profile !== estimate.basis?.speed_profile) return t("longTake.estimate.standard", values);
    return t("longTake.estimate.scaled", values);
  };

  // Nested zooms (push-in, pull-back) travel by a set amount per keyframe.
  const nests = Boolean(plan && nest.moves.includes(plan.move));
  const zoomNumber = Number(zoomDraft);
  const zoomValid = Number.isFinite(zoomNumber) && zoomNumber >= nest.min_zoom && zoomNumber <= nest.max_zoom;
  const zoomTotal = zoomValid ? zoomNumber ** segments.length : null;
  const saveZoom = () => {
    if (!take || locked) return;
    if (!zoomValid || zoomNumber === Number(take.settings?.nest_zoom)) {
      setZoomDraft(String(take.settings?.nest_zoom ?? nest.default_zoom));
      return;
    }
    apply(() => patchLongTakePlan(take.id, { settings: { nest_zoom: zoomNumber } }));
  };
  // A static or other move draws each keyframe, or edits each one from the keyframe before it.
  const chainable = Boolean(plan && editInfo.moves.includes(plan.move));
  // What the take does now ("auto" resolved for its move by the backend).
  const chain = take?.keyframe_chain_effective || "draw";
  const changeChain = (_, value) => {
    if (value && value !== chain && take && !locked) apply(() => patchLongTakePlan(take.id, { settings: { keyframe_chain: value } }));
  };
  const changeMove = (e) => {
    const value = e.target.value;
    if (value && value !== plan?.move && take && !locked) apply(() => patchLongTakePlan(take.id, { move: value }));
  };
  // Pans and cranes travel a share of the frame between keyframes.
  const shifts = Boolean(plan && shift.moves.includes(plan.move));
  const stepNumber = Number(stepDraft);
  const stepValid = Number.isFinite(stepNumber) && stepNumber >= shift.min_step && stepNumber <= shift.max_step;
  const defaultStep = shift.default_steps?.[plan?.move] ?? 0.5;
  const currentStep = Number(take?.settings?.shift_step ?? defaultStep);
  const saveStep = () => {
    if (!take || locked) return;
    if (!stepValid || stepNumber === currentStep) {
      setStepDraft(String(currentStep));
      return;
    }
    apply(() => patchLongTakePlan(take.id, { settings: { shift_step: stepNumber } }));
  };
  // The notes between keyframes are prompts only when the render reads them one by one.
  const notesArePrompts = (take?.settings?.engine || "single_pass") !== "single_pass" || take?.settings?.prompt_schedule === "stretches";
  const anchor = take?.settings?.nest_anchor || [0.5, 0.5];
  const anchorName = ANCHORS.find(([, x, y]) => x === Number(anchor[0]) && y === Number(anchor[1]))?.[0] || "custom";
  const changeAnchor = (e) => {
    const row = ANCHORS.find(([name]) => name === e.target.value);
    if (row) apply(() => patchLongTakePlan(take.id, { settings: { nest_anchor: [row[1], row[2]] } }));
  };

  const speed = take ? (take.settings?.speed_profile === STANDARD ? STANDARD : LIGHTNING) : newSpeed;
  const changeSpeed = (_e, value) => {
    if (!value || value === speed) return;
    if (take) {
      const label = t(value === STANDARD ? "longTake.speed.standard" : "longTake.speed.lightning");
      patchWide({ settings: { speed_profile: value } }, t("longTake.clips.speedConfirm", { speed: label }));
    } else setNewSpeed(value);
  };

  const loraModels = useMemo(
    () => [take?.settings?.segment_model || segmentModel].filter(Boolean),
    [take?.settings?.segment_model, segmentModel],
  );
  const loraChoice = useMemo(
    () => (take
      ? { adapters: take.settings?.video_adapters || [], text_encoder: take.settings?.video_text_encoder || "" }
      : newLoras),
    [take, newLoras],
  );
  const changeLoras = (next) => {
    if (take) {
      patchWide({ settings: { video_adapters: next.adapters || [], video_text_encoder: next.text_encoder || "" } }, t("longTake.clips.loraConfirm"));
    } else setNewLoras(next);
  };

  const keyframeModel = take ? take.settings?.keyframe_model || "" : newModel;
  // The family the take's keyframe model draws on; a cast's LoRAs are for that model too.
  const stillFamilies = useKeyframeLoraFamilies({ keyframeModel, enabled: Boolean(keyframeModel) });
  // What makes a picture from the one before: the take's choice, else the first editor listed.
  const editors = editInfo.editors || [];
  const pictureEditor = (take ? take.settings?.picture_editor : newEditor) || editors[0]?.id || "";
  // Image LoRAs are offered for the drawing model, the chosen editor, and the first editor's model, which
  // also paints between two pictures and redraws.
  const loraFamilies = useMemo(() => {
    const all = [...stillFamilies.families, editors.find((e) => e.id === pictureEditor)?.lora_family, editors[0]?.lora_family];
    return all.filter((f, i) => f && all.findIndex((other) => other?.id === f.id) === i);
  }, [stillFamilies.families, editors, pictureEditor]);
  const castIds = useMemo(() => (take ? take.settings?.subject_ids || [] : newCast), [take, newCast]);
  // The models every member in `ids` has a LoRA for; null when no member is chosen.
  const sharedModels = useCallback((ids) => {
    const members = cast.filter((member) => ids.includes(member.id));
    if (!members.length) return null;
    return keyframeModels.map((m) => m.id).filter((id) => members.every((member) => member.models.includes(id)));
  }, [cast, keyframeModels]);
  const castModels = useMemo(() => sharedModels(castIds), [sharedModels, castIds]);
  const modelLabel = (id) => keyframeModels.find((m) => m.id === id)?.label || id;

  const chooseKeyframes = (model, ids) => {
    if (take) patchWide({ settings: { keyframe_model: model, subject_ids: ids } });
    else {
      setNewModel(model);
      setNewCast(ids);
    }
  };
  const changeCast = (e) => {
    const ids = e.target.value;
    const shared = sharedModels(ids);
    // A member renders only on a model it has a LoRA for, so the model follows the cast.
    chooseKeyframes(shared && !shared.includes(keyframeModel) ? shared[0] : keyframeModel, ids);
  };

  const needPicture = keyframes.filter((k) => k.status !== "done" || !k.path).length;
  const havePicture = keyframes.length - needPicture;

  const regenerate = (k) =>
    apply(async () => {
      // A supplied picture is skipped by the keyframes stage until its source says to make one.
      if (k.source === "file") {
        const source = k.can_nest ? "nest" : chainable && chain === "edit" && k.index > 0 ? "edit" : "render";
        await patchLongTakePlan(take.id, { keyframes: [{ index: k.index, source }] });
      }
      return makeLongTakeKeyframes(take.id, [k.index]);
    });

  const maxKeyframes = Math.round(limits.max_s / segmentS) + 1;

  // Edits preserve the length of stretches whose two endpoints stay together.
  const afterEdit = (at, insert) => {
    const order = keyframes.map((k) => k.index);
    if (insert) order.splice(at, 0, null);
    else order.splice(at, 1);
    const times = [0];
    order.slice(1).forEach((b, i) => {
      const a = order[i];
      const span = a != null && b === a + 1 ? keyframes[b].t - keyframes[a].t : segmentS;
      times.push(times[i] + span);
    });
    return times;
  };
  const openInsert = (k, at) =>
    setTextDialog({
      kind: "insert",
      at,
      value: k.frame || "",
      title: t("longTake.dialogs.insertTitle", { seconds: trimSeconds(afterEdit(at, true)[at]) }),
      label: t("longTake.dialogs.descriptionLabel"),
      note: t("longTake.dialogs.insertNote", { seconds: trimSeconds(afterEdit(at, true).at(-1)) }),
      submitLabel: t("longTake.dialogs.insert"),
    });

  // One place earlier or later; the backend takes the indices in their new order.
  const moveKeyframe = (position, step) => {
    const moved = orderAfterMove(keyframes.length, position, step);
    if (!moved || locked) return;
    apply(() => reorderLongTakeKeyframes(take.id, moved.map((p) => keyframes[p].index)));
  };

  const menuActions = (index) => {
    const position = keyframes.findIndex((row) => row.index === index);
    const k = keyframes[position];
    if (!k) return [];
    if (isClips) return clipMenuActions(k, position);
    return [
      { label: t("longTake.menu.changePicture"), disabled: locked, onClick: () => setPickerFor(k.index) },
      {
        label: t("longTake.menu.editDescription"),
        disabled: locked,
        onClick: () =>
          setTextDialog({
            kind: "frame",
            index: k.index,
            value: k.frame || "",
            title: t("longTake.dialogs.descriptionTitle", { number: k.index + 1 }),
            label: t("longTake.dialogs.descriptionLabel"),
            submitLabel: t("longTake.dialogs.save"),
          }),
      },
      ...(k.source === "edit"
        ? [{
          label: t("longTake.menu.editChange"),
          disabled: locked,
          onClick: () => editChange(k),
        }]
        : []),
      {
        label: k.source === "file" ? t("longTake.menu.generate") : t("longTake.menu.regenerate"),
        disabled: locked || !(k.frame || "").trim(),
        onClick: () => regenerate(k),
      },
      {
        label: t("longTake.menu.insertBefore"),
        dividerBefore: true,
        disabled: locked || keyframes.length >= maxKeyframes,
        onClick: () => openInsert(k, k.index),
      },
      {
        label: t("longTake.menu.insertAfter"),
        disabled: locked || keyframes.length >= maxKeyframes,
        onClick: () => openInsert(k, k.index + 1),
      },
      {
        label: t("longTake.menu.moveEarlier"),
        dividerBefore: true,
        disabled: locked || !orderAfterMove(keyframes.length, position, -1),
        onClick: () => moveKeyframe(position, -1),
      },
      {
        label: t("longTake.menu.moveLater"),
        disabled: locked || !orderAfterMove(keyframes.length, position, 1),
        onClick: () => moveKeyframe(position, 1),
      },
      {
        label: t("longTake.menu.delete"),
        icon: <CloseIcon fontSize="small" />,
        dividerBefore: true,
        disabled: locked || keyframes.length <= 2,
        onClick: () => setDeleteFor({ index: k.index, hasFile: Boolean(k.path), anchorEl: cardEls.current[k.index] || null }),
      },
    ];
  };

  const editChange = (k) => setTextDialog({
    kind: "change",
    index: k.index,
    value: k.change || "",
    changeKind: k.change_kind || "other",
    title: t("longTake.dialogs.changeTitle", { number: k.index + 1, previous: k.index }),
    label: t("longTake.dialogs.changeLabel"),
    note: k.edit_instruction ? t("longTake.dialogs.changeNote", { instruction: k.edit_instruction }) : t("longTake.dialogs.changeNoteEmpty"),
    submitLabel: t("longTake.dialogs.save"),
  });

  const submitText = async (text, changeKind) => {
    const d = textDialog;
    setTextDialog(null);
    if (d.kind === "frame") await apply(() => patchLongTakePlan(take.id, { keyframes: [{ index: d.index, frame: text }] }));
    else if (d.kind === "change" && d.make) {
      // The picture becomes an edit of the one before it and is drawn now. With `at`, it is a new picture at that place.
      await apply(async () => {
        if (d.at != null) await insertLongTakeKeyframe(take.id, { at: d.at, frame: text });
        await patchLongTakePlan(take.id, { keyframes: [{ index: d.index, source: "edit", change: text, change_kind: changeKind }] });
        return makeLongTakeClips(take.id, { only: [] });
      });
    } else if (d.kind === "change") await apply(() => patchLongTakePlan(take.id, { keyframes: [{ index: d.index, change: text, change_kind: changeKind }] }));
    else await addPicture(() => insertLongTakeKeyframe(take.id, { at: d.at, frame: text }));
  };

  // Adding a picture at the end is allowed while clips are being made, so it
  // does not go through `apply`, which waits on the page's lock.
  const addPicture = async (call) => {
    setError(null);
    try {
      showTake(await call());
      return true;
    } catch (e) {
      setError(apiError(e));
      return false;
    }
  };
  const clipSeconds = Number(take?.layout?.segment_s || limits.segment_s);
  const lengthWith = (pictures) => lengthText({ duration_s: pictures * clipSeconds });
  // A picture made by changing the one before it (MOSS-Image Edit). `at` set: a new picture at that place.
  const fromPrevious = (index, at = null) => {
    if (editInfo.installed === false) {
      setError(t("longTake.clips.editMissing"));
      return;
    }
    const k = at == null ? keyframes.find((row) => row.index === index) : null;
    setTextDialog({
      kind: "change",
      make: true,
      index,
      at,
      value: k?.change || k?.frame || "",
      changeKind: k?.change_kind || "other",
      title: t("longTake.clips.fromPreviousTitle", { number: index + 1, previous: index }),
      label: t("longTake.dialogs.changeLabel"),
      note: [t("longTake.dialogs.changeNoteEmpty"), at != null ? t("longTake.clips.describeNote", { length: lengthWith(keyframes.length + 1) }) : ""]
        .filter(Boolean).join(" "),
      submitLabel: t("longTake.clips.fromPreviousGo"),
    });
  };
  // The clip goes straight on from the last frame of the clip before it, in place of its own picture.
  const carryOn = (index) => {
    patchWide({ keyframes: [{ index, source: "carry" }] });
  };
  // Whether the video cuts to this picture, or the clip before it travels there.
  const setCut = (index, cut) => {
    patchWide({ keyframes: [{ index, cut }] });
  };
  // The picture redrawn in the take's style by the image editor; it comes back to use or discard.
  const restylePicture = (index) => {
    if (editInfo.installed === false) {
      setError(t("longTake.clips.editMissing"));
      return;
    }
    apply(() => restyleLongTakePicture(take.id, index));
  };
  // Draws the pictures that are described and not drawn yet; no clip is made.
  const drawPictures = () => apply(() => makeLongTakeClips(take.id, { only: [] }));
  const deleteClipPicture = (index) => editRow({ delete: index }, () => apply(() => deleteLongTakeKeyframe(take.id, index)), {
    always: true,
    text: t("longTake.clips.deleteConfirm", { number: index + 1, length: lengthWith(keyframes.length - 1) }),
    go: t("longTake.clips.deletePicture"),
  });
  const moveClipPicture = (order) => {
    const movedPos = order.findIndex((origIdx, pos) => origIdx !== keyframes[pos]?.index);
    const num = movedPos >= 0 ? movedPos + 1 : 1;
    editRow({ order }, () => apply(() => reorderLongTakeKeyframes(take.id, order)), {
      text: t("longTake.clips.moveConfirm", { number: num }),
    });
  };
  // A finished video brought in as a clip; the clip before it now lands on the video's first frame.
  const addVideo = ({ at, video, thenLastFrame }) => editRow(
    { insert: { at, video, then_last_frame: thenLastFrame } },
    () => apply(() => insertLongTakeKeyframe(take.id, { at, video, thenLastFrame })));

  // Pictures, songs and videos dropped on the page. Videos go on the timeline, with a song that came
  // with them, unless they are dropped on the open take's own row: there they come in as clips of the
  // take. Pictures go into the row at the card they were dropped on (the end of it anywhere else), a
  // song alone under the take. With no take open, pictures and a song are picked for the new one.
  const [dropNote, setDropNote] = useState(null);
  const [dropHover, setDropHover] = useState(null);
  const [overRow, setOverRow] = useState(false); // what is dragged is over the open take's own row
  const [droppedMedia, setDroppedMedia] = useState(null);
  // A row can grow at its end while its clips are being made; every other edit waits.
  const growsOnly = Boolean(take) && isClips && running;
  const dropFiles = (files, event) => dropMedia({ ...sortDropped(files), ordered: Array.from(files || []) }, event);
  // Something dragged from the Library card: a file already in the library, so nothing is uploaded.
  const dropLibraryItems = (items, event) => {
    const of = (kind) => items.filter((item) => item.kind === kind).map((item) => ({ ...item, name: item.filename }));
    return dropMedia({ image: of("image"), audio: of("audio"), video: of("video"), other: [] }, event);
  };
  const dropMedia = async ({ image, audio, video, other, ordered }, event) => {
    const place = dropPlace(event);
    setDropHover(null);
    const onRow = Boolean(take) && isClips && Boolean(event?.target?.closest?.("[data-take-row]"));
    if (video.length && !onRow) {
      const cutting = [...video, ...audio];
      const fromDisk = cutting[0] instanceof File;
      if (fromDisk) editorTools.dropFiles(ordered.filter((file) => cutting.includes(file)));
      else editorTools.dropItems(cutting);
      video = [];
      audio = [];
      if (!image.length && !other.length) return;
    }
    const notes = [];
    if (other.length) notes.push(t("longTake.drop.notMedia", { names: other.map((f) => f.name).join(", ") }));
    let pictures = image;
    let songs = audio.slice(0, 1);
    let videos = video;
    if (take ? !isClips : fromBrief) {
      if (songs.length || videos.length) notes.push(t("longTake.drop.clipsOnly"));
      songs = [];
      videos = [];
    } else {
      if (audio.length > 1) notes.push(t("longTake.drop.oneSong", { name: audio[0].name }));
    }
    const end = keyframes.length;
    let at = place == null ? end : Math.min(place, end);
    if (take && locked) {
      if (!growsOnly) notes.push(t("longTake.drop.busy"));
      else if (songs.length || videos.length) notes.push(t("longTake.drop.busySongVideo"));
      songs = [];
      videos = [];
      if (!growsOnly) pictures = [];
      else if (pictures.length && at < end) {
        at = end;
        notes.push(t("longTake.drop.busyEnd"));
      }
    }
    // A described take that is not made yet: its opening picture, then its closing one.
    const slots = [!startPicture && setStartPicture, !endPicture && setEndPicture].filter(Boolean);
    if (!take && fromBrief && pictures.length > slots.length) {
      notes.push(t("longTake.drop.briefPictures"));
      pictures = pictures.slice(0, slots.length);
    }

    const dropped = droppedRow({ image, video, ordered }, [...pictures, ...videos]);
    const fresh = [...dropped, ...songs].filter((entry) => entry instanceof File);
    let docs = [];
    if (fresh.length) {
      setError(null);
      setDropNote({ text: t("longTake.drop.uploading"), severity: "info" });
      try {
        // Inputs to a render, not documents to search: no index pass, as on the Video page.
        docs = await uploadDroppedMedia(fresh, { http: axios, autoIndex: false });
      } catch (e) {
        setDropNote(null);
        setError(apiError(e));
        return;
      }
    }
    const row = rowDocuments(dropped, docs, kindForFile);
    const song = songs[0] instanceof File ? docs.find((d) => d.kind === "audio") : songs[0];
    const said = notes.length ? { text: notes.join(" "), severity: "warning" } : null;
    // A video is fitted to the take as it comes in, which takes a moment: the page says so until it is in.
    const fitting = row.some((d) => d.kind === "video");
    const sayFitting = () => { if (fitting) setDropNote({ text: t("longTake.drop.fitting"), severity: "info" }); };
    setDropNote(said);

    if (!take) {
      if (fromBrief) row.forEach((doc, n) => slots[n](doc));
      else {
        setNewPictures((rows) => [...rows, ...row.filter((doc) => !rows.some((one) => one.id === doc.id))]);
        if (song) setNewSong(song);
      }
      return;
    }
    if (song) setDroppedMedia({ song });
    if (!row.length) return;
    // One after the other from the place they were dropped at, in the order they came.
    const inserts = rowInserts(row, at);
    const insertAll = async () => {
      let latest = null;
      sayFitting();
      try {
        for (const insert of inserts) latest = await insertLongTakeKeyframe(take.id, insert);
      } catch (e) {
        // The ones that went in before the one that failed are shown; the error says which did not.
        if (latest) showTake(latest);
        throw e;
      } finally {
        if (fitting) setDropNote(said);
      }
      return latest;
    };
    if (!isClips) await apply(insertAll);
    else if (at >= end) await addPicture(insertAll);
    // Between two pictures: the clip before now lands on the new picture, so a ready one is asked about.
    else await editRow({ insert: inserts[0] }, () => apply(insertAll));
  };
  const fileDrop = useFileDropZone({ onFiles: dropFiles });
  // The landing place is forgotten when a drag ends anywhere, dropped or not.
  useEffect(() => {
    const clear = () => setDropHover(null);
    window.addEventListener("dragend", clear, true);
    window.addEventListener("drop", clear, true);
    return () => {
      window.removeEventListener("dragend", clear, true);
      window.removeEventListener("drop", clear, true);
    };
  }, []);
  useEffect(() => {
    if (!fileDrop.isDragActive) setDropHover(null);
  }, [fileDrop.isDragActive]);
  // A dialog opened from a card is the cards' child to React, so a drag over it bubbles here; it is not the page's.
  const onPage = (handler, also) => (e) => {
    if (e.target?.closest?.(".MuiModal-root")) return;
    handler(e);
    also?.(e);
  };
  // A library item is taken anywhere on the page except back on the Library card it came from.
  const overLibraryItem = (e) => {
    if (!carriesLibraryItem(e) || e.target?.closest?.("[data-library-card]")) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  };
  const dropLibrary = (e) => {
    if (!carriesLibraryItem(e) || e.target?.closest?.("[data-library-card]")) return;
    const items = droppedLibraryItems(e);
    if (!items.length) return;
    e.preventDefault();
    dropLibraryItems(items, e);
  };
  const dropProps = {
    onDragEnter: onPage(fileDrop.dropProps.onDragEnter),
    onDragLeave: onPage(fileDrop.dropProps.onDragLeave),
    onDragOver: onPage(fileDrop.dropProps.onDragOver, (e) => {
      overLibraryItem(e);
      const taken = carriesLibraryItem(e) || Array.from(e.dataTransfer?.types || []).includes("Files");
      setDropHover(taken ? dropPlace(e) : null);
      setOverRow(taken && Boolean(e.target?.closest?.("[data-take-row]")));
    }),
    onDrop: onPage(fileDrop.dropProps.onDrop, dropLibrary),
  };
  let dropHint;
  if (!take) dropHint = t(fromBrief ? "longTake.drop.hintBrief" : "longTake.drop.hintNew");
  else if (isClips && !overRow) dropHint = t("longTake.drop.hintTimeline");
  else if (locked && !growsOnly) dropHint = t("longTake.drop.busy");
  else if (!growsOnly && dropHover != null && dropHover < keyframes.length) dropHint = t("longTake.drop.hintAt", { number: dropHover + 1 });
  // While clips are being made only pictures are taken, so a song or a video is not offered.
  else dropHint = t(isClips && !growsOnly ? "longTake.drop.hintEnd" : "longTake.drop.hintSmoothEnd");

  // One clip made by itself; the pictures it needs, and a clip it carries on from, are made first.
  const makeOneClip = (position) => apply(() => makeLongTakeClips(take.id, { only: [position] }));

  const remakeClip = (position) => apply(() => makeLongTakeClips(take.id, { redo: position }));
  // The clip whose length is being typed, by place in the row, and the lengths it can take.
  const [lengthFor, setLengthFor] = useState(null);
  useEffect(() => { setLengthFor(null); }, [take?.id]);
  const clipLimits = (position) => {
    const seg = segments[position];
    const sings = Boolean(take?.song) && (typeof seg?.sing === "boolean" ? seg.sing : Array.isArray(seg?.voice));
    return edgeLimits(take, seg, sings);
  };

  // The right-click menu of a picture in a clip-by-clip take.
  const clipMenuActions = (k, position) => {
    const seg = segments[position] || {};
    const moved = (step) => orderAfterMove(keyframes.length, position, step);
    return [
      seg.url && { label: t("longTake.clips.playClip"), onClick: () => pickClip(position) },
      { label: t("longTake.menu.changePicture"), disabled: locked, onClick: () => setPickerFor(k.index) },
      k.url && { label: t("longTake.clips.restyle"), disabled: locked, onClick: () => restylePicture(k.index) },
      !k.url && position > 0 && { label: t("longTake.clips.fromPrevious"), disabled: locked, onClick: () => fromPrevious(k.index) },
      position > 0 && k.source !== "carry" && !seg.own && { label: t("longTake.clips.carryOn"), disabled: locked, onClick: () => carryOn(k.index) },
      position > 0 && k.source !== "carry" && {
        label: t(k.cut ? "longTake.clips.cutOff" : "longTake.clips.cutOn"), disabled: locked, onClick: () => setCut(k.index, !k.cut),
      },
      !k.url && k.frame && k.source !== "carry" && { label: t("longTake.clips.drawPicture"), disabled: locked, onClick: drawPictures },
      canMakeClip(seg) && { label: t("longTake.clips.makeOne"), disabled: locked, onClick: () => makeOneClip(position) },
      seg.url && !seg.own && { label: t("longTake.clips.redoClip"), disabled: locked, onClick: () => remakeClip(position) },
      clipLimits(position) && { label: t("longTake.clips.changeLength"), disabled: locked, onClick: () => setLengthFor(position) },
      {
        label: t("longTake.menu.moveEarlier"),
        dividerBefore: true,
        disabled: locked || !moved(-1),
        onClick: () => moveClipPicture(moved(-1).map((p) => keyframes[p].index)),
      },
      {
        label: t("longTake.menu.moveLater"),
        disabled: locked || !moved(1),
        onClick: () => moveClipPicture(moved(1).map((p) => keyframes[p].index)),
      },
      {
        label: t("longTake.clips.deletePicture"),
        icon: <CloseIcon fontSize="small" />,
        dividerBefore: true,
        disabled: locked || keyframes.length <= 1,
        onClick: () => deleteClipPicture(k.index),
      },
    ];
  };
  const onAddPicture = (source) => {
    if (source === "library") setPickerFor("add");
    else if (source === "carry") addPicture(() => insertLongTakeKeyframe(take.id, { at: keyframes.length, carry: true }));
    else if (source === "continue") fromPrevious(keyframes.length, keyframes.length);
    else {
      setTextDialog({
        kind: "insert",
        at: keyframes.length,
        value: "",
        title: t("longTake.clips.describeTitle"),
        label: t("longTake.dialogs.descriptionLabel"),
        note: t("longTake.clips.describeNote", { length: lengthWith(keyframes.length + 1) }),
        submitLabel: t("longTake.clips.addPicture"),
      });
    }
  };

  // A note typed between two keyframes; in a single pass it also rebuilds the take's text from the notes.
  const saveMotion = (index, text) => {
    setWandNote((current) => (current?.index === index ? null : current));
    return apply(() => patchLongTakePlan(take.id, { segments: [{ index, motion: text }] }));
  };

  // The wand on one stretch: a note written from the person's text (the stretch's
  // unsaved draft included) and every keyframe in order, opened in place to keep or
  // not. Nothing is saved until the person keeps it.
  const [wandAt, setWandAt] = useState(null);
  const [suggestions, setSuggestions] = useState({});
  const [wandStatus, setWandStatus] = useState(null);
  // What the last one-stretch wand said ({index, error} or {index, status}). The
  // wand runs from the stretch's dialog, which covers the page's own messages, so
  // the dialog shows this beside the wand.
  const [wandNote, setWandNote] = useState(null);
  useEffect(() => {
    setSuggestions({});
    setWandStatus(null);
    setWandNote(null);
  }, [take?.id]);
  const runWand = async (index, draft) => {
    setWandAt(index);
    setWandNote(null);
    setError(null);
    try {
      const saveError = await flushSaves();
      if (saveError) {
        setWandNote({ index, error: saveError });
        return;
      }
      const out = await suggestLongTakeNote(take.id, index, { note: draft });
      setSuggestions((current) => ({ ...current, [index]: { text: out.note, at: Date.now() } }));
      setWandStatus(out.status || null);
      setWandNote(out.status ? { index, status: out.status } : null);
    } catch (e) {
      const message = apiError(e) || t("longTake.errors.save");
      setError(message);
      setWandNote({ index, error: message });
    } finally {
      setWandAt(null);
    }
  };
  // The wand for the whole take: the backend writes every note in one pass and saves
  // them as one step, so one Undo takes them all back. The page stays locked meanwhile.
  // Its answer says when some pictures were not looked at; that is shown over the strip.
  const [wandAll, setWandAll] = useState(false);
  const runWandAll = async () => {
    setWandAll(true);
    setWandStatus(null);
    try {
      const data = await apply(() => writeLongTakeNotes(take.id), { flush: true });
      if (data) {
        setWandStatus(data.wand?.status || null);
        // Suggestions from before were written against the old notes.
        setSuggestions({});
        setWandNote(null);
      }
    } finally {
      setWandAll(false);
    }
  };
  const wandBusy = wandAt != null || wandAll;

  const editTurn = (index) => {
    const seg = segments.find((row) => row.index === index);
    if (!seg) return;
    setTurnDialog({
      index,
      turn: seg.turn || null,
      fallback: turnDefault,
      seconds: keyframes[index + 1].t - keyframes[index].t,
      title: t("longTake.turn.title", { from: trimSeconds(keyframes[index].t), to: trimSeconds(keyframes[index + 1].t) }),
    });
  };
  const submitTurn = async (turn) => {
    const d = turnDialog;
    setTurnDialog(null);
    await apply(() => patchLongTakePlan(take.id, { segments: [{ index: d.index, turn }] }));
  };

  const elapsedS = running && take.stage_started_at ? Math.max(0, now / 1000 - Number(take.stage_started_at)) : 0;
  const elapsed = clock(elapsedS);
  const rendering = running && take.stage === "segments";
  const renderEstimateS = rendering && take.estimate ? take.estimate.seconds : null;
  // No heartbeat yet: the stage is queued and no worker has picked it up.
  const queued = running && !take.heartbeat;
  let progressText = null;
  if (queued) progressText = t("longTake.progress.queued", { elapsed });
  else if (renderEstimateS) progressText = t("longTake.progress.segmentsOf", { elapsed, estimate: span(renderEstimateS) });
  else if (running) {
    progressText = t(`longTake.progress.${take.stage}`, { elapsed, done: havePicture, total: keyframes.length, defaultValue: t("longTake.status.running") });
  }
  const phaseText = rendering && take.heartbeat?.phase
    ? t(`longTake.progress.phase.${take.heartbeat.phase}`, { defaultValue: "" })
    : "";
  let progressValue = null;
  if (!queued && take?.stage === "keyframes" && keyframes.length) progressValue = (havePicture / keyframes.length) * 100;
  else if (!queued && renderEstimateS) progressValue = Math.min(99, (elapsedS / renderEstimateS) * 100);

  // What a new take with a song will be, in one sentence: the clip count when the song's length is known.
  const newSongClips = songClipCount(newPictures.length, newSongLength, limits.song_clip_s);
  let newSongCaption = t("longTake.song.makesUnknown");
  if (newSongClips) {
    newSongCaption = t("longTake.song.makes", { count: newSongClips, length: songTime(newSongLength) });
    if (newPictures.length > 0 && newSongClips > newPictures.length) {
      newSongCaption += ` ${t("longTake.song.reuse", { number: newPictures.length })}`;
    }
  }
  // The estimate for the length and speed typed into the new-take form.
  const formLength = limits.lengths?.find((row) => row.segments === Math.max(1, Math.ceil(Math.round((durationNumber / limits.segment_s) * 1000) / 1000)));
  const formEstimate = durationValid ? formLength?.estimates?.[newRatio || Object.keys(canvases)[0]]?.[formSize]?.[newSpeed] : null;
  // The longest length a take has been rendered at.
  const renderedLength = (limits.lengths || [])
    .filter((row) => Object.values(row.estimates || {}).some((bySize) => Object.values(bySize.full || {}).some((e) => e?.measured)))
    .pop();

  const finalUrl = longTakeFileUrl(take?.final_url);
  // The list holds the newest takes; one opened by link may be older.
  const pickerRows = take && !takes.some((row) => row.id === take.id) ? [take, ...takes]
    : takes.map((row) => row.id === take?.id ? take : row);

  const speedSwitch = (
    <Box>
      <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
        <Typography variant="caption" sx={{ fontWeight: "bold" }}>{t("longTake.speed.label")}</Typography>
        <ToggleButtonGroup size="small" exclusive value={speed} onChange={changeSpeed} disabled={locked}>
          <ToggleButton value={LIGHTNING} sx={{ py: 0.25, textTransform: "none" }}>{t("longTake.speed.lightning")}</ToggleButton>
          <ToggleButton value={STANDARD} sx={{ py: 0.25, textTransform: "none" }}>{t("longTake.speed.standard")}</ToggleButton>
        </ToggleButtonGroup>
        {size && Object.keys(sizes).length > 0 && (
          <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexShrink: 0 }}>
            <Typography variant="caption" sx={{ fontWeight: "bold" }}>{t("longTake.size.label")}</Typography>
            <ToggleButtonGroup size="small" exclusive value={size} onChange={changeSize} disabled={locked}>
              {["quick", "draft", "full"].filter((name) => sizes[name]).map((name) => (
                <ToggleButton key={name} value={name} title={t(`longTake.size.${name}Help`, { width: sizes[name][0], height: sizes[name][1] })} sx={{ py: 0.25, textTransform: "none" }}>
                  {t(`longTake.size.${name}`)}
                </ToggleButton>
              ))}
            </ToggleButtonGroup>
          </Box>
        )}
      </Box>
      {speed === LIGHTNING && (take ? take.lightning_installed : lightningInstalled) === false && (
        <Typography variant="caption" color="warning.main" sx={{ display: "block", mt: 0.5 }}>
          {t("longTake.speed.lightningMissing")}
        </Typography>
      )}
    </Box>
  );

  const loraPanel = loraModels.length > 0 && (
    <VideoLoraPanel
      models={loraModels}
      rows={videoModelRows}
      value={loraChoice}
      onChange={changeLoras}
      disabled={locked}
      title={t("videoGenerator.loras.title")}
    />
  );

  const imageLoraPanel = (
    <ImageLoraPanel
      families={loraFamilies}
      reason={stillFamilies.reason}
      rows={imageLoraRows}
      value={take ? take.settings?.image_loras || [] : newImageLoras}
      disabled={locked}
      title={t(isClips || (!take && !fromBrief) ? "longTake.settings.pictureLoras" : "imagesBatch.keyframeLoras.title")}
      onChange={(next) => {
        if (take) patchWide({ settings: { image_loras: next } }, t("longTake.clips.loraConfirm"));
        else setNewImageLoras(next);
      }}
    />
  );

  // A take keeps its model even when that model is no longer installed.
  const modelRows = keyframeModel && !keyframeModels.some((m) => m.id === keyframeModel)
    ? [{ id: keyframeModel, label: keyframeModel }, ...keyframeModels]
    : keyframeModels;
  const keyframeChoice = (
    <Box>
      <Box sx={{ display: "flex", gap: 1.25 }}>
        <FormControl variant="filled" size="small" disabled={locked} sx={{ flex: 1, minWidth: 0 }}>
          <InputLabel>{t(isClips || (!take && !fromBrief) ? "longTake.settings.pictureModel" : "longTake.keyframeModel.label")}</InputLabel>
          <Select value={keyframeModel} onChange={(e) => chooseKeyframes(e.target.value, castIds)}>
            {modelRows.map((m) => {
              const noLora = Boolean(castModels) && !castModels.includes(m.id);
              return (
                <MenuItem key={m.id} value={m.id} disabled={noLora}>
                  <ListItemText primary={m.label} secondary={noLora ? t("longTake.keyframeModel.noLora") : null} />
                </MenuItem>
              );
            })}
          </Select>
        </FormControl>
        <FormControl variant="filled" size="small" disabled={locked || !cast.length} sx={{ flex: 1, minWidth: 0 }}>
          <InputLabel shrink>{t("longTake.cast.label")}</InputLabel>
          <Select
            multiple
            displayEmpty
            value={castIds}
            onChange={changeCast}
            renderValue={(ids) =>
              ids.length
                ? ids.map((id) => cast.find((member) => member.id === id)?.name || `#${id}`).join(", ")
                : t(cast.length ? "longTake.cast.none" : "longTake.cast.empty")
            }
          >
            {cast.map((member) => {
              const chosen = castIds.includes(member.id);
              // Refused when no installed model has a LoRA from every chosen member and this one.
              const fits = chosen || (sharedModels([...castIds, member.id]) || []).length > 0;
              return (
                <MenuItem key={member.id} value={member.id} disabled={!fits}>
                  <Checkbox size="small" checked={chosen} sx={{ py: 0 }} />
                  <ListItemText
                    primary={member.name}
                    secondary={fits ? member.models.map(modelLabel).join(", ") : t("longTake.cast.noSharedModel")}
                  />
                </MenuItem>
              );
            })}
          </Select>
        </FormControl>
      </Box>
      {modelWanted && keyframeModel && keyframeModel !== modelWanted.id && (
        <Typography variant="caption" data-testid="take-model-stands-in" sx={{ display: "block", mt: 0.5, opacity: 0.7 }}>
          {t("longTake.keyframeModel.standsIn", { wanted: modelWanted.label, model: modelLabel(keyframeModel) })}
        </Typography>
      )}
      {take?.nest_model && (
        <Typography variant="caption" sx={{ display: "block", mt: 0.5, opacity: 0.7 }}>
          {t("longTake.keyframeModel.nestNote", { model: modelLabel(keyframeModel), painter: modelLabel(take.nest_model) })}
        </Typography>
      )}
      {castIds.length > 0 && (
        <Typography variant="caption" sx={{ display: "block", mt: 0.5, opacity: 0.7 }}>
          {t(isClips || (!take && !fromBrief) ? "longTake.settings.castNote" : "longTake.cast.note")}
        </Typography>
      )}
    </Box>
  );

  const pictureField = (label, help, picture, clear, target) => (
    <Box sx={{ flex: 1, minWidth: 0 }}>
      <Typography variant="caption" sx={{ fontWeight: "bold", display: "block" }}>{label}</Typography>
      <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
        <Button size="small" variant="outlined" disabled={saving} onClick={() => setPickerFor(target)} sx={{ textTransform: "none", minWidth: 0, maxWidth: "100%" }}>
          <Typography variant="body2" noWrap>{picture ? pictureName(picture) : t("longTake.form.choosePicture")}</Typography>
        </Button>
        {picture && (
          <Tooltip title={t("longTake.form.clearPicture")}>
            <Button size="small" color="inherit" aria-label={t("longTake.form.clearPicture")} onClick={clear} sx={{ minWidth: 0, p: 0.5 }}>
              <CloseIcon fontSize="small" />
            </Button>
          </Tooltip>
        )}
      </Box>
      <Typography variant="caption" sx={{ display: "block", mt: 0.25, opacity: 0.7 }}>{help}</Typography>
    </Box>
  );

  // Two columns when the card is wide enough, so the whole take fits without scrolling.
  const columns = { display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: 1.5, alignItems: "start" };

  const finishTool = async (call) => {
    if (await apply(call)) {
      setTool(null);
      refreshList();
    }
  };
  const fork = async (body) => {
    const draft = await apply(() => forkLongTake(take.id, body), { flush: body.mode === "song_preview" });
    if (draft?.id) {
      setTool(null);
      openTake(draft.id);
      refreshList();
    }
  };
  // The take's ready clips go onto the Cut card, as library videos.
  const openInEditor = async () => {
    setSaving(true);
    setError(null);
    try {
      if (await editorTools.addTakeClips()) setDropNote({ text: t("longTake.clips.openInEditorDone"), severity: "success" });
    } catch (e) {
      setError(apiError(e));
    } finally {
      setSaving(false);
    }
  };
  const clipsExtraActions = (
    <Tooltip title={!(take?.clips?.ready > 0) ? t("longTake.clips.openInEditorNeedClip") : t("longTake.clips.openInEditorHelp")}>
      <span>
        <Button color="inherit" disabled={saving || !(take?.clips?.ready > 0)} onClick={openInEditor} sx={{ textTransform: "none" }}>
          {t("longTake.clips.openInEditor")}
        </Button>
      </span>
    </Tooltip>
  );

  // Take settings: the look, speed and size, the LoRAs the clips render with, and the
  // model, cast and LoRAs that pictures drawn from a description use. For a take
  // that is open each change is saved as it is made; before one exists they are the new take's.
  const [settingsOpen, setSettingsOpen] = useState(false);
  const settingsButton = (
    <Button color="inherit" startIcon={<TuneIcon fontSize="small" />} onClick={() => setSettingsOpen(true)} sx={{ textTransform: "none" }}>
      {t("longTake.settings.open")}
    </Button>
  );
  const settingsDialog = (
    <Dialog open={settingsOpen} onClose={() => setSettingsOpen(false)} maxWidth="sm" fullWidth>
      <DialogTitle>{t("longTake.settings.title")}</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={1.5}>
          {error && <Alert severity="error" onClose={() => setError(null)}>{error}</Alert>}
          <TextField
            variant="filled"
            size="small"
            fullWidth
            multiline
            maxRows={3}
            label={t("longTake.form.look")}
            helperText={t("longTake.form.lookHelp")}
            value={take ? lookDraft : look}
            disabled={locked}
            onChange={(e) => (take ? setLookDraft(e.target.value) : setLook(e.target.value))}
            onBlur={() => {
              if (take && lookDraft.trim() !== (plan?.look || "").trim()) {
                patchWide({ look: lookDraft.trim() }, t("longTake.clips.lookConfirm")).then((done) => { if (!done) setLookDraft(plan?.look || ""); });
              }
            }}
          />
          {/* A take made before the field existed has no `who`, and its clips say nothing about it. */}
          {plan && "who" in plan && plan.who !== null && (
            <TextField
              key={`${take.id}-${plan.who}`}
              variant="filled"
              size="small"
              fullWidth
              multiline
              maxRows={4}
              label={t("longTake.settings.who")}
              helperText={t("longTake.settings.whoHelp")}
              defaultValue={plan.who}
              disabled={locked}
              inputProps={{ maxLength: 400 }}
              onBlur={(e) => {
                const field = e.target;
                if (field.value.trim() !== plan.who.trim()) {
                  patchWide({ who: field.value.trim() }).then((done) => { if (!done) field.value = plan.who; });
                }
              }}
            />
          )}
          {!(take && isClips) && speedSwitch}
          <Typography variant="subtitle2">{t("longTake.settings.video")}</Typography>
          {loraPanel}
          {take && isClips && (
            <Box>
              <FormControlLabel
                control={<Switch size="small" checked={Boolean(take.settings?.post_rife)} disabled={locked}
                  onChange={(e) => {
                    // Read before apply waits: the switch shows the saved value again by then.
                    const smooth = e.target.checked;
                    apply(() => patchLongTakePlan(take.id, { settings: { post_rife: smooth } }));
                  }} />}
                label={t("longTake.settings.postRife")}
              />
              <Typography variant="caption" sx={{ display: "block", opacity: 0.7 }}>
                {t("longTake.settings.postRifeHelp")}
              </Typography>
            </Box>
          )}
          {take && isClips && take.song && (
            <Stack spacing={1}>
              {singerModels.length > 1 && (
                <FormControl variant="filled" size="small" fullWidth disabled={locked}>
                  <InputLabel>{t("longTake.settings.singerModel")}</InputLabel>
                  <Select
                    value={take.settings?.singer_model || singerModels[0]?.id || ""}
                    onChange={(e) => patchWide({ settings: { singer_model: e.target.value } })}
                  >
                    {singerModels.map((m) => (
                      <MenuItem key={m.id} value={m.id} disabled={!m.installed}>
                        <ListItemText primary={m.name} secondary={!m.installed ? t("common.notInstalled", { defaultValue: "Not installed" }) : null} />
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
              )}
              <Box>
                <FormControlLabel
                  control={<Switch size="small" checked={Boolean(take.settings?.lip_sync_check)} disabled={locked}
                    onChange={(e) => patchWide({ settings: { lip_sync_check: e.target.checked } })} />}
                  label={t("longTake.settings.lipSyncCheck")}
                />
                <Typography variant="caption" sx={{ display: "block", opacity: 0.7 }}>
                  {t("longTake.settings.lipSyncCheckHelp")}
                </Typography>
                {take.settings?.lip_sync_check && (
                  <TextField select size="small" fullWidth sx={{ mt: 1.5 }} disabled={locked}
                    label={t("longTake.settings.attempts")}
                    value={take.settings.lip_sync_max_tries ?? 3}
                    onChange={(e) => patchWide({ settings: { lip_sync_max_tries: Number(e.target.value) } })}>
                    {[1, 2, 3].map((n) => <MenuItem key={n} value={n}>{n}</MenuItem>)}
                  </TextField>
                )}
              </Box>
              <Box>
                <FormControlLabel
                  control={<Switch size="small" checked={Boolean(take.settings?.sing_travel)} disabled={locked}
                    onChange={(e) => patchWide({ settings: { sing_travel: e.target.checked } })} />}
                  label={t("longTake.settings.singTravel")}
                />
                <Typography variant="caption" sx={{ display: "block", opacity: 0.7 }}>
                  {t("longTake.settings.singTravelHelp")}
                </Typography>
              </Box>
            </Stack>
          )}
          <Typography variant="subtitle2">{t("longTake.settings.pictures")}</Typography>
          <Typography variant="caption" sx={{ opacity: 0.7, mt: "0 !important" }}>{t("longTake.settings.picturesHelp")}</Typography>
          {keyframeChoice}
          {take && isClips && chainable && (
            <Box>
              <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
                <Typography variant="caption" sx={{ fontWeight: "bold" }}>{t("longTake.settings.pictures")}</Typography>
                <ToggleButtonGroup size="small" exclusive value={chain} disabled={locked}
                  onChange={(_, value) => { if (value && value !== chain) patchWide({ settings: { keyframe_chain: value } }); }}>
                  <ToggleButton value="draw" sx={{ py: 0.25, textTransform: "none" }}>{t("longTake.chain.draw")}</ToggleButton>
                  <ToggleButton value="edit" sx={{ py: 0.25, textTransform: "none" }}>{t("longTake.chain.edit")}</ToggleButton>
                </ToggleButtonGroup>
              </Box>
              <Typography variant="caption" sx={{ display: "block", mt: 0.5, opacity: 0.7 }}>
                {t(chain === "edit" ? "longTake.chain.editHelp" : "longTake.chain.drawHelp")}
              </Typography>
              {!editInfo.installed && (
                <Typography variant="caption" color="warning.main" sx={{ display: "block", mt: 0.5 }}>
                  {t("longTake.chain.missing")}
                </Typography>
              )}
            </Box>
          )}
          {take && isClips && (
            <Box>
              <FormControlLabel
                control={<Switch size="small" checked={take.settings?.hold_face !== false} disabled={locked}
                  onChange={(e) => patchWide({ settings: { hold_face: e.target.checked } })} />}
                label={t("longTake.settings.holdFace")}
              />
              <Typography variant="caption" sx={{ display: "block", opacity: 0.7 }}>
                {t("longTake.settings.holdFaceHelp")}
              </Typography>
              {take.settings?.hold_face !== false && take.face_check_problem && (
                <Typography variant="caption" color="warning.main" sx={{ display: "block" }}>{take.face_check_problem}</Typography>
              )}
            </Box>
          )}
          {editors.filter((e) => e.installed || e.id === pictureEditor).length > 1 && (
            <FormControl variant="filled" size="small" fullWidth disabled={locked}>
              <InputLabel>{t("longTake.settings.editor")}</InputLabel>
              <Select
                value={pictureEditor}
                onChange={(e) => (take ? patchWide({ settings: { picture_editor: e.target.value } }) : setNewEditor(e.target.value))}
              >
                {editors.filter((e) => e.installed || e.id === pictureEditor).map((e) => (
                  <MenuItem key={e.id} value={e.id}>{e.label}</MenuItem>
                ))}
              </Select>
            </FormControl>
          )}
          {imageLoraPanel}
          <Typography variant="caption" sx={{ opacity: 0.7, mt: "0 !important" }}>
            {t("longTake.settings.loraHelp", { painter: editors[0]?.lora_family?.label || "MOSS-Image" })}
          </Typography>
        </Stack>
      </DialogContent>
      <DialogActions><Button onClick={() => setSettingsOpen(false)}>{t("longTake.tools.close")}</Button></DialogActions>
    </Dialog>
  );

  // The take card of a take made clip by clip: where it stands, Make clips and
  // Join video, and everything else folded away.
  const clipCounts = take?.clips || { total: 0, ready: 0, to_make: 0, out_of_date: 0, failed: 0 };
  const toMake = makeCount(take);
  // Count contiguous ready clips from the start so we can warn upfront if a gap exists.
  const firstGap = segments.findIndex((seg) => seg?.state !== "ready");
  const contiguousReady = firstGap === -1 ? segments.length : firstGap;
  const hasReadyGap = clipCounts.ready > contiguousReady && contiguousReady > 0;
  const smoothTooLong = Number(take?.duration_s || 0) > limits.max_s;
  const clipsCard = take && isClips && (
    <>
      {take.status === "failed" && take.error && <Alert severity="error">{take.error}</Alert>}
      {(plan?.notes || []).map((note) => (
        <Alert key={note} severity="warning" sx={{ py: 0 }}>{note}</Alert>
      ))}
      <Typography variant="body2">
        {t("longTake.clips.summary", { pictures: keyframes.length, length: lengthText(take), ready: clipCounts.ready, total: clipCounts.total })}
        {take.disk_bytes ? ` · ${t("longTake.clips.disk", { size: sizeText(take.disk_bytes) })}` : ""}
      </Typography>
      {plan?.small_planner && (
        <Typography variant="caption" sx={{ opacity: 0.8 }}>{t("longTake.describe.smallPlanner", { model: plan.chat_model })}</Typography>
      )}
      {running && (
        <Box>
          <Box sx={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 1 }}>
            <Typography variant="caption">
              {take.stage === "segments"
                ? t("longTake.clips.progress", { ready: clipCounts.ready, total: clipCounts.total, elapsed })
                : take.stage === "keyframes"
                  ? t(take.heartbeat?.phase === "painting" ? "longTake.clips.painting" : "longTake.clips.drawing", { elapsed })
                  : progressText}
              {take.stage === "segments" && take.heartbeat?.phase
                ? ` · ${t(`longTake.progress.phase.${take.heartbeat.phase}`, { defaultValue: take.heartbeat.phase })}` : ""}
            </Typography>
            <Button size="small" variant="outlined" color="inherit" disabled={saving} onClick={() => apply(() => stopLongTake(take.id))}>
              {t("longTake.actions.stop")}
            </Button>
          </Box>
          <LinearProgress
            variant={take.stage === "segments" && clipCounts.total ? "determinate" : "indeterminate"}
            value={clipCounts.total ? (clipCounts.ready / clipCounts.total) * 100 : 0}
            sx={{ mt: 0.5, borderRadius: 1 }}
          />
        </Box>
      )}
      {speedSwitch}
      <Box sx={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 1, "& .MuiButton-root": { whiteSpace: "nowrap", flexShrink: 0 } }}>
        <Tooltip title={toMake === 0 ? t("longTake.clips.makeClipsDone") : t("longTake.clips.makeClipsHelp")}>
          <span>
            <Button variant="contained" disabled={locked || toMake === 0} onClick={() => apply(() => makeLongTakeClips(take.id))}>
              {toMake ? t("longTake.clips.makeClips", { count: toMake }) : t("longTake.clips.makeClipsNone")}
            </Button>
          </span>
        </Tooltip>
        <Tooltip title={clipCounts.ready === 0 ? t("longTake.clips.finishNeedClip") : t("longTake.clips.finishHelp")}>
          <span>
            <Button
              variant="outlined"
              disabled={saving || finishing || clipCounts.ready === 0}
              startIcon={finishing ? <CircularProgress size={16} color="inherit" /> : null}
              onClick={() => addPicture(() => finishLongTake(take.id))}
            >
              {finishing
                ? `${t("longTake.clips.finishing")}${finishPhase ? ` · ${finishPhase}` : ""}`
                : t("longTake.clips.finish")}
            </Button>
          </span>
        </Tooltip>
        {clipsExtraActions}
        {settingsButton}
      </Box>
      {hasReadyGap && (
        <Typography variant="caption" color="warning.main">
          {t("longTake.clips.finishGap", { ready: contiguousReady })}
        </Typography>
      )}
      {toMake > 0 && take.clip_estimate && take.to_make_estimate_s !== 0 && (
        <Typography variant="caption" data-testid="make-estimate" sx={{ opacity: 0.8 }}>
          {toMake === 1 && take.to_make_estimate_s
            ? t("longTake.clips.oneClip", { time: span(take.to_make_estimate_s) })
            : t("longTake.clips.eachClip", { time: span(take.clip_estimate.seconds) })}
          {toMake > 1 && take.to_make_estimate_s ? ` ${t("longTake.clips.toMake", { time: span(take.to_make_estimate_s) })}` : ""}
        </Typography>
      )}
      {take.finish?.status === "failed" && (
        <Alert severity="error" sx={{ py: 0 }}>{t("longTake.clips.finishFailed", { error: take.finish.error })}</Alert>
      )}
      <FoldSection title={t("longTake.clips.moreOptions")}>
        <Stack spacing={1.25}>
          <TextField
            variant="filled"
            size="small"
            fullWidth
            multiline
            maxRows={4}
            label={t("longTake.clips.descriptionLabel")}
            helperText={t("longTake.clips.briefHelp")}
            value={briefDraft}
            disabled={locked}
            onChange={(e) => setBriefDraft(e.target.value)}
            onBlur={() => saveText("brief", briefDraft)}
            slotProps={{ htmlInput: { "data-take-field": "brief" } }}
          />
          <Box sx={{ display: "flex", flexWrap: "wrap", gap: 1, alignItems: "center", "& .MuiButton-root": { whiteSpace: "nowrap", textTransform: "none" } }}>
            <Tooltip title={!(take.brief || "").trim() ? t("longTake.clips.fillMissingNeedText") : ""}>
              <span>
                <Button color="inherit" disabled={locked || !(take.brief || "").trim()} onClick={(e) => setReplanAnchor(e.currentTarget)}>
                  {t("longTake.clips.fillMissing")}
                </Button>
              </span>
            </Tooltip>
            <Tooltip title={keyframes.length < 2 ? t("longTake.clips.wandAllNeedPictures") : t("longTake.clips.wandAllHelp")}>
              <span>
                <Button color="inherit" disabled={locked || wandBusy || keyframes.length < 2}
                  // Every note between two pictures may change, and an empty ending note is written, so those ready clips may be remade.
                  onClick={() => askFirst(readyAmong(segments.map((_seg, i) => i).filter((i) => i < segments.length - 1 || !(segments[i].motion || "").trim())), runWandAll,
                    { text: t("longTake.clips.wandConfirm") })}
                  startIcon={wandAll ? <CircularProgress size={16} /> : <AutoFixHighIcon fontSize="small" />}>
                  {t("longTake.clips.wandAll")}
                </Button>
              </span>
            </Tooltip>
            <Tooltip title={smoothTooLong ? t("longTake.clips.smoothTooLong") : t("longTake.clips.smoothHelp")}>
              <span>
                <Button color="inherit" disabled={locked || keyframes.length < 2 || smoothTooLong}
                  onClick={() => askFirst({ clips_to_remake: [], pictures_to_remake: [] }, () => fork({ mode: "smooth" }),
                    { always: true, text: t("longTake.clips.smoothConfirm"), go: t("longTake.clips.smoothGo") })}>
                  {t("longTake.clips.smooth")}
                </Button>
              </span>
            </Tooltip>
          </Box>
          {wandStatus && <Typography variant="caption" sx={{ opacity: 0.7 }}>{wandStatus}</Typography>}
        </Stack>
      </FoldSection>
    </>
  );

  const takeCard = (
    <Box sx={{ p: 1.5 }}>
      <Stack spacing={1.25}>
        <TakeTitleBar
          title={take ? take.title || "" : newTitle}
          takes={pickerRows}
          currentId={takeId}
          disabled={saving}
          onSave={(text) => (take ? apply(() => patchLongTakePlan(take.id, { title: text })).then(refreshList) : setNewTitle(text))}
          onOpen={openTake}
          actions={take && (
            <Tooltip title={t("longTake.actions.deleteTake")}>
              <span>
                <Button
                  color="inherit"
                  size="small"
                  disabled={locked}
                  startIcon={<CloseIcon fontSize="small" />}
                  onClick={(e) => setDeleteTakeAnchor(e.currentTarget)}
                  sx={{ whiteSpace: "nowrap", flexShrink: 0, textTransform: "none" }}
                >
                  {t("longTake.actions.deleteTake")}
                </Button>
              </span>
            </Tooltip>
          )}
        />

        {error && <Alert severity="error" onClose={() => setError(null)}>{error}</Alert>}
        {needModel && (
          <MissingModelAlert
            need={needModel}
            onClose={() => setNeedModel(null)}
            onInstalled={() => {
              const { again } = needModel;
              setNeedModel(null);
              refreshList();
              again?.();
            }}
          />
        )}

        {!takeId && (
          <Stack spacing={0.75}>
            <LoadTemplateButton
              kind="long_take" loaded={loadedTemplate} onLoaded={setLoadedTemplate} disabled={saving}
              summary={loadedTemplate && t("projectTemplates.usingPictures", {
                name: loadedTemplate.name, count: (loadedTemplate.plan?.keyframes || []).length,
              })}
            />
            {loadedTemplate && (
              <Stack direction="row" spacing={1.5} useFlexGap sx={{ alignItems: "center", flexWrap: "wrap" }}>
                <Typography variant="caption" sx={{ opacity: 0.8, flex: 1, minWidth: 220 }}>
                  {t("projectTemplates.longTakeHelp")}
                </Typography>
                <Button
                  variant="contained" disabled={saving} onClick={handleCreateFromTemplate}
                  startIcon={saving ? <CircularProgress size={16} color="inherit" /> : null}
                  data-testid="create-from-template"
                >
                  {t("projectTemplates.longTakeCreate")}
                </Button>
              </Stack>
            )}
          </Stack>
        )}

        {!takeId && !fromBrief && (
          <Stack spacing={1.25}>
            <DescribeVideo
              shotSeconds={limits.segment_s} maxSeconds={limits.max_s} busy={saving} onWrite={handleCreate}
            />
            <Divider />
            <Typography variant="subtitle2">{t("longTake.clips.newTitle")}</Typography>
            <Typography variant="body2" sx={{ opacity: 0.8 }}>
              {newSong ? t("longTake.clips.newHelpSong") : t("longTake.clips.newHelp", { seconds: trimSeconds(clipSeconds) })}
            </Typography>
            <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.75, alignItems: "center" }}>
              {newPictures.map((doc, n) => (
                <Chip
                  key={doc.id}
                  label={`${n + 1}. ${pictureName(doc)}`}
                  onDelete={() => setNewPictures((rows) => rows.filter((row) => row.id !== doc.id))}
                  deleteIcon={<CloseIcon aria-label={t("longTake.clips.remove")} />}
                />
              ))}
              <Button variant="outlined" onClick={() => setPickerFor("new")} sx={{ textTransform: "none" }}>
                {t("longTake.clips.newPick")}
              </Button>
            </Box>
            <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.75, alignItems: "center" }}>
              {newSong ? (
                <Chip
                  label={t("longTake.song.chip", { name: newSong.filename || newSong.name || String(newSong.id) })}
                  onDelete={() => setNewSong(null)}
                  deleteIcon={<CloseIcon aria-label={t("longTake.song.remove")} />}
                />
              ) : (
                <Button variant="outlined" onClick={() => setSongPickerOpen(true)} sx={{ textTransform: "none" }}>
                  {t("longTake.song.pick")}
                </Button>
              )}
              <Typography variant="caption" sx={{ opacity: 0.8, flex: "1 1 240px" }}>
                {newSong ? newSongCaption : t("longTake.song.help")}
              </Typography>
            </Box>
            <Box sx={columns}>
              <TextField
                variant="filled"
                size="small"
                fullWidth
                label={t("longTake.form.look")}
                helperText={t("longTake.form.lookHelp")}
                value={look}
                onChange={(e) => setLook(e.target.value)}
              />
              <Stack spacing={1.25}>
                {Object.keys(canvases).length > 1 && (
                  <FormControl variant="filled" size="small" fullWidth>
                    <InputLabel>{t("longTake.form.shape")}</InputLabel>
                    <Select value={newRatio || Object.keys(canvases)[0]} onChange={(e) => setNewRatio(e.target.value)}>
                      {Object.keys(canvases).map((ratio) => (
                        <MenuItem key={ratio} value={ratio}>{ratio}</MenuItem>
                      ))}
                    </Select>
                  </FormControl>
                )}
                {speedSwitch}
              </Stack>
            </Box>
            <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
              <Button size="small" color="inherit" onClick={() => setFromBrief(true)} sx={{ textTransform: "none" }}>
                {t("longTake.clips.newFromBrief")}
              </Button>
              {settingsButton}
              <Box sx={{ flex: 1 }} />
              {newPictures.length > 0 && !newSong && (
                <Typography variant="caption" sx={{ opacity: 0.8 }}>
                  {t("longTake.clips.newLength", { count: newPictures.length, length: lengthWith(newPictures.length) })}
                </Typography>
              )}
              <Button
                variant="contained"
                disabled={saving || newPictures.length === 0}
                startIcon={saving ? <CircularProgress size={16} color="inherit" /> : null}
                onClick={handleCreateFromPictures}
              >
                {t("longTake.clips.newCreate")}
              </Button>
            </Box>
          </Stack>
        )}

        {!takeId && fromBrief && (
          <Button size="small" color="inherit" onClick={() => setFromBrief(false)} sx={{ alignSelf: "flex-start", textTransform: "none" }}>
            {t("longTake.clips.newFromPictures")}
          </Button>
        )}

        {!takeId && fromBrief && (
          <Box sx={columns}>
            <Stack spacing={1.25}>
              <TextField
                variant="filled"
                size="small"
                fullWidth
                multiline
                minRows={2}
                maxRows={4}
                label={t("longTake.form.brief")}
                helperText={t("longTake.form.briefHelp")}
                value={brief}
                onChange={(e) => setBrief(e.target.value)}
              />
              <TextField
                variant="filled"
                size="small"
                fullWidth
                label={t("longTake.form.look")}
                helperText={t("longTake.form.lookHelp")}
                value={look}
                onChange={(e) => setLook(e.target.value)}
              />
              <Box sx={{ display: "flex", gap: 1.25, alignItems: "flex-start" }}>
                {pictureField(t("longTake.form.opensOn"), t("longTake.form.opensOnHelp"), startPicture, () => setStartPicture(null), "start")}
                {pictureField(t("longTake.form.endsOn"), t("longTake.form.endsOnHelp"), endPicture, () => setEndPicture(null), "end")}
              </Box>
            </Stack>
            <Stack spacing={1.25}>
              <TextField
                variant="filled"
                size="small"
                fullWidth
                type="number"
                label={t("longTake.form.duration")}
                helperText={[
                  t("longTake.form.durationHelp", { min: limits.min_s, max: limits.max_s, step: limits.segment_s }),
                  renderedLength ? t("longTake.estimate.rendered", { seconds: trimSeconds(renderedLength.duration_s) }) : "",
                ].filter(Boolean).join(". ")}
                error={!durationValid}
                value={duration}
                onChange={(e) => setDuration(e.target.value)}
                slotProps={{ htmlInput: { min: limits.min_s, max: limits.max_s, step: limits.segment_s } }}
              />
              {Object.keys(canvases).length > 1 && (
                <FormControl variant="filled" size="small" fullWidth>
                  <InputLabel>{t("longTake.form.shape")}</InputLabel>
                  <Select value={newRatio || Object.keys(canvases)[0]} onChange={(e) => setNewRatio(e.target.value)}>
                    {Object.keys(canvases).map((ratio) => (
                      <MenuItem key={ratio} value={ratio}>{ratio}</MenuItem>
                    ))}
                  </Select>
                </FormControl>
              )}
              {keyframeChoice}
              {imageLoraPanel}
              {speedSwitch}
              {loraPanel}
              {formEstimate && (
                <Typography variant="caption" sx={{ opacity: 0.8 }}>{estimateText(formEstimate)}</Typography>
              )}
              <Box sx={{ display: "flex", justifyContent: "flex-end" }}>
                <Button
                  variant="contained"
                  disabled={saving || !brief.trim() || !durationValid}
                  startIcon={saving ? <CircularProgress size={16} color="inherit" /> : null}
                  onClick={() => handleCreate()}
                >
                  {saving ? t("longTake.form.planning") : t("longTake.form.plan")}
                </Button>
              </Box>
            </Stack>
          </Box>
        )}

        {takeId && loading && !take && <CircularProgress size={22} />}

        {take && isClips && clipsCard}

        {take && !isClips && (
          <>
            {take.status === "failed" && take.error && <Alert severity="error">{take.error}</Alert>}

            {(plan?.notes || []).map((note) => (
              <Alert key={note} severity="warning" sx={{ py: 0 }}>{note}</Alert>
            ))}

            <Box sx={{ ...columns, containerType: "inline-size" }}>
              <Stack spacing={1.25}>
                <TextField
                  variant="filled"
                  size="small"
                  fullWidth
                  multiline
                  maxRows={4}
                  label={t("longTake.form.brief")}
                  helperText={t("longTake.form.briefTakeHelp")}
                  value={briefDraft}
                  disabled={locked}
                  onChange={(e) => setBriefDraft(e.target.value)}
                  onBlur={() => saveText("brief", briefDraft)}
                  slotProps={{ htmlInput: { "data-take-field": "brief" } }}
                />
                {plan && (
                  <FormControl variant="filled" size="small" fullWidth disabled={locked}>
                    <InputLabel id="long-take-move-label">{t("longTake.move.label")}</InputLabel>
                    <Select labelId="long-take-move-label" value={plan.move || "other"} onChange={changeMove}>
                      {moves.map((m) => (
                        <MenuItem key={m} value={m}>{t(`longTake.move.${m}`, { defaultValue: m })}</MenuItem>
                      ))}
                    </Select>
                  </FormControl>
                )}

                {plan && !notesArePrompts && (
                  <Box>
                    <TextField
                      variant="filled"
                      size="small"
                      fullWidth
                      multiline
                      maxRows={4}
                      label={t("longTake.form.motion")}
                      value={motionDraft}
                      disabled={locked}
                      onChange={(e) => setMotionDraft(e.target.value)}
                      onBlur={() => saveText("motion", motionDraft)}
                      slotProps={{ htmlInput: { "data-take-field": "motion" } }}
                    />
                    <Box sx={{ display: "flex", alignItems: "center", gap: 1, mt: 0.25 }}>
                      <Typography variant="caption" sx={{ flex: 1, opacity: 0.7 }}>
                        {t(plan.motion_whole ? "longTake.form.motionWhole" : "longTake.form.motionFromNotes")}
                      </Typography>
                      {plan.motion_whole && (
                        <Button size="small" disabled={locked} sx={{ textTransform: "none", whiteSpace: "nowrap" }}
                          onClick={() => apply(() => patchLongTakePlan(take.id, { motion_from_notes: true }))}>
                          {t("longTake.form.useNotes")}
                        </Button>
                      )}
                    </Box>
                    {plan.take_prompt && (
                      <FoldSection title={t("longTake.form.fullPrompt")}>
                        <Typography variant="caption" sx={{ whiteSpace: "pre-wrap", opacity: 0.85, userSelect: "text" }}>
                          {plan.take_prompt}
                        </Typography>
                      </FoldSection>
                    )}
                  </Box>
                )}
              </Stack>

              {/* When the card is too narrow for two columns, the actions come first. */}
              <Stack spacing={1.25} sx={{ "@container (max-width: 611px)": { order: -1 } }}>
                <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
                  <Chip
                    size="small"
                    color={take.status === "failed" ? "error" : take.status === "done" ? "success" : "default"}
                    label={t(`longTake.status.${take.status}`, { defaultValue: take.status })}
                  />
                  {savesInFlight > 0 ? (
                    <Chip size="small" variant="outlined" label={t("longTake.form.saving")} />
                  ) : unsavedFields.length > 0 && (
                    <Tooltip title={t("longTake.form.unsavedHelp")}>
                      <Chip size="small" variant="outlined" color="warning" label={t("longTake.form.unsaved")} />
                    </Tooltip>
                  )}
                  <Typography variant="caption" sx={{ opacity: 0.7 }}>
                    {t("longTake.facts", {
                      seconds: trimSeconds(take.layout?.total_s ?? take.duration_s),
                      keyframes: take.layout?.keyframes ?? keyframes.length,
                      width: take.settings?.width,
                      height: take.settings?.height,
                    })}
                  </Typography>
                </Box>

                {running && (
                  <Box>
                    <Box sx={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 1 }}>
                      <Typography variant="caption">
                        {progressText}
                        {phaseText ? ` · ${phaseText}` : ""}
                      </Typography>
                      <Button size="small" variant="outlined" color="inherit" disabled={saving} onClick={() => apply(() => stopLongTake(take.id))}>
                        {t("longTake.actions.stop")}
                      </Button>
                    </Box>
                    <LinearProgress
                      variant={progressValue == null ? "indeterminate" : "determinate"}
                      value={progressValue ?? 0}
                      sx={{ mt: 0.5, borderRadius: 1 }}
                    />
                  </Box>
                )}

                {plan ? (
                  <Box sx={{ display: "flex", flexWrap: "wrap", justifyContent: "flex-end", alignItems: "center", gap: 1,
                    "& .MuiButton-root": { whiteSpace: "nowrap", px: 1.25, flexShrink: 0 } }}>
                    {segments.some((seg) => seg.frames != null) && (
                      <Tooltip title={t("longTake.clips.backToFiveHelp", {
                        seconds: trimSeconds((keyframes[1]?.t ?? segmentS) - (keyframes[0]?.t ?? 0)) })}>
                        <span>
                          <Button color="inherit" disabled={locked} sx={{ textTransform: "none" }}
                            onClick={() => apply(() => patchLongTakePlan(take.id, { reset_lengths: true }))}>
                            {t("longTake.clips.backToFive")}
                          </Button>
                        </span>
                      </Tooltip>
                    )}
                    <Tooltip title={t("longTake.clips.copyAsClipsHelp")}>
                      <span>
                        <Button color="inherit" disabled={locked || needPicture > 0} sx={{ textTransform: "none" }}
                          onClick={() => fork({ mode: "clips" })}>
                          {t("longTake.clips.copyAsClips")}
                        </Button>
                      </span>
                    </Tooltip>
                    <Button color="inherit" disabled={locked} onClick={(e) => setReplanAnchor(e.currentTarget)}>
                      {t("longTake.actions.replan")}
                    </Button>
                    <Button variant="outlined" disabled={locked || needPicture === 0} onClick={() => apply(() => makeLongTakeKeyframes(take.id), { flush: true })}>
                      {t("longTake.actions.makeKeyframes")}
                    </Button>
                    <Tooltip title={t("longTake.actions.queueHelp")}>
                      <span>
                        <Button variant="contained" disabled={locked || needPicture > 0} onClick={() => apply(() => queueLongTakeRender(take.id), { flush: true })}>
                          {t("longTake.actions.queueRender")}
                        </Button>
                      </span>
                    </Tooltip>
                    <ScheduleRequestButton
                      disabled={locked || needPicture > 0}
                      tooltip={t("longTake.actions.scheduleRender")}
                      job={async () => {
                        // The scheduled render reads the saved take, so typed text is saved first.
                        if (await flushSaves()) return null;
                        return {
                          type: "long_take",
                          name: t("longTake.actions.scheduledName", { name: take.title || take.brief?.slice(0, 60) || take.id }),
                          path: { take_id: take.id },
                          request: {},
                        };
                      }}
                    />
                  </Box>
                ) : (
                  !running && (
                    <Box sx={{ display: "flex", justifyContent: "flex-end", gap: 1 }}>
                      <Button variant="contained" disabled={saving} onClick={() => apply(() => replanLongTake(take.id))}>
                        {t("longTake.form.replan")}
                      </Button>
                    </Box>
                  )
                )}
                {plan && !running && (
                  <Typography variant="caption" sx={{ opacity: 0.7, textAlign: "right" }}>
                {needPicture > 0
                  ? t("longTake.actions.keyframesNeeded", { count: needPicture })
                  : [t("longTake.actions.keyframesReady"), t("longTake.estimate.renderReplaces"), estimateText(take.estimate)].filter(Boolean).join(" ")}
              </Typography>
            )}
                {plan && (
                  <TextField
                    variant="filled"
                    size="small"
                    fullWidth
                    multiline
                    minRows={2}
                    maxRows={6}
                    label={t("longTake.form.camera")}
                    value={cameraDraft}
                    disabled={locked}
                    onChange={(e) => setCameraDraft(e.target.value)}
                    onBlur={() => saveText("camera", cameraDraft)}
                    slotProps={{ htmlInput: { "data-take-field": "camera" } }}
                  />
                )}
                {plan && (
                  <TextField
                    variant="filled"
                    size="small"
                    fullWidth
                    multiline
                    minRows={2}
                    maxRows={6}
                    label={t("longTake.form.look")}
                    value={lookDraft}
                    disabled={locked}
                    onChange={(e) => setLookDraft(e.target.value)}
                    onBlur={() => saveText("look", lookDraft)}
                    slotProps={{ htmlInput: { "data-take-field": "look" } }}
                  />
                )}
                {plan && (
                  <FoldSection title={t("longTake.sections.keyframes")} open={needPicture > 0}>
                {nests && (
                  <Box sx={{ display: "flex", gap: 1.25, alignItems: "flex-start" }}>
                    <TextField
                      variant="filled"
                      size="small"
                      type="number"
                      label={t("longTake.zoom.label")}
                      helperText={t("longTake.zoom.help", {
                        total: zoomTotal == null ? "–" : zoomTotal >= 10 ? Math.round(zoomTotal) : Math.round(zoomTotal * 10) / 10,
                        default: nest.default_zoom,
                      })}
                      error={!zoomValid}
                      value={zoomDraft}
                      disabled={locked}
                      onChange={(e) => setZoomDraft(e.target.value)}
                      onBlur={saveZoom}
                      slotProps={{ htmlInput: { min: nest.min_zoom, max: nest.max_zoom, step: 0.01 } }}
                      sx={{ flex: 2, minWidth: 0 }}
                    />
                    <FormControl variant="filled" size="small" disabled={locked} sx={{ flex: 1, minWidth: 0 }}>
                      <InputLabel>{t("longTake.zoom.anchor")}</InputLabel>
                      <Select value={anchorName} onChange={changeAnchor}>
                        {ANCHORS.map(([name]) => (
                          <MenuItem key={name} value={name}>{t(`longTake.zoom.anchors.${name}`)}</MenuItem>
                        ))}
                        {anchorName === "custom" && (
                          <MenuItem value="custom" disabled>{t("longTake.zoom.anchors.custom", { x: anchor[0], y: anchor[1] })}</MenuItem>
                        )}
                      </Select>
                    </FormControl>
                  </Box>
                )}

                {chainable && (
                  <Box>
                    <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
                      <Typography variant="caption" sx={{ fontWeight: "bold" }}>{t("longTake.chain.label")}</Typography>
                      <ToggleButtonGroup size="small" exclusive value={chain} onChange={changeChain} disabled={locked}>
                        <ToggleButton value="draw" sx={{ py: 0.25, textTransform: "none" }}>{t("longTake.chain.draw")}</ToggleButton>
                        <ToggleButton value="edit" sx={{ py: 0.25, textTransform: "none" }}>{t("longTake.chain.edit")}</ToggleButton>
                      </ToggleButtonGroup>
                    </Box>
                    <Typography variant="caption" sx={{ display: "block", mt: 0.5, opacity: 0.7 }}>
                      {t(chain === "edit" ? "longTake.chain.editHelp" : "longTake.chain.drawHelp")}
                    </Typography>
                    {plan.move === "follow" && keyframes.some((k) => k.source === "edit") && (
                      <FollowBuilder key={JSON.stringify([take.id, plan.subject])} plan={plan} disabled={locked}
                        onChange={editChange} onSubject={(follow_subject) =>
                          apply(() => patchLongTakePlan(take.id, { follow_subject }))} />
                    )}
                    {chain === "edit" && !editInfo.installed && (
                      <Typography variant="caption" color="warning.main" sx={{ display: "block", mt: 0.5 }}>
                        {t("longTake.chain.missing")}
                      </Typography>
                    )}
                  </Box>
                )}

                {shifts && (
                  <TextField
                    variant="filled"
                    size="small"
                    type="number"
                    fullWidth
                    label={t("longTake.shift.label")}
                    helperText={t("longTake.shift.help", {
                      total: stepValid ? Math.round(stepNumber * segments.length * 10) / 10 : "–",
                      default: defaultStep,
                    })}
                    error={!stepValid}
                    value={stepDraft}
                    disabled={locked}
                    onChange={(e) => setStepDraft(e.target.value)}
                    onBlur={saveStep}
                    slotProps={{ htmlInput: { min: shift.min_step, max: shift.max_step, step: 0.05 } }}
                  />
                )}

                    {keyframeChoice}
                    {imageLoraPanel}
                  </FoldSection>
                )}
                {plan && (
                  <FoldSection title={t("longTake.sections.render")}>
                {speedSwitch}
                {loraPanel}
                {plan && (
                  <LongTakeJoinSettings
                    settings={take.settings}
                    ranges={joins}
                    disabled={locked}
                    onChange={(patch) => apply(() => patchLongTakePlan(take.id, { settings: patch }))}
                  />
                )}

                  </FoldSection>
                )}
              </Stack>
            </Box>
          </>
        )}
      </Stack>
    </Box>
  );

  const changeHistory = (action, version) => finishTool(() => changeLongTakeHistory(take.id, action, version));
  const clipUrl = isClips && selectedClip != null ? longTakeFileUrl(segments[selectedClip]?.url) : null;
  // The timeline's playhead and the player, kept together. Take time is read from whatever the player
  // shows: one clip (its own stretch of the take) or the joined video (the whole of it). A seek goes to
  // the joined video while it is current, and otherwise to the clip under the playhead.
  // A clip the timeline's playhead is on that has no video yet: the player shows its opening picture.
  const stillClip = isClips && throughTake && selectedClip != null && segments[selectedClip] && !segments[selectedClip].url;
  playerLink.current = {
    timeOf: () => {
      const video = videoRef.current;
      const rows = clipTimes(take);
      if (!rows.length) return null;
      // While a video loads or seeks, and where the player shows a picture, the head stays at the last moment known.
      if (stillClip || pendingSeek.current != null || !video || !(video.duration > 0) || video.seeking) return headAt.current;
      if (clipUrl) headAt.current = rows[selectedClip] ? rows[selectedClip].start + (video.currentTime / video.duration) * rows[selectedClip].length : null;
      // A joined video made before the take changed no longer lines up with the clips, so it has no place on the row.
      else headAt.current = take.final_stale ? null : (video.currentTime / video.duration) * joinedSpan(take, rows);
      return headAt.current;
    },
    seek: (seconds) => {
      const rows = clipTimes(take);
      if (!rows.length) return;
      headAt.current = seconds;
      const covered = joinedSpan(take, rows);
      const video = videoRef.current;
      const go = (shown, fraction) => {
        if (shown && video && video.duration > 0) {
          pendingSeek.current = null;
          video.currentTime = Math.min(video.duration - 0.02, Math.max(0, fraction * video.duration));
        } else pendingSeek.current = fraction;
      };
      if (finalUrl && !take.final_stale && seconds <= covered) {
        const shown = selectedClip == null && !playUrl;
        setSelectedClip(null);
        setPlayUrl(null);
        go(shown, covered > 0 ? seconds / covered : 0);
        return;
      }
      let i = rows.length - 1;
      while (i > 0 && rows[i].start > seconds) i -= 1;
      setThroughTake(true);
      setSelectedClip(i);
      if (!segments[i]?.url) pendingSeek.current = null;
      else go(selectedClip === i && Boolean(clipUrl), (seconds - rows[i].start) / rows[i].length);
    },
  };
  const playerCard = (
    <Box sx={{ p: 1.5, height: "100%", display: "flex", flexDirection: "column", gap: 1, boxSizing: "border-box" }}>
      {plan && <Stack direction="row" gap={0.5} flexWrap="wrap" alignItems="center"
        sx={{ "& .MuiButton-root": { whiteSpace: "nowrap", flexShrink: 0 } }}>
        <SaveTemplateButton kind="long_take" id={take.id} label beforeSave={async () => !(await flushSaves())} />
        {!isClips && <Button size="small" onClick={() => setTool("preview")}>{t("longTake.tools.preview")}</Button>}
        {!isClips && (!notesArePrompts || (finalUrl && !take.final_stale)) &&
          <Button size="small" disabled={locked} onClick={() => setTool("fork")}>{t("longTake.tools.fork")}</Button>}
        {(finalUrl || take.versions?.length > 0) && <Button size="small" onClick={() => { videoRef.current?.pause(); setTool("review"); }}>
          {t(isClips ? "longTake.clips.earlierJoined" : "longTake.tools.review")}</Button>}
        {!isClips && ["undo", "redo"].map((action) => <Button key={action} size="small" disabled={locked || !take["can_" + action]}
          onClick={() => changeHistory(action)}>{t("longTake.tools." + action)}</Button>)}
      </Stack>}
      {(clipUrl || stillClip) && (
        <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
          <Typography variant="caption" sx={{ flex: 1 }} data-testid="player-clip-label">
            {t(stillClip ? "longTake.clips.notMadeYet" : "longTake.clips.selectedClip", { number: selectedClip + 1 })}
          </Typography>
          {finalUrl && <Button size="small" onClick={() => setSelectedClip(null)} sx={{ textTransform: "none" }}>{t("longTake.clips.showWhole")}</Button>}
        </Box>
      )}
      {stillClip ? (
        <Box data-testid="player-still" sx={{ flex: 1, minHeight: 0, borderRadius: 2, overflow: "hidden", bgcolor: "#000" }}>
          {keyframes[selectedClip]?.url && (
            <img src={longTakeFileUrl(keyframes[selectedClip].url)} alt={t("longTake.clips.notMadeYet", { number: selectedClip + 1 })}
              style={{ width: "100%", height: "100%", objectFit: "contain", display: "block" }} />
          )}
        </Box>
      ) : (clipUrl || finalUrl) ? (
        <>
          <Box sx={{ flex: 1, minHeight: 0, borderRadius: 2, overflow: "hidden", bgcolor: "#000" }}>
            <video
              ref={videoRef}
              key={clipUrl || playUrl || finalUrl}
              src={clipUrl || playUrl || finalUrl}
              controls
              loop={!(clipUrl && throughTake)}
              onError={() => { pendingSeek.current = null; playOnLoad.current = false; }}
              onEnded={() => {
                if (!clipUrl || !throughTake || !segments[selectedClip + 1]?.url) return;
                pendingSeek.current = 0;
                playOnLoad.current = true;
                headAt.current = clipTimes(take)[selectedClip + 1]?.start ?? headAt.current;
                setSelectedClip(selectedClip + 1);
              }}
              // A singer take's whole video carries its song; a single clip is silent.
              muted={!(take?.song && !clipUrl)}
              // A clip being played gets the clip's own menu; the whole take keeps the browser's.
              onContextMenu={(e) => { if (clipUrl && keyframes[selectedClip]) menu.open(e, keyframes[selectedClip].index); }}
              onLoadedMetadata={(e) => {
                const length = Number.isFinite(e.currentTarget.duration) ? e.currentTarget.duration : null;
                setVideoDuration(length);
                if (pendingSeek.current != null && length) e.currentTarget.currentTime = Math.min(length - 0.02, Math.max(0, pendingSeek.current * length));
                pendingSeek.current = null;
                if (playOnLoad.current) e.currentTarget.play().catch(() => {});
                playOnLoad.current = false;
              }}
              style={{ width: "100%", height: "100%", objectFit: "contain", display: "block" }} />
          </Box>
          {!clipUrl && <JumpTimeline seams={take?.seams} videoRef={videoRef} duration={videoDuration} described={Boolean(take?.shots)} />}
          <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
            <Button variant="outlined" size="small" component="a" href={clipUrl || finalUrl} download>
              {t("longTake.actions.download")}
            </Button>
            {!clipUrl && isClips && take?.finish?.status === "done" && !take.final_stale && (
              <Typography variant="caption" sx={{ opacity: 0.8 }}>
                {take.finish.clips === take.finish.of
                  ? t("longTake.clips.finishedAll", { of: take.finish.of })
                  : t("longTake.clips.finishedPart", { clips: take.finish.clips, of: take.finish.of })}
              </Typography>
            )}
            {!clipUrl && isClips && take?.finish?.status === "done" && take.finish.unsmoothed && (
              <Alert severity="warning" sx={{ py: 0 }}>
                {t("longTake.clips.unsmoothed", { reason: take.finish.unsmoothed })}
              </Alert>
            )}
            {!clipUrl && isClips && take?.finish?.status === "done" && take.finish.mouth?.reason
              && !take.finish.mouth.kept && (take.finish.mouth.waits_on || take.finish.mouth.ran) && (
              <Alert severity="warning" sx={{ py: 0 }}>
                {t("longTake.clips.mouthSkipped", { reason: take.finish.mouth.reason })}
              </Alert>
            )}
            {!clipUrl && take?.final_stale && (
              <>
                <Chip size="small" color="warning" label={t("longTake.player.staleChip")} />
                <Typography variant="caption" sx={{ opacity: 0.8 }}>
                  {isClips ? t("longTake.clips.playerStale") : t("longTake.player.stale")}
                </Typography>
              </>
            )}
          </Box>
        </>
      ) : (
        <Typography variant="body2" sx={{ opacity: 0.6 }}>
          {isClips ? t("longTake.clips.playerEmpty") : take?.render ? t("longTake.player.cleared") : t("longTake.player.empty")}
        </Typography>
      )}
      {!isClips && <RenderQueue
        rows={take?.queue}
        playingUrl={playUrl || finalUrl}
        versionUrl={(id) => longTakeFileUrl(take?.versions?.find((v) => v.id === id)?.url)}
        now={now}
        onPlay={(url) => setPlayUrl(url === finalUrl ? null : url)}
        onStop={(id) => apply(() => stopQueuedRender(take.id, id))}
        onRemove={(id) => apply(() => removeQueuedRender(take.id, id))}
      />}
    </Box>
  );

  // The wand beside an open note: writes that note from the text typed so far and the pictures.
  const wandTool = (index, draft) => {
    const label = t(isClips ? "longTake.clips.wandOne" : "longTake.wand.one");
    return (
      <>
        <Tooltip title={label}>
          <span>
            <IconButton size="small" aria-label={label} disabled={locked || wandBusy}
              onClick={() => runWand(index, draft)} sx={{ p: 0.25 }}>
              {wandAt === index ? <CircularProgress size={14} /> : <AutoFixHighIcon sx={{ fontSize: isClips ? 20 : 16 }} />}
            </IconButton>
          </span>
        </Tooltip>
        {wandAt !== index && wandNote?.index === index && (
          <Typography variant="caption" role={wandNote.error ? "alert" : undefined}
            color={wandNote.error ? "error" : "text.secondary"} sx={{ flex: 1, minWidth: 0 }}>
            {wandNote.error || wandNote.status}
          </Typography>
        )}
      </>
    );
  };

  // A clip's length, dragged on the timeline or typed in its dialog; asked about first when it remakes a clip.
  const setClipLength = (index, seconds) => patchWide({ segments: [{ index, span_s: seconds }] },
    t("longTake.clips.spanConfirm", { number: index + 1, seconds }));

  // A heading on a clip or a bridge point where it begins; null takes it off. The clips whose wording changes are made again.
  const directionName = (kind, name) => (name ? t(`longTake.directions.${kind}.${name}`) : t("longTake.directions.none"));
  const setClipHeading = (index, name) => patchWide({ segments: [{ index, heading: name }] },
    t("longTake.directions.headingConfirm", { number: index + 1, name: directionName("heading", name) }));
  // A generated clip after a brought-in video, only when asked for: it opens on the video's last frame.
  const clipAfterVideo = (position) => addPicture(() => insertLongTakeKeyframe(take.id, { at: position + 1, carry: true }));
  // A bridge point dropped where two brought-in videos meet has no generated clip to direct, so one is put between them first.
  const bridgeBetweenVideos = (index, name) => apply(async () => {
    await insertLongTakeKeyframe(take.id, { at: index, carry: true });
    return patchLongTakePlan(take.id, { segments: [{ index, bridge_point: name }] });
  });
  const setClipBridge = (index, name) => (name && segments[index - 1]?.own && segments[index]?.own
    ? bridgeBetweenVideos(index, name)
    : setPlainBridge(index, name));
  const setPlainBridge = (index, name) => patchWide({ segments: [{ index, bridge_point: name }] },
    t("longTake.directions.bridgeConfirm", { before: index, number: index + 1, name: directionName("bridge", name) }));

  const clipRow = isClips && keyframes.length > 0 && (
    <ClipRow
      take={take}
      locked={locked}
      selected={selectedClip}
      onSelect={pickClip}
      onNote={(index, text) => apply(() => patchLongTakePlan(take.id, { segments: [{ index, motion: text }] }))}
      onAddPicture={onAddPicture}
      onReplacePicture={(index) => setPickerFor(index)}
      onDelete={deleteClipPicture}
      onMove={moveClipPicture}
      onMenu={(e, index) => menu.open(e, index)}
      onFromPrevious={(index) => fromPrevious(index)}
      onCarryOn={carryOn}
      onDraw={drawPictures}
      onRestyle={restylePicture}
      onSing={(index, sing) => patchWide({ segments: [{ index, sing }] }, t("longTake.clips.singConfirm", { number: index + 1 }))}
      noteTools={wandTool}
      suggestions={suggestions}
      onRedo={remakeClip}
      onMakeOne={makeOneClip}
      onLength={setClipLength}
      onHeading={setClipHeading}
      onBridge={setClipBridge}
      onClipAfter={clipAfterVideo}
      onPick={(index, version) => {
        const run = () => apply(() => pickLongTakeClip(take.id, index, version));
        // A version made at another length moves the clips after it in time; said before it happens.
        const full = Number(take?.clip_length?.max_s) || clipSeconds;
        const was = Number(segments[index]?.length_s) || full;
        const kept = segments[index]?.versions?.find((v) => v.id === version);
        const then = Number(kept?.length_s) || full;
        if (segments[index]?.own || segments[index]?.sing || Math.abs(then - was) < 0.01) return run();
        return askFirst({ clips_to_remake: [], pictures_to_remake: [] }, run,
          { always: true, text: t("longTake.clips.useLengthConfirm", { number: index + 1, seconds: trimSeconds(then) }), go: t("longTake.clips.versionUse") });
      }}
      onDeleteVersion={(index, version) => askFirst({ clips_to_remake: [], pictures_to_remake: [] },
        () => apply(() => deleteLongTakeClipVersion(take.id, index, version)),
        { always: true, text: t("longTake.clips.deleteVersionConfirm", { number: index + 1 }), go: t("longTake.clips.deleteVersionGo") })}
      onBetween={(index) => setBetweenFor({ index, direction: "right" })}
      onSettleBetween={(proposalId, accept) => {
        const run = () => apply(() => settleLongTakeBetween(take.id, proposalId, accept));
        if (!accept) return run();
        const proposal = plan?.proposals?.find((x) => x.id === proposalId);
        const after = proposal?.after_index;
        // A redrawn picture replaces its own: the clip that lands on it and the one that opens on it were made from the old one.
        if (proposal?.kind === "restyle") {
          return askFirst(readyAmong(after == null ? [] : [after - 1, after]), run,
            { text: t("longTake.clips.restyleConfirm", { number: (after ?? 0) + 1 }) });
        }
        // The picture lands after the one it was painted from: the clip that opens there gets a new ending.
        return askFirst(readyAmong(after == null ? [] : [after]), run,
          { text: t("longTake.clips.useProposalConfirm", { seconds: trimSeconds(clipSeconds) }) });
      }}
    />
  );

  // A clip-by-clip take's row, with its song, Undo/Redo, clips row, and timeline.
  const clipCard = clipRow && (
    <Box data-take-row sx={{ height: "100%", display: "flex", flexDirection: "column", overflow: "auto" }}>
      <Box sx={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 0.5, pr: 1 }}>
        <Box sx={{ flex: "1 1 auto", minWidth: 0 }}>
          <TakeSong take={take} locked={locked} running={running} run={(call) => apply(call, { flush: true })} onAddVideo={addVideo} onDraft={fork}
            dropped={droppedMedia} onDroppedTaken={() => setDroppedMedia(null)} />
        </Box>
        <Box sx={{ display: "flex", alignItems: "center", gap: 0.25, pt: 0.75, flexShrink: 0 }}>
          {["undo", "redo"].map((action) => (
            <Button key={action} size="small" disabled={locked || !take?.["can_" + action]}
              onClick={() => changeHistory(action)} sx={{ minWidth: 0, textTransform: "none" }}>
              {t("longTake.tools." + action)}
            </Button>
          ))}
        </Box>
      </Box>
      <Box sx={{ flex: "1 0 auto", minHeight: 150 }}>{clipRow}</Box>
      <TakeTimeline
        take={take}
        locked={locked}
        onMove={moveClipPicture}
        onSpan={setClipLength}
        onHeading={setClipHeading}
        onBridge={setClipBridge}
        onSelect={pickClip}
        onMenu={(e, index) => menu.open(e, index)}
        player={takePlayer}
        dropAt={locked && !growsOnly ? null : dropHover != null && growsOnly ? keyframes.length : dropHover}
      />
    </Box>
  );

  const stripCard = clipCard || (keyframes.length ? (
    <Box sx={{ height: "100%", display: "flex", flexDirection: "column" }}>
      <Box sx={{ display: "flex", alignItems: "center", gap: 1, px: 1.5, pt: 0.75 }}>
        <Typography variant="caption" sx={{ flex: 1, opacity: 0.6 }}>
          {wandAll ? t("longTake.wand.writingAll") : wandStatus || t("longTake.strip.hint")}
        </Typography>
        {segments.length > 0 && (
          <Tooltip title={t("longTake.wand.allHelp")}>
            <span>
              <IconButton size="small" aria-label={t("longTake.wand.all")} disabled={locked || wandBusy} onClick={runWandAll}>
                {wandAll ? <CircularProgress size={18} /> : <AutoFixHighIcon fontSize="small" />}
              </IconButton>
            </span>
          </Tooltip>
        )}
      </Box>
      <Box sx={{ flex: 1, minHeight: 0 }}>
        <LongTakeFilmstrip
          keyframes={keyframes}
          segments={segments}
          segmentSeconds={segmentS}
          disabled={locked}
          onReorder={(order) => apply(() => reorderLongTakeKeyframes(take.id, order))}
          onMenu={(e, index) => menu.open(e, index)}
          onSaveMotion={saveMotion}
          onEditTurn={notesArePrompts ? undefined : editTurn}
          suggestions={suggestions}
          aspect={(take.settings?.width || 16) / (take.settings?.height || 9)}
          stretchTools={wandTool}
          cardRef={(index, el) => { cardEls.current[index] = el; }}
        />
      </Box>
    </Box>
  ) : (
    <Typography variant="body2" sx={{ p: 1.5, opacity: 0.6 }}>
      {take ? t("longTake.strip.noPlan") : t("longTake.strip.empty")}
    </Typography>
  ));

  // Space plays or pauses a video on the page: the one last played or clicked,
  // else the first one showing. Not while typing or with a control in focus.
  const pageRoot = useRef(null);
  const playCut = useRef(() => {});
  useEffect(() => {
    let last = null; // a video on the page, or CUT for the timeline and its preview
    const CUT = "cut";
    const remember = (e) => {
      if (e.target?.closest?.("[data-cut-player]")) { last = CUT; return; }
      const video = e.target instanceof HTMLVideoElement ? e.target : e.target?.closest?.("[data-space-video]")?.querySelector("video");
      if (video) last = video;
    };
    const onKey = (e) => {
      if (e.code !== "Space" || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
      const at = e.target;
      if (at?.closest?.("input, textarea, select, button, a, video, [contenteditable=true], [role=button], [role=switch], [role=tab], [role=slider], [role=menuitem], [role=option], [role=combobox], [role=dialog]")) return;
      const root = pageRoot.current;
      if (!root) return;
      const showing = (v) => v.offsetParent && v.currentSrc;
      const video = last && last !== CUT && root.contains(last) && last.offsetParent ? last
        : last !== CUT && [...root.querySelectorAll("video")].find((v) => showing(v) && !v.closest("[data-cut-player]"));
      if (!video) {
        const cut = [...root.querySelectorAll("[data-cut-player] video")].some(showing);
        if (!cut) return;
        e.preventDefault();
        playCut.current();
        return;
      }
      e.preventDefault();
      last = video;
      if (video.paused) video.play()?.catch?.(() => {});
      else video.pause();
    };
    document.addEventListener("play", remember, true);
    document.addEventListener("pointerdown", remember, true);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("play", remember, true);
      document.removeEventListener("pointerdown", remember, true);
      document.removeEventListener("keydown", onKey);
    };
  }, []);

  // A picture clicked in the Library card goes where "Add picture" from the library puts it.
  const editorTools = useEditorTools({
    take,
    // What a clip of the take can be asked for from the cut that holds it.
    takeClips: isClips && take ? {
      locked,
      canMake: (position) => canMakeClip(segments[position]),
      canRemake: (position) => Boolean(segments[position]?.url) && !segments[position].own,
      canSetLength: (position) => Boolean(clipLimits(position)),
      make: makeOneClip,
      remake: remakeClip,
      setLength: setLengthFor,
    } : null,
    onOpenTake: openTake,
    onPickImage: (doc) => {
      if (!take) {
        setNewPictures((rows) => (rows.some((row) => row.id === doc.id) ? rows : [...rows, doc]));
        return true;
      }
      return addPicture(() => insertLongTakeKeyframe(take.id, { at: keyframes.length, image: String(doc.id) }));
    },
  });

  playCut.current = editorTools.togglePlay;

  // The timeline is in front until a take is opened; "Make the video" on it brings the Cut card forward.
  const openId = take?.id || null;
  const [bring, setBring] = useState(null);
  useEffect(() => {
    setBring((was) => ({ ids: openId ? ["player", "filmstrip"] : ["preview", "timeline"], at: (was?.at || 0) + 1 }));
  }, [openId]);
  useEffect(() => {
    if (editorTools.making) setBring((was) => ({ ids: ["cut"], at: (was?.at || 0) + 1, unhide: true }));
  }, [editorTools.making]);
  useEffect(() => {
    if (editorTools.landed) setBring((was) => ({ ids: ["preview", "timeline"], at: (was?.at || 0) + 1 }));
  }, [editorTools.landed]);
  useEffect(() => {
    if (editorTools.finished) setBring((was) => ({ ids: ["preview"], at: (was?.at || 0) + 1, unhide: true }));
  }, [editorTools.finished]);
  useEffect(() => {
    if (editorTools.inLibrary) setBring((was) => ({ ids: ["library"], at: (was?.at || 0) + 1, unhide: true }));
  }, [editorTools.inLibrary]);

  let pickerTitle;
  if (pickerFor === "add" || pickerFor === "new") pickerTitle = t("longTake.clips.newPick");
  else if (pickerFor === "start") pickerTitle = t("longTake.form.pickOpening");
  else if (pickerFor === "end") pickerTitle = t("longTake.form.pickClosing");
  else if (pickerFor != null) pickerTitle = t(isClips ? "longTake.clips.pickFor" : "longTake.dialogs.pickPicture", { number: pickerFor + 1 });

  return (
    <PageLayout title={t("longTake.title")} subtitle={t("longTake.subtitle")}>
      {plan && tool && <Dialog open maxWidth="lg" fullWidth onClose={() => setTool(null)}>
        <DialogTitle>{t("longTake.tools." + tool)}</DialogTitle>
        <DialogContent dividers>
          {error && <Alert severity="error">{error}</Alert>}
          {tool === "fork" ? <ForkTake take={take} limits={limits} locked={locked} create={fork} /> :
            tool === "preview" ? <CameraPreview key={take.id} take={take} locked={locked} nest={nest} shift={shift}
            save={(patch) => finishTool(() => patchLongTakePlan(take.id, patch))} /> :
            <RenderReview key={finalUrl} take={take} locked={locked} history={changeHistory} onToCut={editorTools.addClip} />}
        </DialogContent>
        <DialogActions><Button onClick={() => setTool(null)}>{t("longTake.tools.close")}</Button></DialogActions>
      </Dialog>}
      <Box {...dropProps} ref={pageRoot} sx={{ position: "relative" }}>
        {dropNote && (
          <Alert severity={dropNote.severity} onClose={() => setDropNote(null)} sx={{ mb: 1 }}>{dropNote.text}</Alert>
        )}
        <CardWorkspace
          boardKey="long-take"
          version={5}
          minCardPx={320}
          defaultTabGroups={{ library: ["cut", "captions"], preview: ["player"], timeline: ["filmstrip"] }}
          bring={bring}
          cards={[
            { id: "take", title: t("longTake.cards.take"), layout: { x: 0, y: 0, w: 57, h: 42, minW: 45, minH: 24 }, body: takeCard },
            { id: "library", title: t("longTake.cards.library"), layout: { x: 57, y: 0, w: 50, h: 42, minW: 36, minH: 24 }, body: editorTools.libraryCard },
            { id: "cut", title: t("longTake.cards.cut"), layout: { x: 57, y: 0, w: 50, h: 42, minW: 36, minH: 24 }, body: editorTools.cutCard },
            { id: "captions", title: t("longTake.cards.captions"), layout: { x: 57, y: 0, w: 50, h: 42, minW: 36, minH: 24 }, body: editorTools.captionsCard },
            { id: "preview", title: t("longTake.cards.preview"), layout: { x: 107, y: 0, w: 68, h: 42, minW: 45, minH: 24 }, body: editorTools.previewCard },
            { id: "player", title: t("longTake.cards.player"), layout: { x: 107, y: 0, w: 68, h: 42, minW: 45, minH: 24 }, body: playerCard },
            { id: "timeline", title: t("longTake.cards.timeline"), layout: { x: 0, y: 42, w: 175, h: 46, minW: 60, minH: 28 }, body: editorTools.timelineCard },
            { id: "filmstrip", title: t(isClips || (!take && !fromBrief) ? "longTake.cards.pictures" : "longTake.cards.filmstrip"),
              layout: { x: 0, y: 42, w: 175, h: 46, minW: 60, minH: 28 }, body: stripCard },
          ]}
        />
        {fileDrop.isDragActive && (
          <Box data-testid="take-drop-overlay"
            sx={{ position: "absolute", inset: 0, zIndex: 1200, pointerEvents: "none", display: "flex", justifyContent: "center", alignItems: "flex-start",
              border: "2px dashed", borderColor: "primary.main", borderRadius: 2 }}>
            <Typography variant="subtitle2" sx={{ mt: 1, px: 1.5, py: 0.5, borderRadius: 1, bgcolor: "primary.main", color: "primary.contrastText" }}>
              {dropHint}
            </Typography>
          </Box>
        )}
      </Box>

      <EntityContextMenu
        anchorPosition={menu.anchorPosition}
        onClose={menu.close}
        actions={menu.payload != null ? menuActions(menu.payload) : []}
      />
      {settingsDialog}
      <TextDialog dialog={textDialog} onClose={() => setTextDialog(null)} onSubmit={submitText} />
      <TurnDialog dialog={turnDialog} onClose={() => setTurnDialog(null)} onSubmit={submitTurn} />
      <MediaPickerDialog
        open={songPickerOpen}
        kind="audio"
        max={1}
        title={t("longTake.song.pickTitle")}
        onPick={(docs) => { if (docs?.[0]) setNewSong(docs[0]); }}
        onClose={() => setSongPickerOpen(false)}
      />
      <MediaPickerDialog
        open={pickerFor != null}
        kind="image"
        max={pickerFor === "new" || pickerFor === "add" ? 60 : 1}
        title={pickerTitle}
        onPick={(docs) => {
          const doc = docs?.[0];
          const target = pickerFor;
          if (!doc || target == null) return;
          if (target === "new") {
            setNewPictures((rows) => [...rows, ...docs.filter((d) => !rows.some((row) => row.id === d.id))]);
          } else if (target === "add") {
            // One after the other, each at the end, in the order they were picked.
            addPicture(async () => {
              let latest = take;
              for (const d of docs) {
                latest = await insertLongTakeKeyframe(take.id, { at: latest.plan.keyframes.length, image: String(d.id) });
              }
              return latest;
            });
          } else if (target === "start") setStartPicture(doc);
          else if (target === "end") setEndPicture(doc);
          else {
            const run = () => apply(() => patchLongTakePlan(take.id, { keyframes: [{ index: target, image: String(doc.id) }] }));
            // The clip that lands on this picture and the one that opens on it were made from the old one.
            if (isClips) askFirst(readyAmong([target - 1, target]), run, { text: t("longTake.clips.changePictureConfirm", { number: target + 1 }) });
            else run();
          }
        }}
        onClose={() => setPickerFor(null)}
      />
      <Dialog open={Boolean(betweenFor)} onClose={() => setBetweenFor(null)} maxWidth="xs" fullWidth>
        <DialogTitle>{t("longTake.clips.betweenTitle")}</DialogTitle>
        <DialogContent>
          <ToggleButtonGroup size="small" exclusive value={betweenFor?.direction || "right"}
            onChange={(_e, value) => { if (value) setBetweenFor((current) => ({ ...current, direction: value })); }}>
            {["left", "right", "up", "down"].map((name) => (
              <ToggleButton key={name} value={name}>{t(`longTake.clips.direction.${name}`)}</ToggleButton>
            ))}
          </ToggleButtonGroup>
          <Typography variant="body2" sx={{ mt: 1.5, opacity: 0.8 }}>{t("longTake.clips.betweenHelp", { seconds: trimSeconds(clipSeconds) })}</Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setBetweenFor(null)}>{t("longTake.tools.close")}</Button>
          <Button variant="contained" onClick={() => {
            const { index, direction } = betweenFor;
            setBetweenFor(null);
            apply(() => paintLongTakeBetween(take.id, index, direction));
          }}>
            {t("longTake.clips.betweenGo")}
          </Button>
        </DialogActions>
      </Dialog>
      {lengthFor != null && clipLimits(lengthFor) && (
        <Dialog open onClose={() => setLengthFor(null)} maxWidth="xs" fullWidth>
          <DialogTitle>{t("longTake.clips.changeLengthTitle", { number: lengthFor + 1 })}</DialogTitle>
          <DialogContent>
            <LengthField
              length={Number(segments[lengthFor].length_s) > 0 ? Number(segments[lengthFor].length_s) : clipSeconds}
              limits={clipLimits(lengthFor)} disabled={locked}
              onSet={(seconds) => { const at = lengthFor; setLengthFor(null); setClipLength(at, seconds); }} />
          </DialogContent>
          <DialogActions><Button onClick={() => setLengthFor(null)}>{t("longTake.tools.close")}</Button></DialogActions>
        </Dialog>
      )}
      <Dialog open={Boolean(wideConfirm)} onClose={() => setWideConfirm(null)} maxWidth="xs" fullWidth>
        <DialogTitle>
          {t(rendersClips(wideConfirm?.preview) || wideConfirm?.preview?.pictures_to_remake?.length
            ? "longTake.clips.confirmRemakeTitle" : "longTake.clips.confirmTitle")}
        </DialogTitle>
        <DialogContent>
          {wideConfirm?.text && <Typography variant="body2" sx={{ mb: 1 }}>{wideConfirm.text}</Typography>}
          {reachLines(t, wideConfirm?.preview).map((line) => (
            <Typography key={line} variant="body2" sx={{ mb: 0.5 }}>{line}</Typography>
          ))}
          {wideConfirm?.preview?.pictures_to_remake?.length > 0 && (
            <Typography variant="body2" sx={{ mt: 1 }}>{t("longTake.clips.confirmPictures", { count: wideConfirm.preview.pictures_to_remake.length })}</Typography>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => { setWideConfirm(null); setLookDraft(plan?.look || ""); }}>{t("longTake.clips.confirmCancel")}</Button>
          <Button variant="contained" onClick={() => { const { run } = wideConfirm; setWideConfirm(null); run(); }}>
            {wideConfirm?.go || t("longTake.clips.confirmGo")}
          </Button>
        </DialogActions>
      </Dialog>
      <ConfirmPopover
        anchorEl={deleteTakeAnchor}
        message={t("longTake.actions.deleteTakeConfirm")}
        confirmLabel={t("longTake.actions.deleteTake")}
        onConfirm={async () => {
          try {
            await deleteLongTake(take.id);
          } catch (e) {
            throw new Error(apiError(e));
          }
          openTake("");
          refreshList();
        }}
        onClose={() => setDeleteTakeAnchor(null)}
      />
      <ConfirmPopover
        anchorEl={replanAnchor}
        message={t(isClips ? "longTake.clips.replanConfirm" : "longTake.actions.replanConfirm")}
        confirmLabel={t("longTake.actions.replanConfirmLabel")}
        onConfirm={async () => {
          // Plan again reads the saved brief, so typed text is saved first.
          const failed = await flushSaves();
          if (failed) throw new Error(failed);
          try {
            showTake(await replanLongTake(take.id));
          } catch (e) {
            throw new Error(apiError(e));
          }
        }}
        onClose={() => setReplanAnchor(null)}
      />
      <ConfirmPopover
        anchorEl={deleteFor?.anchorEl || null}
        message={
          deleteFor && isClips
            ? t("longTake.clips.deleteConfirm", { number: deleteFor.index + 1, length: lengthWith(keyframes.length - 1) })
            : deleteFor
            ? t(deleteFor.hasFile ? "longTake.dialogs.deleteWithFile" : "longTake.dialogs.deleteNoFile", {
              number: deleteFor.index + 1,
              seconds: trimSeconds(afterEdit(deleteFor.index, false).at(-1)),
            })
            : ""
        }
        confirmLabel={t("longTake.dialogs.deleteConfirm")}
        onConfirm={async () => {
          try {
            showTake(await deleteLongTakeKeyframe(take.id, deleteFor.index));
          } catch (e) {
            throw new Error(apiError(e));
          }
        }}
        onClose={() => setDeleteFor(null)}
      />
    </PageLayout>
  );
};

export default LongTakePage;
