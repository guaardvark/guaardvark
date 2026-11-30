// frontend/src/pages/VarkVidPage.jsx
// VarkVid: a couple of sentences become a plan, the plan becomes a narrated video
// with motion graphics, captions and a music bed. No GPU is needed. Three steps
// on one page: the brief, the plan a person approves or changes, and the videos.
// Plans and renders are tool jobs, so the footer shows them and leaving the page
// does not stop them; the running job is kept in this browser to pick up again.

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Chip,
  Collapse,
  Divider,
  FormControl,
  IconButton,
  InputLabel,
  LinearProgress,
  MenuItem,
  Paper,
  Select,
  Stack,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  Add as AddIcon,
  Delete as DeleteIcon,
  Download as DownloadIcon,
  ExpandLess as ExpandLessIcon,
  ExpandMore as ExpandMoreIcon,
  MovieFilter as ShotcutIcon,
  PlayArrow as PlayIcon,
  Replay as ReplayIcon,
  UploadFile as UploadIcon,
} from "@mui/icons-material";
import {
  addMedia,
  addTrack,
  getJob,
  getProgress,
  getStatus,
  listRuns,
  openInShotcut,
  previewShot,
  reviewPlan,
  startPlan,
  startRender,
  stopRender,
} from "../api/varkvidService";
import { useUiTranslation } from "../i18n";

const POLL_WAIT_S = 3;
const PREVIEW_DELAY_MS = 500;
const PENDING_KEY = "varkvid.pendingJob.v1";
const DRAFT_KEY = "varkvid.plan.v1";
// What the plan was asked for, so Redo still works after a reload.
const BRIEF_KEY = "varkvid.brief.v1";

// The text fields each layout shows on the plan card. List fields hold one item per line.
const LAYOUT_FIELDS = {
  title: [["heading", 70], ["kicker", 34]],
  statement: [["heading", 110]],
  stat: [["value", 12], ["label", 70], ["kicker", 34]],
  list: [["heading", 60], ["items", 58, true]],
  steps: [["heading", 60], ["items", 44, true]],
  compare: [["left_title", 22], ["right_title", 22], ["left_items", 40, true], ["right_items", 40, true]],
  quote: [["heading", 150], ["attribution", 50]],
  chart: [["heading", 60]],
  still: [["heading", 70]],
  clip: [["heading", 70]],
  closing: [["heading", 70], ["action", 46]],
};
// A chart's bars come only from the planner, so it is not offered as a layout to switch to.
const LAYOUTS = Object.keys(LAYOUT_FIELDS).filter((name) => name !== "chart");
const MEDIA_LAYOUTS = new Set(["still", "clip"]);

const readStored = (key) => {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
};

const writeStored = (key, value) => {
  try {
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage blocked: the page still works, it only forgets on reload.
  }
};

// Plan notes point at shots by position; keep them on the same shots as shots move.
const remapNotes = (notes, where) =>
  (notes || []).flatMap((note) => {
    if (note.shot == null) return [note];
    const shot = where(note.shot);
    return shot == null ? [] : [{ ...note, shot }];
  });

const minutes = (seconds) => {
  const whole = Math.round(seconds);
  return whole < 60 ? `${whole}s` : `${Math.floor(whole / 60)}m ${String(whole % 60).padStart(2, "0")}s`;
};

/** A still of the shot, redrawn a moment after its text stops changing. */
const ShotPreview = ({ shot, index, count, look, shape, t }) => {
  const [url, setUrl] = useState(null);
  useEffect(() => {
    const controller = new AbortController();
    let made = null;
    const timer = setTimeout(async () => {
      try {
        made = await previewShot({ shot, look, shape, index, count }, controller.signal);
        setUrl(made);
      } catch {
        // A cancelled or failed still only leaves the last one showing.
      }
    }, PREVIEW_DELAY_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
      if (made) URL.revokeObjectURL(made);
    };
  }, [shot, look, shape, index, count]);
  const tall = shape === "tall";
  return (
    <Box
      sx={{
        flex: "0 0 auto",
        // Sits beside a taller column of fields; without this the row
        // stretches the box and the still is squashed to fit.
        alignSelf: "flex-start",
        width: tall ? 120 : 256,
        aspectRatio: tall ? "9 / 16" : "16 / 9",
        borderRadius: 1,
        overflow: "hidden",
        bgcolor: "action.hover",
      }}
    >
      {url && (
        <Box component="img" src={url} alt={t("varkvid.shot.preview")} sx={{ width: "100%", height: "100%", objectFit: "contain", display: "block" }} />
      )}
    </Box>
  );
};

const ShotCard = React.memo(function ShotCard({ shot, index, count, look, shape, notes, problem, onChange, onMove, onRemove, onError, t }) {
  const fields = LAYOUT_FIELDS[shot.template];
  const set = (name, value) => onChange(index, { ...shot, [name]: value });
  const mediaRef = useRef(null);
  const onMedia = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    try {
      const res = await addMedia(file);
      onChange(index, { ...shot, media: res.data.id, media_url: res.data.url, media_kind: res.data.kind });
    } catch (err) {
      onError(err.message);
    }
  };
  return (
    <Paper variant="outlined" sx={{ p: 1.5, borderColor: problem ? "error.main" : undefined }}>
      <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
        <Chip size="small" label={index + 1} />
        {fields ? (
          <FormControl size="small" sx={{ minWidth: 150 }}>
            <InputLabel>{t("varkvid.shot.layout")}</InputLabel>
            <Select
              label={t("varkvid.shot.layout")}
              value={shot.template}
              onChange={(e) => onChange(index, { ...shot, template: e.target.value })}
            >
              {(shot.template === "chart" ? [...LAYOUTS, "chart"] : LAYOUTS).map((name) => (
                <MenuItem key={name} value={name}>{t(`varkvid.layouts.${name}`)}</MenuItem>
              ))}
            </Select>
          </FormControl>
        ) : (
          <Chip size="small" variant="outlined" label={t(`varkvid.layouts.${shot.template}`)} />
        )}
        <Box sx={{ flexGrow: 1 }} />
        <Tooltip title={t("varkvid.shot.up")}>
          <span>
            <IconButton size="small" disabled={index === 0} onClick={() => onMove(index, -1)}>
              <ExpandLessIcon fontSize="small" />
            </IconButton>
          </span>
        </Tooltip>
        <Tooltip title={t("varkvid.shot.down")}>
          <span>
            <IconButton size="small" disabled={index === count - 1} onClick={() => onMove(index, 1)}>
              <ExpandMoreIcon fontSize="small" />
            </IconButton>
          </span>
        </Tooltip>
        <Tooltip title={t("varkvid.shot.remove")}>
          <span>
            <IconButton size="small" disabled={count <= 2} onClick={() => onRemove(index)}>
              <DeleteIcon fontSize="small" />
            </IconButton>
          </span>
        </Tooltip>
      </Stack>
      <Stack direction={{ xs: "column", md: "row" }} spacing={1.5}>
        <ShotPreview shot={shot} index={index} count={count} look={look} shape={shape} t={t} />
        <Stack spacing={1} sx={{ flex: "1 1 0", minWidth: 0 }}>
        {MEDIA_LAYOUTS.has(shot.template) && (
          <Stack direction="row" spacing={1} alignItems="center">
            <input
              ref={mediaRef}
              type="file"
              hidden
              accept={shot.template === "still" ? "image/*" : "video/*"}
              onChange={onMedia}
            />
            <Button size="small" startIcon={<UploadIcon />} onClick={() => mediaRef.current?.click()}>
              {t(shot.template === "still" ? "varkvid.shot.choosePicture" : "varkvid.shot.chooseClip")}
            </Button>
            {shot.media_url && (
              <Box
                component={shot.media_kind === "video" ? "video" : "img"}
                src={shot.media_url}
                alt=""
                sx={{ height: 56, borderRadius: 0.5 }}
              />
            )}
          </Stack>
        )}
        <TextField
          size="small"
          multiline
          minRows={2}
          label={t("varkvid.shot.narration")}
          value={shot.narration || ""}
          onChange={(e) => set("narration", e.target.value)}
        />
        {(fields || []).map(([name, limit, isList]) => (
          <TextField
            key={name}
            size="small"
            multiline={Boolean(isList)}
            minRows={isList ? 2 : 1}
            label={t(`varkvid.fields.${name}`)}
            value={isList ? (shot[name] || []).join("\n") : shot[name] || ""}
            helperText={isList ? t("varkvid.shot.onePerLine") : undefined}
            inputProps={isList ? undefined : { maxLength: limit }}
            onChange={(e) => set(name, isList ? e.target.value.split("\n") : e.target.value)}
            onBlur={isList ? () => set(name, (shot[name] || []).map((s) => s.trim()).filter(Boolean)) : undefined}
          />
        ))}
      </Stack>
      </Stack>
      {problem && (
        <Alert severity="error" sx={{ mt: 1, py: 0 }}>{t(`varkvid.problems.${problem.code}`)}</Alert>
      )}
      {notes.length > 0 && (
        <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap" sx={{ mt: 1 }}>
          {notes.map((note, i) => (
            <Chip
              key={i}
              size="small"
              color={note.level === "check" ? "warning" : "default"}
              variant="outlined"
              label={t(`varkvid.notes.${note.code}`, { value: note.value, defaultValue: note.code })}
            />
          ))}
        </Stack>
      )}
    </Paper>
  );
});

const RunCard = ({ run, t, onShotcut }) => {
  const shapes = Object.entries(run.shapes || {});
  return (
    <Paper variant="outlined" sx={{ p: 1.5 }}>
      <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>{run.title}</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>{run.summary}</Typography>
      <Stack direction={{ xs: "column", md: "row" }} spacing={2}>
        {shapes.map(([shape, info]) => (
          <Box key={shape} sx={{ flex: shape === "wide" ? "2 1 0" : "1 1 0", minWidth: 0 }}>
            <Box
              component="video"
              controls
              preload="metadata"
              src={info.video}
              sx={{ width: "100%", maxHeight: 420, borderRadius: 1, bgcolor: "black", display: "block" }}
            />
            <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap" sx={{ mt: 1 }}>
              <Button size="small" startIcon={<DownloadIcon />} href={`${info.video}?download=1`}>
                {t("varkvid.run.video")}
              </Button>
              <Button size="small" startIcon={<DownloadIcon />} href={`${info.captions}?download=1`}>
                {t("varkvid.run.captions")}
              </Button>
              <Button size="small" startIcon={<ShotcutIcon />} onClick={() => onShotcut(run.id, shape)}>
                {t("varkvid.run.shotcut")}
              </Button>
            </Stack>
          </Box>
        ))}
      </Stack>
    </Paper>
  );
};

export default function VarkVidPage() {
  const { t } = useUiTranslation();
  const [status, setStatus] = useState(null);
  const [statusError, setStatusError] = useState("");
  const [asked] = useState(() => readStored(BRIEF_KEY) || {});
  const [brief, setBrief] = useState(asked.brief || "");
  const [facts, setFacts] = useState(asked.facts || "");
  const [showFacts, setShowFacts] = useState(false);
  const [seconds, setSeconds] = useState(asked.seconds || 60);
  const [shapes, setShapes] = useState(asked.shapes?.length ? asked.shapes : ["wide"]);
  const [look, setLook] = useState(asked.look || "");
  const [plan, setPlan] = useState(() => readStored(DRAFT_KEY));
  const [redoNote, setRedoNote] = useState("");
  const [track, setTrack] = useState("auto");
  const [voiceId, setVoiceId] = useState("");
  const [busy, setBusy] = useState(null); // "plan" | "render" | null
  const [progress, setProgress] = useState(null);
  const [error, setError] = useState("");
  const [problems, setProblems] = useState([]);
  const [runs, setRuns] = useState([]);
  const pollingRef = useRef(null);
  const stoppingRef = useRef(false);
  const progressKeyRef = useRef(null);
  const fileRef = useRef(null);

  const refreshRuns = useCallback(async () => {
    try {
      const res = await listRuns();
      setRuns(res.data?.runs || []);
    } catch {
      // The list is a convenience; the page works without it.
    }
  }, []);

  const refreshStatus = useCallback(async () => {
    try {
      const res = await getStatus();
      setStatus(res.data);
      setStatusError("");
      if (!(res.data?.tracks || []).some((x) => x.mood !== "own")) {
        setTrack((current) => (current === "auto" ? "none" : current));
      }
    } catch (err) {
      setStatusError(err.message);
    }
  }, []);

  useEffect(() => {
    refreshStatus();
    refreshRuns();
  }, [refreshStatus, refreshRuns]);

  useEffect(() => {
    writeStored(DRAFT_KEY, plan);
  }, [plan]);

  useEffect(() => {
    writeStored(BRIEF_KEY, { brief, facts, seconds, shapes, look });
  }, [brief, facts, seconds, shapes, look]);

  const follow = useCallback(async (kind, jobId, progressKey) => {
    pollingRef.current = jobId;
    progressKeyRef.current = progressKey || null;
    stoppingRef.current = false;
    setBusy(kind);
    while (pollingRef.current === jobId) {
      let snapshot;
      try {
        const res = await getJob(jobId, POLL_WAIT_S);
        snapshot = res.data;
      } catch (err) {
        if (pollingRef.current !== jobId) return;
        writeStored(PENDING_KEY, null);
        setBusy(null);
        setProgress(null);
        setError(err.status === 404 ? t("varkvid.jobLost") : err.message);
        return;
      }
      if (pollingRef.current !== jobId) return;
      if (progressKey) {
        try {
          const res = await getProgress(progressKey);
          setProgress(res.data);
        } catch {
          // The bar is a convenience; the job carries on.
        }
      }
      if (snapshot.status === "done" || snapshot.status === "failed") {
        writeStored(PENDING_KEY, null);
        setBusy(null);
        setProgress(null);
        const result = snapshot.result || {};
        if (!result.success) {
          if (!stoppingRef.current) setError(result.error || t("varkvid.failed"));
        } else if (kind === "plan") {
          setPlan(result.output);
          setProblems([]);
        } else {
          refreshRuns();
        }
        return;
      }
    }
  }, [refreshRuns, t]);

  useEffect(() => {
    const pending = readStored(PENDING_KEY);
    if (pending?.jobId) follow(pending.kind, pending.jobId, pending.progressKey);
    return () => {
      pollingRef.current = null;
    };
  }, [follow]);

  const beginPlan = async (notes = "") => {
    setError("");
    try {
      // With a note, the planner is shown the plan as it is on the card and asked to change it.
      const previous = notes.trim() && plan?.shots ? plan : null;
      const res = await startPlan({ brief, seconds, shapes, look: look || null, facts, notes, previous });
      writeStored(PENDING_KEY, { kind: "plan", jobId: res.data.job_id });
      follow("plan", res.data.job_id);
    } catch (err) {
      setError(err.message);
    }
  };

  const beginRender = async () => {
    setError("");
    try {
      const check = await reviewPlan(plan, shapes);
      const found = check.data?.problems || [];
      setProblems(found);
      if (found.length) return;
      const res = await startRender({
        plan,
        shapes,
        track,
        voice: voiceId || null,
        engine: voiceId ? (status?.voices?.kokoro?.includes(voiceId) ? "kokoro" : "piper") : "auto",
      });
      writeStored(PENDING_KEY, { kind: "render", jobId: res.data.job_id, progressKey: res.data.progress_key });
      follow("render", res.data.job_id, res.data.progress_key);
    } catch (err) {
      setError(err.message);
    }
  };

  const stop = async () => {
    stoppingRef.current = true;
    try {
      await stopRender(progressKeyRef.current);
    } catch (err) {
      setError(err.message);
    }
  };

  const changeShot = useCallback((index, shot) => {
    setPlan((current) => ({ ...current, shots: current.shots.map((s, i) => (i === index ? shot : s)) }));
  }, []);

  // Review problems are by position too; they are cleared when shots move and found again on Approve.
  const moveShot = useCallback((index, step) => {
    setProblems([]);
    setPlan((current) => {
      const next = [...current.shots];
      const [shot] = next.splice(index, 1);
      next.splice(index + step, 0, shot);
      const other = index + step;
      const where = (i) => (i === index ? other : i === other ? index : i);
      return { ...current, shots: next, notes: remapNotes(current.notes, where) };
    });
  }, []);

  const removeShot = useCallback((index) => {
    setProblems([]);
    setPlan((current) => ({
      ...current,
      shots: current.shots.filter((_, i) => i !== index),
      notes: remapNotes(current.notes, (i) => (i === index ? null : i > index ? i - 1 : i)),
    }));
  }, []);

  const addShot = () => {
    setProblems([]);
    setPlan((current) => {
      const next = [...current.shots];
      const at = Math.max(1, next.length - 1);
      next.splice(at, 0, { template: "statement", heading: "", narration: "" });
      return { ...current, shots: next, notes: remapNotes(current.notes, (i) => (i >= at ? i + 1 : i)) };
    });
  };

  const onUpload = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    try {
      const res = await addTrack(file);
      await refreshStatus();
      setTrack(res.data.id);
    } catch (err) {
      setError(err.message);
    }
  };

  const onShotcut = useCallback(async (runId, shape) => {
    try {
      await openInShotcut(runId, shape);
    } catch (err) {
      setError(err.message);
    }
  }, []);

  const notesByShot = useMemo(() => {
    const map = {};
    (plan?.notes || []).forEach((note) => {
      if (note.level !== "check" || note.shot == null) return;
      (map[note.shot] = map[note.shot] || []).push(note);
    });
    return map;
  }, [plan]);

  const planNotes = (plan?.notes || []).filter((n) => n.level === "check" && n.shot == null);
  const speakers = Object.entries(plan?.cast || {});
  const voices = status?.voices || {};
  const allVoices = [...(voices.kokoro || []), ...(voices.piper || [])];
  const noVoice = status && !status.engines?.kokoro && !status.engines?.piper;
  const blocked = status && (!status.melt || noVoice);

  return (
    // The app shell clips its content, so the page scrolls itself: a plan
    // with many shots runs well past one screen.
    <Box sx={{ flex: 1, minHeight: 0, overflowY: "auto" }}>
      <Box sx={{ p: 2, display: "flex", flexDirection: "column", gap: 2, maxWidth: 1180, mx: "auto", width: "100%" }}>
        <Box>
          <Typography variant="h5" sx={{ fontWeight: 700 }}>{t("varkvid.title")}</Typography>
          <Typography variant="body2" color="text.secondary">{t("varkvid.subtitle")}</Typography>
        </Box>
        {statusError && <Alert severity="error">{statusError}</Alert>}
        {status && !status.melt && <Alert severity="warning">{t("varkvid.needsMelt")}</Alert>}
        {noVoice && <Alert severity="warning">{t("varkvid.needsVoice")}</Alert>}
        {error && <Alert severity="error" onClose={() => setError("")}>{error}</Alert>}

        <Paper variant="outlined" sx={{ p: 2 }}>
          <Stack spacing={1.5}>
            <TextField
              multiline
              minRows={3}
              label={t("varkvid.brief.label")}
              placeholder={t("varkvid.brief.placeholder")}
              value={brief}
              onChange={(e) => setBrief(e.target.value)}
            />
            <Box>
              <Button size="small" onClick={() => setShowFacts((v) => !v)}
                endIcon={showFacts ? <ExpandLessIcon /> : <ExpandMoreIcon />}>
                {t("varkvid.brief.factsToggle")}
              </Button>
              <Collapse in={showFacts}>
                <TextField
                  fullWidth
                  multiline
                  minRows={3}
                  sx={{ mt: 1 }}
                  label={t("varkvid.brief.facts")}
                  helperText={t("varkvid.brief.factsHelp")}
                  value={facts}
                  onChange={(e) => setFacts(e.target.value)}
                />
              </Collapse>
            </Box>
            <Stack direction="row" spacing={2} useFlexGap flexWrap="wrap" alignItems="center">
              <FormControl size="small" sx={{ minWidth: 130 }}>
                <InputLabel>{t("varkvid.brief.length")}</InputLabel>
                <Select label={t("varkvid.brief.length")} value={seconds} onChange={(e) => setSeconds(e.target.value)}>
                  {(status?.lengths || [30, 60, 90, 120]).map((s) => (
                    <MenuItem key={s} value={s}>{minutes(s)}</MenuItem>
                  ))}
                </Select>
              </FormControl>
              <ToggleButtonGroup
                size="small"
                value={shapes}
                onChange={(_e, value) => value.length && setShapes(value)}
                aria-label={t("varkvid.brief.shape")}
              >
                <ToggleButton value="wide" sx={{ textTransform: "none" }}>{t("varkvid.shapes.wide")}</ToggleButton>
                <ToggleButton value="tall" sx={{ textTransform: "none" }}>{t("varkvid.shapes.tall")}</ToggleButton>
              </ToggleButtonGroup>
              <FormControl size="small" sx={{ minWidth: 150 }}>
                <InputLabel shrink>{t("varkvid.brief.look")}</InputLabel>
                <Select
                  notched
                  label={t("varkvid.brief.look")}
                  value={look}
                  onChange={(e) => {
                    setLook(e.target.value);
                    if (e.target.value) setPlan((p) => (p ? { ...p, look: e.target.value } : p));
                  }}
                  displayEmpty
                >
                  <MenuItem value="">{t("varkvid.brief.lookAuto")}</MenuItem>
                  {(status?.looks || []).map((l) => (
                    <MenuItem key={l.id} value={l.id}>
                      <Box component="span" sx={{ display: "inline-block", width: 12, height: 12, mr: 1,
                        borderRadius: "50%", bgcolor: l.accent, border: "2px solid", borderColor: l.base }} />
                      {t(`varkvid.looks.${l.id}`, { defaultValue: l.label })}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              <Box sx={{ flexGrow: 1 }} />
              <Button
                variant="contained"
                disabled={Boolean(busy) || brief.trim().length < 10 || Boolean(status && !status.model)}
                onClick={() => beginPlan()}
              >
                {t("varkvid.brief.plan")}
              </Button>
            </Stack>
            {status?.model && (
              <Typography variant="caption" color="text.secondary">
                {t("varkvid.brief.model", { model: status.model })}
              </Typography>
            )}
            {busy === "plan" && <LinearProgress aria-label={t("varkvid.planning")} />}
            {busy === "plan" && (
              <Typography variant="caption" color="text.secondary">{t("varkvid.planning")}</Typography>
            )}
          </Stack>
        </Paper>

        {plan?.shots && (
          <Paper variant="outlined" sx={{ p: 2 }}>
            <Stack spacing={1.5}>
              <Stack direction="row" spacing={1} alignItems="center" useFlexGap flexWrap="wrap">
                <Typography variant="h6" sx={{ fontWeight: 700, flexGrow: 1 }}>{t("varkvid.plan.heading")}</Typography>
                <Chip size="small" label={t("varkvid.plan.spoken", { time: minutes(plan.estimated_seconds || 0) })} />
                <Chip
                  size="small"
                  variant="outlined"
                  label={plan.estimate
                    ? t("varkvid.plan.renderTime", { time: minutes(plan.estimate.seconds), count: plan.estimate.from_renders })
                    : t("varkvid.plan.renderUnmeasured")}
                />
              </Stack>
              <TextField
                size="small"
                label={t("varkvid.plan.title")}
                value={plan.title || ""}
                onChange={(e) => setPlan({ ...plan, title: e.target.value })}
              />
              <TextField
                size="small"
                multiline
                label={t("varkvid.plan.summary")}
                value={plan.summary || ""}
                onChange={(e) => setPlan({ ...plan, summary: e.target.value })}
              />
              {planNotes.map((note, i) => (
                <Alert key={i} severity="warning" sx={{ py: 0 }}>
                  {t(`varkvid.notes.${note.code}`, { value: note.seconds ?? note.value, defaultValue: note.code })}
                </Alert>
              ))}
              {plan.shots.map((shot, index) => (
                <ShotCard
                  key={index}
                  shot={shot}
                  index={index}
                  count={plan.shots.length}
                  look={plan.look}
                  shape={shapes[0]}
                  notes={notesByShot[index] || []}
                  problem={problems.find((p) => p.shot === index)}
                  onChange={changeShot}
                  onMove={moveShot}
                  onRemove={removeShot}
                  onError={setError}
                  t={t}
                />
              ))}
              <Box>
                <Button size="small" startIcon={<AddIcon />} onClick={addShot}>{t("varkvid.plan.addShot")}</Button>
              </Box>
              <Divider />
              {speakers.length > 0 && (
                <Stack spacing={1}>
                  <Stack direction="row" spacing={2} useFlexGap flexWrap="wrap" alignItems="center">
                    {speakers.map(([name, who]) => (
                      <FormControl key={name} size="small" sx={{ minWidth: 190 }}>
                        <InputLabel shrink>{t("varkvid.plan.speaker", { name })}</InputLabel>
                        <Select
                          notched
                          displayEmpty
                          label={t("varkvid.plan.speaker", { name })}
                          value={who || ""}
                          onChange={(e) => setPlan({ ...plan, cast: { ...plan.cast, [name]: e.target.value } })}
                        >
                          <MenuItem value="">{t("varkvid.plan.speakerNarrator")}</MenuItem>
                          {(who && !allVoices.includes(who) ? [who, ...allVoices] : allVoices).map((v) => (
                            <MenuItem key={v} value={v}>{v}</MenuItem>
                          ))}
                        </Select>
                      </FormControl>
                    ))}
                  </Stack>
                  <Typography variant="caption" color="text.secondary">
                    {t("varkvid.plan.speakersHelp", { name: speakers[0][0] })}
                  </Typography>
                </Stack>
              )}
              <Stack direction="row" spacing={2} useFlexGap flexWrap="wrap" alignItems="center">
                <FormControl size="small" sx={{ minWidth: 190 }}>
                  <InputLabel shrink>{t("varkvid.plan.voice")}</InputLabel>
                  <Select notched label={t("varkvid.plan.voice")} value={voiceId} onChange={(e) => setVoiceId(e.target.value)} displayEmpty>
                    <MenuItem value="">{t("varkvid.plan.voiceAuto")}</MenuItem>
                    {allVoices.map((v) => <MenuItem key={v} value={v}>{v}</MenuItem>)}
                  </Select>
                </FormControl>
                <FormControl size="small" sx={{ minWidth: 210 }}>
                  <InputLabel>{t("varkvid.plan.music")}</InputLabel>
                  <Select label={t("varkvid.plan.music")} value={track} onChange={(e) => setTrack(e.target.value)}>
                    {(status?.tracks || []).some((x) => x.mood !== "own") && (
                      <MenuItem value="auto">{t("varkvid.plan.musicAuto")}</MenuItem>
                    )}
                    <MenuItem value="none">{t("varkvid.plan.musicNone")}</MenuItem>
                    {(status?.tracks || []).map((x) => <MenuItem key={x.id} value={x.id}>{x.title}</MenuItem>)}
                  </Select>
                </FormControl>
                <input ref={fileRef} type="file" accept="audio/*" hidden onChange={onUpload} />
                <Button size="small" startIcon={<UploadIcon />} onClick={() => fileRef.current?.click()}>
                  {t("varkvid.plan.addMusic")}
                </Button>
                <Box sx={{ flexGrow: 1 }} />
              </Stack>
              <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap" alignItems="center">
                <TextField
                  size="small"
                  sx={{ flex: "1 1 260px" }}
                  label={t("varkvid.plan.redoNote")}
                  value={redoNote}
                  onChange={(e) => setRedoNote(e.target.value)}
                />
                <Button
                  startIcon={<ReplayIcon />}
                  disabled={Boolean(busy) || brief.trim().length < 10 || Boolean(status && !status.model)}
                  onClick={() => beginPlan(redoNote)}
                >
                  {t("varkvid.plan.redo")}
                </Button>
                <Button variant="contained" startIcon={<PlayIcon />} disabled={Boolean(busy) || Boolean(blocked)} onClick={beginRender}>
                  {t("varkvid.plan.approve")}
                </Button>
              </Stack>
              {busy === "render" && (
                <Box>
                  <LinearProgress
                    variant={progress?.share ? "determinate" : "indeterminate"}
                    value={Math.round((progress?.share || 0) * 100)}
                  />
                  <Stack direction="row" alignItems="center" justifyContent="space-between">
                    <Typography variant="caption" color="text.secondary">{progress?.stage || t("varkvid.rendering")}</Typography>
                    <Button size="small" onClick={stop}>{t("varkvid.stop")}</Button>
                  </Stack>
                </Box>
              )}
            </Stack>
          </Paper>
        )}

        {runs.length > 0 && (
          <Stack spacing={1.5}>
            <Typography variant="h6" sx={{ fontWeight: 700 }}>{t("varkvid.run.heading")}</Typography>
            {runs.map((run) => <RunCard key={run.id} run={run} t={t} onShotcut={onShotcut} />)}
          </Stack>
        )}
      </Box>
    </Box>
  );
}
