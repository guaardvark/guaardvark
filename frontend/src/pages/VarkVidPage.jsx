// frontend/src/pages/VarkVidPage.jsx
// VarkVid: a couple of sentences become a plan, the plan becomes a narrated video
// with motion graphics, captions and a music bed. No GPU is needed. Four cards on
// the shared board: the brief, the plan a person approves or changes, the voice
// and music, and the videos. The header's button is always the next step.
// Plans and renders are tool jobs, so the footer shows them and leaving the page
// does not stop them; the running job is kept in this browser to pick up again.

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Collapse,
  FormControl,
  InputLabel,
  LinearProgress,
  MenuItem,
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
  ExpandLess as ExpandLessIcon,
  ExpandMore as ExpandMoreIcon,
  Inventory2Outlined as PackageIcon,
  ListAlt as PlanIcon,
  PlayArrow as PlayIcon,
  Replay as ReplayIcon,
  Stop as StopIcon,
  UploadFile as UploadIcon,
} from "@mui/icons-material";
import {
  addTrack,
  getJob,
  getProgress,
  getRun,
  getStatus,
  listRuns,
  openInShotcut,
  openPackage,
  reviewPlan,
  savePackage,
  startPlan,
  startRender,
  stopRender,
  styleSampleUrl,
} from "../api/varkvidService";
import PageLayout from "../components/layout/PageLayout";
import PageStatus, { PagePrimaryAction, StatusChip } from "../components/layout/PageStatus";
import { CardWorkspace } from "../components/board";
import EmptyState from "../components/common/EmptyState";
import ScheduleRequestButton from "../components/jobs/ScheduleRequestButton";
import { ConfirmActionDialog } from "../components/settings/ui";
import FileDropOverlay from "../components/chat/FileDropOverlay";
import useFileDropZone from "../hooks/useFileDropZone";
import BannerAndNames from "../components/varkvid/BannerAndNames";
import ShotCard from "../components/varkvid/ShotCard";
import VideosCard from "../components/varkvid/VideosCard";
import VoiceSelect, { isSavedVoice } from "../components/varkvid/VoiceSelect";
import useHear from "../components/varkvid/useHear";
import { minutes, stageText } from "../components/varkvid/shared";
import { useUiTranslation } from "../i18n";
import { installEditorTool } from "../api/videoEditorService";
import { offerNetworkAccess } from "../api/networkAccess";
import { useDownloadStatus, useInstallThen } from "../stores/useModelDownloadsStore";
import { VOICE_DEFAULTS } from "../config/voiceDefaults";

const POLL_WAIT_S = 3;
const PENDING_KEY = "varkvid.pendingJob.v1";
const DRAFT_KEY = "varkvid.plan.v1";
// What the plan was asked for, so Redo still works after a reload.
const BRIEF_KEY = "varkvid.brief.v1";
const SOUND_KEY = "varkvid.sound.v1";
// Whether the plan on the card has been changed by hand since the planner wrote it.
const EDITED_KEY = "varkvid.planEdited.v1";
// Until /status answers; its "limits" come from backend/services/varkvid/writer.py.
const MIN_BRIEF_CHARS = 10;
// A field shows how much of its limit is used once it passes this share.
const COUNT_FROM = 0.8;
const NO_NOTES = [];
const CONFIRM_LABELS = { open: "varkvid.run.openPlan", package: "varkvid.package.open", clear: "varkvid.plan.clear", replan: "varkvid.confirm.replan" };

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

// The brief fills its card: the field, its outline and the textarea all stretch.
const fillFieldSx = {
  flex: 1,
  minHeight: 88,
  "& .MuiInputBase-root": { height: "100%", alignItems: "flex-start" },
  // The visible textarea, not the hidden one MUI measures rows with.
  "& textarea:not([aria-hidden])": { height: "100% !important", overflowY: "auto !important" },
};
const cardBodySx = { p: 1.5, display: "flex", flexDirection: "column", gap: 1.25, flex: 1, minHeight: 0 };
const plainButtonSx = { textTransform: "none" };
const primarySx = { textTransform: "none", borderRadius: 1, fontWeight: 600, whiteSpace: "nowrap" };

export default function VarkVidPage() {
  const { t } = useUiTranslation();
  const navigate = useNavigate();
  // /varkvid?run=<id> opens that run's plan (chat's "Edit in VarkVid" links here).
  const [searchParams, setSearchParams] = useSearchParams();
  const runParam = searchParams.get("run");
  const [status, setStatus] = useState(null);
  const [statusError, setStatusError] = useState("");
  const [asked] = useState(() => readStored(BRIEF_KEY) || {});
  const [sound] = useState(() => readStored(SOUND_KEY) || {});
  const [brief, setBrief] = useState(asked.brief || "");
  const [facts, setFacts] = useState(asked.facts || "");
  const [showFacts, setShowFacts] = useState(Boolean(asked.facts));
  const [seconds, setSeconds] = useState(asked.seconds || 60);
  const [shapes, setShapes] = useState(asked.shapes?.length ? asked.shapes : ["wide"]);
  const [look, setLook] = useState(asked.look || "");
  const [plan, setPlan] = useState(() => readStored(DRAFT_KEY));
  const [planEdited, setPlanEdited] = useState(() => Boolean(readStored(EDITED_KEY)));
  const [openShot, setOpenShot] = useState(null);
  const [redoNote, setRedoNote] = useState("");
  const [track, setTrack] = useState(sound.track || "auto");
  const [voiceId, setVoiceId] = useState(sound.voice || "");
  const [busy, setBusy] = useState(null); // "plan" | "render" | null
  // A plan or render request on its way; a second click must not start a second job.
  const [starting, setStarting] = useState(false);
  const startingRef = useRef(false);
  const [stopping, setStopping] = useState(false);
  const [progress, setProgress] = useState(null);
  const [error, setError] = useState("");
  const [problems, setProblems] = useState([]);
  const [runs, setRuns] = useState([]);
  const [selectedRun, setSelectedRun] = useState(null);
  const [runShape, setRunShape] = useState(null);
  const [confirm, setConfirm] = useState(null); // { kind: "open", run } | { kind: "clear" } | { kind: "replan", notes }
  const pollingRef = useRef(null);
  const stoppingRef = useRef(false);
  const progressKeyRef = useRef(null);
  const fileRef = useRef(null);
  const shotsRef = useRef(null);
  // What the plan being written was asked for; it is kept on the plan, so a
  // finished video's plan can be opened later with its brief.
  const askedRef = useRef(null);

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
      const data = res.data || {};
      setStatus(data);
      setStatusError("");
      // A remembered voice or track that is no longer here goes back to automatic.
      const tracks = data.tracks || [];
      const hasPack = tracks.some((x) => x.mood !== "own");
      setTrack((current) => {
        if (current === "none" || tracks.some((x) => x.id === current)) return current;
        return hasPack ? "auto" : "none";
      });
      // A saved voice is the exception: it stays chosen and is shown as unavailable, so
      // the person's own voice is never swapped for another one without them seeing it.
      const voices = [...(data.voices?.kokoro || []), ...(data.voices?.piper || [])];
      setVoiceId((current) => (current && !isSavedVoice(current) && !voices.includes(current) ? "" : current));
      return data;
    } catch (err) {
      setStatusError(err.message);
      return null;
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
    writeStored(EDITED_KEY, planEdited || null);
  }, [planEdited]);

  useEffect(() => {
    writeStored(BRIEF_KEY, { brief, facts, seconds, shapes, look });
  }, [brief, facts, seconds, shapes, look]);

  useEffect(() => {
    writeStored(SOUND_KEY, { voice: voiceId, track });
  }, [voiceId, track]);

  // The shot just opened is brought into view: Approve opens the first one that needs a fix.
  useEffect(() => {
    if (openShot == null) return;
    shotsRef.current?.querySelector(`[data-shot="${openShot}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [openShot]);

  const follow = useCallback(async (kind, jobId, progressKey) => {
    pollingRef.current = jobId;
    progressKeyRef.current = progressKey || null;
    stoppingRef.current = false;
    setStopping(false);
    setBusy(kind);
    const finish = () => {
      writeStored(PENDING_KEY, null);
      setBusy(null);
      setProgress(null);
      setStopping(false);
    };
    while (pollingRef.current === jobId) {
      let snapshot;
      try {
        const res = await getJob(jobId, POLL_WAIT_S);
        snapshot = res.data;
      } catch (err) {
        if (pollingRef.current !== jobId) return;
        finish();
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
        finish();
        const result = snapshot.result || {};
        if (!result.success) {
          if (!stoppingRef.current) setError(result.error || t("varkvid.failed"));
        } else if (kind === "plan") {
          const stored = askedRef.current || readStored(BRIEF_KEY) || {};
          // The banner and the names are the person's, not the planner's: a new plan keeps them.
          setPlan((before) => ({
            ...result.output,
            ...(before?.banner && { banner: before.banner }),
            ...(before?.say_as && { say_as: before.say_as }),
            asked: { brief: stored.brief || "", facts: stored.facts || "" },
          }));
          setPlanEdited(false);
          setProblems([]);
          setOpenShot(null);
          setRedoNote("");
        } else {
          if (result.output?.id) setSelectedRun(result.output.id);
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
    if (startingRef.current) return;
    startingRef.current = true;
    setStarting(true);
    setError("");
    try {
      // With a note, the planner is shown the plan as it is on the card and asked to change it.
      const previous = notes.trim() && plan?.shots ? plan : null;
      askedRef.current = { brief, facts };
      const res = await startPlan({ brief, seconds, shapes, look: look || null, facts, notes, previous });
      writeStored(PENDING_KEY, { kind: "plan", jobId: res.data.job_id });
      follow("plan", res.data.job_id);
    } catch (err) {
      setError(err.message);
    } finally {
      startingRef.current = false;
      setStarting(false);
    }
  };

  // What a render of the plan on the card sends, now or from the night shift.
  const renderRequest = () => ({
    plan,
    shapes,
    track,
    voice: voiceId || null,
    // "kokoro" is the Audio Foundry engine, which also speaks a saved voice.
    engine: voiceId
      ? (isSavedVoice(voiceId) || status?.voices?.kokoro?.includes(voiceId) ? "kokoro" : "piper")
      : "auto",
  });

  // The shots that cannot render as they are; the first is opened for fixing.
  const renderProblems = async () => {
    const check = await reviewPlan(plan, shapes);
    const found = check.data?.problems || [];
    setProblems(found);
    const first = found.find((p) => p.shot != null);
    if (first) setOpenShot(first.shot);
    return found;
  };

  // What a render needs and this machine lacks is installed from the press
  // that asked for the render, which then carries on: "melt" or "voice" while
  // one is being installed, and `resume` once the render should be tried again.
  const [installing, setInstalling] = useState(null);
  const [resume, setResume] = useState(false);
  const voiceDownload = useDownloadStatus("voice");
  const voiceInstall = useInstallThen({
    isReady: () => Boolean(status?.engines?.piper || status?.engines?.kokoro),
    reload: refreshStatus,
  });
  const installMelt = async (thenRender) => {
    setInstalling("melt");
    setError("");
    try {
      await installEditorTool("melt");
      const now = await refreshStatus();
      setInstalling(null);
      if (!now?.melt) setError(t("varkvid.install.meltStillMissing"));
      else if (thenRender) setResume(true);
    } catch (err) {
      setInstalling(null);
      // Network Access off: its own prompt offers to turn it on and install again.
      if (!offerNetworkAccess(err, () => installMelt(thenRender))) setError(err.videoEditorMessage || err.message);
    }
  };
  const installVoice = (thenRender, after) => {
    setInstalling("voice");
    setError("");
    const id = VOICE_DEFAULTS.voice;
    voiceInstall.start(
      { kind: "voice", key: id, name: t("varkvid.install.voiceName"), body: { model_type: "piper", model_id: id } },
      {
        then: () => {
          setInstalling(null);
          if (thenRender) setResume(true);
          after?.();
        },
        failed: (message) => {
          setInstalling(null);
          setError(message ? t("varkvid.install.voiceFailed", { error: message }) : t("varkvid.install.voiceNotReady"));
        },
      },
    );
  };

  // Listening to a voice or a shot before rendering. A machine with no voice
  // installs one from the press, then plays.
  const { hear, stateOf: hearState } = useHear(setError);
  const listen = (key, payload) => {
    if (installing) return;
    setError("");
    if (status && !status.engines?.kokoro && !status.engines?.piper) installVoice(false, () => hear(key, payload));
    else hear(key, payload);
  };
  // `speaker` is null for the narrator. The line is the first one that speaker
  // has in the plan, or a stock one before there is a plan.
  const hearVoiceOf = (speaker) => (id) => listen(`voice:${speaker || ""}:${id}`, {
    voice: id || (speaker ? voiceId : "") || null,
    narrations: (plan?.shots || []).map((shot) => shot.narration || ""),
    names: Object.keys(plan?.cast || {}),
    speaker,
    sample: t("varkvid.hear.sample"),
    say_as: plan?.say_as,
  });
  const hearShotNow = useRef(null);
  hearShotNow.current = (index) => listen(`shot:${index}`, {
    voice: voiceId || null, cast: plan?.cast || {}, narration: plan?.shots?.[index]?.narration || "", say_as: plan?.say_as,
  });
  const hearShot = useCallback((index) => hearShotNow.current(index), []);

  const beginRender = async () => {
    if (startingRef.current || installing) return;
    if (status && !status.melt) return installMelt(true);
    if (status && !status.engines?.kokoro && !status.engines?.piper) return installVoice(true);
    startingRef.current = true;
    setStarting(true);
    setError("");
    try {
      if ((await renderProblems()).length) return;
      const res = await startRender(renderRequest());
      writeStored(PENDING_KEY, { kind: "render", jobId: res.data.job_id, progressKey: res.data.progress_key });
      follow("render", res.data.job_id, res.data.progress_key);
    } catch (err) {
      setError(err.message);
    } finally {
      startingRef.current = false;
      setStarting(false);
    }
  };

  // After an install the render is started from a fresh draw, with the status just read.
  useEffect(() => {
    if (!resume || installing) return;
    setResume(false);
    beginRender();
  });

  const stop = useCallback(async () => {
    stoppingRef.current = true;
    setStopping(true);
    try {
      await stopRender(progressKeyRef.current);
    } catch (err) {
      setStopping(false);
      setError(err.message);
    }
  }, []);

  // The planner writes over the plan on the card, so a plan changed by hand is asked about first.
  const askPlan = (notes = "") => {
    if (planEdited && plan?.shots) setConfirm({ kind: "replan", notes });
    else beginPlan(notes);
  };

  const changeShot = useCallback((index, shot) => {
    setPlanEdited(true);
    setPlan((current) => ({ ...current, shots: current.shots.map((s, i) => (i === index ? shot : s)) }));
  }, []);

  const toggleShot = useCallback((index) => {
    setOpenShot((current) => (current === index ? null : index));
  }, []);

  // Review problems are by position too; they are cleared when shots move and found again on Approve.
  const moveShot = useCallback((index, step) => {
    const other = index + step;
    setPlanEdited(true);
    setProblems([]);
    setOpenShot((current) => (current === index ? other : current === other ? index : current));
    setPlan((current) => {
      const next = [...current.shots];
      const [shot] = next.splice(index, 1);
      next.splice(other, 0, shot);
      const where = (i) => (i === index ? other : i === other ? index : i);
      return { ...current, shots: next, notes: remapNotes(current.notes, where) };
    });
  }, []);

  const removeShot = useCallback((index) => {
    setPlanEdited(true);
    setProblems([]);
    setOpenShot((current) => (current == null || current === index ? null : current > index ? current - 1 : current));
    setPlan((current) => ({
      ...current,
      shots: current.shots.filter((_, i) => i !== index),
      notes: remapNotes(current.notes, (i) => (i === index ? null : i > index ? i - 1 : i)),
    }));
  }, []);

  const addShot = () => {
    // Before the closing shot, and open so its words can be typed straight away.
    const at = Math.max(1, plan.shots.length - 1);
    setPlanEdited(true);
    setProblems([]);
    setOpenShot(at);
    setPlan((current) => {
      const next = [...current.shots];
      next.splice(at, 0, { template: "statement", heading: "", narration: "" });
      return { ...current, shots: next, notes: remapNotes(current.notes, (i) => (i >= at ? i + 1 : i)) };
    });
  };

  // "Match the mood" hands the look back to the plan's mood.
  const changeLook = (value) => {
    setLook(value);
    setPlan((current) => (current ? { ...current, look: value || status?.mood_looks?.[current.mood] || current.look } : current));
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

  const openPlanOf = (run) => {
    const asked = run.plan.asked || {};
    setPlan(run.plan);
    setPlanSerial((n) => n + 1);
    setPlanEdited(false);
    setProblems([]);
    setOpenShot(null);
    const fromMood = status?.mood_looks?.[run.plan.mood];
    setLook(run.plan.look && run.plan.look !== fromMood ? run.plan.look : "");
    // A plan kept for review has no videos yet; it renders in the shapes it was asked for.
    const rendered = ["wide", "tall"].filter((name) => run.shapes[name]);
    const wanted = (asked.shapes || []).filter((name) => name === "wide" || name === "tall");
    setShapes(rendered.length ? rendered : wanted.length ? wanted : ["wide"]);
    if ((status?.lengths || []).includes(run.plan.seconds)) setSeconds(run.plan.seconds);
    if (asked.brief) {
      setBrief(asked.brief);
      setFacts(asked.facts || "");
      setShowFacts(Boolean(asked.facts));
    }
    if (asked.voice) setVoiceId(asked.voice);
    if (asked.track) setTrack(asked.track);
  };

  // A video package: its plan goes on the card, ready to approve; one that only
  // holds a prompt fills the Brief card.
  const [opening, setOpening] = useState(false);
  const [packageNote, setPackageNote] = useState("");
  // Counts plans put on the card whole, so fields that keep what was typed start over.
  const [planSerial, setPlanSerial] = useState(0);
  const packageRef = useRef(null);
  const showPackage = (opened) => {
    setPackageNote("");
    if (opened.plan) {
      openPlanOf({ plan: opened.plan, shapes: {} });
      setVoiceId(opened.voice || "");
      setTrack(opened.track || "auto");
      setProblems(opened.problems || []);
      refreshStatus();
      return;
    }
    const asked = opened.brief;
    setBrief(asked.brief);
    setFacts(asked.facts || "");
    setShowFacts(Boolean(asked.facts));
    setSeconds(asked.seconds);
    setShapes(asked.shapes);
    setLook(asked.look || "");
    if (asked.voice) setVoiceId(asked.voice);
    setPackageNote(t("varkvid.package.brief"));
  };
  const takePackage = async (file) => {
    if (!file || opening) return;
    setOpening(true);
    setError("");
    try {
      const opened = (await openPackage(file)).data;
      if (opened.plan && planEdited && plan?.shots) setConfirm({ kind: "package", opened });
      else showPackage(opened);
    } catch (err) {
      setError(err.message);
    } finally {
      setOpening(false);
    }
  };
  const packageDrop = useFileDropZone({ onFiles: (files) => takePackage(files[0]), enabled: !busy });
  const onSavePackage = async () => {
    setError("");
    try {
      const { blob, name } = await savePackage({ plan, shapes, voice: voiceId || null, track });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (err) {
      setError(err.message);
    }
  };
  const openPackageButton = (
    <>
      <input
        ref={packageRef}
        type="file"
        accept=".zip,application/zip"
        hidden
        data-testid="varkvid-package-file"
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          takePackage(file);
        }}
      />
      <Tooltip title={t("varkvid.package.openHelp")}>
        <span>
          <Button
            size="small"
            color="inherit"
            sx={{ ...plainButtonSx, opacity: 0.8, flexShrink: 0, whiteSpace: "nowrap" }}
            startIcon={opening ? <CircularProgress size={14} color="inherit" /> : <PackageIcon />}
            disabled={Boolean(busy) || opening}
            onClick={() => packageRef.current?.click()}
          >
            {opening ? t("varkvid.package.opening") : t("varkvid.package.open")}
          </Button>
        </span>
      </Tooltip>
    </>
  );

  // Once /status has answered (openPlanOf reads its looks and lengths), the run in the
  // address opens on the plan card, asking first when a plan changed by hand is there.
  useEffect(() => {
    if (!runParam || !status) return undefined;
    let alive = true;
    getRun(runParam)
      .then((res) => {
        if (!alive) return;
        if (planEdited && plan?.shots) setConfirm({ kind: "open", run: res.data });
        else openPlanOf(res.data);
      })
      .catch((err) => {
        if (alive) setError(err.status === 404 ? t("varkvid.runMissing") : err.message);
      })
      .finally(() => {
        if (!alive) return;
        setSearchParams((params) => {
          params.delete("run");
          return params;
        }, { replace: true });
      });
    return () => {
      alive = false;
    };
    // Opened once per link: later edits to the plan on the card do not re-open it.
  }, [runParam, status]);

  const onConfirm = () => {
    if (confirm?.kind === "open") openPlanOf(confirm.run);
    if (confirm?.kind === "package") showPackage(confirm.opened);
    if (confirm?.kind === "replan") beginPlan(confirm.notes);
    if (confirm?.kind === "clear") {
      setPlan(null);
      setPlanEdited(false);
      setProblems([]);
      setOpenShot(null);
      setRedoNote("");
    }
    setConfirm(null);
  };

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
  const voiceGroups = status?.voice_groups || [];
  const piperVoices = status?.voices?.piper || [];
  const tracks = status?.tracks || [];
  // "Match the mood" needs an installed pack; without one the choice reads as no music.
  const trackShown = track === "none" || track === "auto" ? (tracks.some((x) => x.mood !== "own") ? track : "none") : tracks.some((x) => x.id === track) ? track : "none";
  const engines = [status?.engines?.kokoro && "Kokoro", status?.engines?.piper && "Piper"].filter(Boolean);
  const noVoice = Boolean(status) && engines.length === 0;
  const noMelt = Boolean(status) && !status.melt;
  const noModel = Boolean(status) && !status.model;
  const limits = status?.limits || {};
  const briefShort = brief.trim().length < (limits.brief_min ?? MIN_BRIEF_CHARS);
  // "1,234 of 20,000 characters" near a field's limit, else "".
  const used = (text, limit) =>
    limit && text.length >= limit * COUNT_FROM
      ? t("varkvid.brief.count", { used: text.length.toLocaleString(), limit: limit.toLocaleString() })
      : "";
  const briefCount = used(brief, limits.brief);
  const factsCount = used(facts, limits.facts);
  const noteCount = used(redoNote, limits.notes);
  const hasPlan = Boolean(plan?.shots);
  const cannotPlan = noModel ? t("varkvid.why.noModel") : briefShort ? t("varkvid.why.brief") : "";
  // Approve installs what is missing first; this says so before the press.
  const cannotRender = noMelt ? t("varkvid.why.noMelt") : noVoice ? t("varkvid.why.noVoice") : "";
  const installNote = installing === "melt"
    ? t("varkvid.install.melt")
    : installing === "voice"
      ? t("varkvid.install.voice", { percent: voiceDownload?.is_downloading ? Math.round(voiceDownload.progress || 0) : 0 })
      : "";
  const lookName = (id) => t(`varkvid.looks.${id}`, { defaultValue: (status?.looks || []).find((l) => l.id === id)?.label || id });
  const voiceProps = {
    groups: voiceGroups,
    piper: piperVoices,
    saved: status?.saved_voices || [],
    piperLabel: t("varkvid.plan.piper"),
    savedLabel: t("varkvid.plan.myVoices"),
    savedGoneLabel: (clip) => t("varkvid.plan.savedVoiceUnavailable", { clip }),
  };

  let primary;
  if (busy === "render") {
    primary = (
      <Button variant="outlined" color="inherit" size="small" startIcon={<StopIcon />} disabled={stopping} onClick={stop} sx={primarySx}>
        {stopping ? t("varkvid.stopping") : t("varkvid.stopRender")}
      </Button>
    );
  } else if (busy === "plan") {
    primary = (
      <Button variant="contained" size="small" disabled startIcon={<CircularProgress size={14} color="inherit" />} sx={primarySx}>
        {t("varkvid.planningShort")}
      </Button>
    );
  } else if (hasPlan) {
    primary = (
      <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
        <Tooltip title={cannotRender}>
          <span>
            <Button
              variant="contained"
              size="small"
              startIcon={installing ? <CircularProgress size={14} color="inherit" /> : <PlayIcon />}
              disabled={starting || Boolean(installing)}
              onClick={beginRender}
              sx={primarySx}
            >
              {installing ? t("varkvid.install.short") : t("varkvid.plan.approve")}
            </Button>
          </span>
        </Tooltip>
        <ScheduleRequestButton
          disabled={Boolean(cannotRender)}
          tooltip={noMelt ? t("varkvid.needsMelt") : noVoice ? t("varkvid.needsVoice") : ""}
          job={async () => {
            if (!plan?.shots) return t("varkvid.schedule.noPlan");
            try {
              const found = await renderProblems();
              if (found.length) return t("varkvid.plan.problems", { count: found.length });
            } catch (err) {
              return err.message;
            }
            return {
              type: "varkvid",
              variant: "render",
              name: t("varkvid.schedule.name", { title: plan.title || brief.slice(0, 60) }),
              request: renderRequest(),
            };
          }}
        />
      </Stack>
    );
  } else {
    primary = (
      <Tooltip title={cannotPlan}>
        <span>
          <Button variant="contained" size="small" disabled={Boolean(cannotPlan) || starting} onClick={() => beginPlan()} sx={primarySx}>
            {t("varkvid.brief.plan")}
          </Button>
        </span>
      </Tooltip>
    );
  }

  const briefCard = (
    <Box sx={cardBodySx}>
      {packageNote && <Alert severity="info" sx={{ py: 0, flexShrink: 0 }} onClose={() => setPackageNote("")}>{packageNote}</Alert>}
      <TextField
        multiline
        sx={fillFieldSx}
        label={t("varkvid.brief.label")}
        placeholder={t("varkvid.brief.placeholder")}
        value={brief}
        onChange={(e) => setBrief(e.target.value)}
        slotProps={{ inputLabel: { shrink: true }, htmlInput: { maxLength: limits.brief } }}
      />
      {briefCount && (
        <Typography variant="caption" color="text.secondary" sx={{ flexShrink: 0, textAlign: "right", mt: -0.75 }}>
          {briefCount}
        </Typography>
      )}
      <Box sx={{ flexShrink: 0 }}>
        <Button
          size="small"
          sx={{ ...plainButtonSx, px: 0.5 }}
          onClick={() => setShowFacts((v) => !v)}
          endIcon={showFacts ? <ExpandLessIcon /> : <ExpandMoreIcon />}
        >
          {t("varkvid.brief.factsToggle")}
        </Button>
        <Collapse in={showFacts}>
          <TextField
            fullWidth
            multiline
            minRows={2}
            maxRows={5}
            size="small"
            sx={{ mt: 1 }}
            label={t("varkvid.brief.facts")}
            helperText={factsCount ? `${t("varkvid.brief.factsHelp")} ${factsCount}` : t("varkvid.brief.factsHelp")}
            value={facts}
            onChange={(e) => setFacts(e.target.value)}
            slotProps={{ htmlInput: { maxLength: limits.facts } }}
          />
        </Collapse>
      </Box>
      <Stack direction="row" spacing={1.25} useFlexGap sx={{ flexWrap: "wrap", alignItems: "center", flexShrink: 0 }}>
        <FormControl size="small" sx={{ minWidth: 124 }}>
          <InputLabel>{t("varkvid.brief.length")}</InputLabel>
          <Select label={t("varkvid.brief.length")} value={seconds} onChange={(e) => setSeconds(e.target.value)}>
            {(status?.lengths || [30, 60, 90, 120]).map((s) => (
              <MenuItem key={s} value={s}>{t(`varkvid.lengths.${s}`, { defaultValue: minutes(s) })}</MenuItem>
            ))}
          </Select>
        </FormControl>
        <ToggleButtonGroup
          size="small"
          value={shapes}
          onChange={(_e, value) => value.length && setShapes(value)}
          aria-label={t("varkvid.brief.shape")}
        >
          <ToggleButton value="wide" sx={plainButtonSx}>{t("varkvid.shapes.wide")}</ToggleButton>
          <ToggleButton value="tall" sx={plainButtonSx}>{t("varkvid.shapes.tall")}</ToggleButton>
        </ToggleButtonGroup>
        <FormControl size="small" sx={{ minWidth: 150, flex: "1 1 150px" }}>
          <InputLabel shrink>{t("varkvid.brief.look")}</InputLabel>
          <Select
            notched
            displayEmpty
            label={t("varkvid.brief.look")}
            value={look}
            onChange={(e) => changeLook(e.target.value)}
            renderValue={(value) => {
              if (value) return lookName(value);
              return hasPlan && plan.look ? t("varkvid.brief.lookAutoNow", { look: lookName(plan.look) }) : t("varkvid.brief.lookAuto");
            }}
          >
            <MenuItem value="">{t("varkvid.brief.lookAuto")}</MenuItem>
            {(status?.looks || []).map((l) => (
              <MenuItem key={l.id} value={l.id} sx={{ gap: 1.25, py: 0.75 }}>
                <Box
                  component="img"
                  src={styleSampleUrl(l.id)}
                  alt=""
                  loading="lazy"
                  sx={{ width: 96, height: 54, flexShrink: 0, borderRadius: 0.5, bgcolor: l.base, objectFit: "cover" }}
                />
                <Box sx={{ minWidth: 0 }}>
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>{lookName(l.id)}</Typography>
                  <Typography variant="caption" color="text.secondary" sx={{ display: "block", whiteSpace: "normal", maxWidth: 260 }}>
                    {t(`varkvid.lookBlurbs.${l.id}`, { defaultValue: l.blurb || "" })}
                  </Typography>
                </Box>
              </MenuItem>
            ))}
          </Select>
        </FormControl>
      </Stack>
      {busy === "plan" ? (
        <Box sx={{ flexShrink: 0 }}>
          <LinearProgress aria-label={t("varkvid.planning")} />
          <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("varkvid.planning")}</Typography>
        </Box>
      ) : hasPlan && (
        <Box sx={{ flexShrink: 0, display: "flex", justifyContent: "flex-end" }}>
          <Tooltip title={cannotPlan || t("varkvid.brief.newPlanHelp")}>
            <span>
              <Button size="small" variant="outlined" sx={{ ...plainButtonSx, whiteSpace: "nowrap" }} disabled={Boolean(busy) || starting || Boolean(cannotPlan)} onClick={() => askPlan()}>
                {t("varkvid.brief.newPlan")}
              </Button>
            </span>
          </Tooltip>
        </Box>
      )}
    </Box>
  );

  const soundCard = (
    <Box sx={{ ...cardBodySx, gap: 1.75, pt: 2 }}>
      <VoiceSelect
        {...voiceProps}
        label={t("varkvid.plan.voice")}
        emptyLabel={t("varkvid.plan.voiceAuto")}
        value={voiceId}
        onChange={setVoiceId}
        onHear={hearVoiceOf(null)}
        hearState={(id) => hearState(`voice::${id}`)}
        sx={{ flexShrink: 0 }}
      />
      {speakers.length > 0 && (
        <Stack spacing={1.25} sx={{ flexShrink: 0 }}>
          <Stack direction="row" spacing={1.25} useFlexGap sx={{ flexWrap: "wrap" }}>
            {speakers.map(([name, who]) => (
              <VoiceSelect
                key={name}
                {...voiceProps}
                label={t("varkvid.plan.speaker", { name })}
                emptyLabel={t("varkvid.plan.speakerNarrator")}
                value={who}
                onChange={(value) => setPlan({ ...plan, cast: { ...plan.cast, [name]: value } })}
                onHear={hearVoiceOf(name)}
                hearState={(id) => hearState(`voice:${name}:${id}`)}
                sx={{ flex: "1 1 180px" }}
              />
            ))}
          </Stack>
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {t("varkvid.plan.speakersHelp", { name: speakers[0][0] })}
          </Typography>
        </Stack>
      )}
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexShrink: 0 }}>
        <FormControl size="small" sx={{ flex: 1, minWidth: 0 }}>
          <InputLabel>{t("varkvid.plan.music")}</InputLabel>
          <Select label={t("varkvid.plan.music")} value={trackShown} onChange={(e) => setTrack(e.target.value)}>
            {tracks.some((x) => x.mood !== "own") && <MenuItem value="auto">{t("varkvid.plan.musicAuto")}</MenuItem>}
            <MenuItem value="none">{t("varkvid.plan.musicNone")}</MenuItem>
            {tracks.map((x) => <MenuItem key={x.id} value={x.id}>{x.title}</MenuItem>)}
          </Select>
        </FormControl>
        <input ref={fileRef} type="file" accept="audio/*" hidden onChange={onUpload} />
        <Button size="small" sx={{ ...plainButtonSx, flexShrink: 0 }} startIcon={<UploadIcon />} onClick={() => fileRef.current?.click()}>
          {t("varkvid.plan.addMusic")}
        </Button>
      </Stack>
      {status && tracks.length === 0 && (
        <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("varkvid.plan.musicEmpty")}</Typography>
      )}
    </Box>
  );

  const planCard = !hasPlan ? (
    <Box
      {...packageDrop.dropProps}
      sx={{ position: "relative", flex: 1, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 1 }}
    >
      <FileDropOverlay active={packageDrop.isDragActive} />
      <EmptyState icon={<PlanIcon />} title={t("varkvid.plan.emptyTitle")} description={t("varkvid.plan.emptyText")} />
      {openPackageButton}
    </Box>
  ) : (
    <Box {...packageDrop.dropProps} sx={{ ...cardBodySx, gap: 1, position: "relative" }}>
      <FileDropOverlay active={packageDrop.isDragActive} />
      {/* The buttons take a row of their own when the card is too narrow for both. */}
      <Stack direction="row" useFlexGap sx={{ alignItems: "center", flexShrink: 0, flexWrap: "wrap", columnGap: 1, justifyContent: "flex-end" }}>
        <Typography variant="caption" noWrap sx={{ color: "text.secondary", flex: "1 1 280px", minWidth: 0 }}>
          {t("varkvid.plan.shots", { count: plan.shots.length })}
          {" · "}
          {t("varkvid.plan.spoken", { time: minutes(plan.estimated_seconds || 0) })}
          {" · "}
          {plan.estimate
            ? t("varkvid.plan.renderTime", { time: minutes(plan.estimate.seconds), count: plan.estimate.from_renders })
            : t("varkvid.plan.renderUnmeasured")}
        </Typography>
        {openPackageButton}
        <Tooltip describeChild title={t("varkvid.package.saveHelp")}>
          <Button size="small" color="inherit" sx={{ ...plainButtonSx, opacity: 0.8, flexShrink: 0, whiteSpace: "nowrap" }} onClick={onSavePackage}>
            {t("varkvid.package.save")}
          </Button>
        </Tooltip>
        <Button size="small" color="inherit" sx={{ ...plainButtonSx, opacity: 0.7, flexShrink: 0 }} disabled={Boolean(busy)} onClick={() => setConfirm({ kind: "clear" })}>
          {t("varkvid.plan.clear")}
        </Button>
      </Stack>
      {problems.some((p) => p.shot != null) && (
        <Alert severity="error" sx={{ py: 0, flexShrink: 0 }}>
          {t("varkvid.plan.problems", { count: problems.filter((p) => p.shot != null).length })}
        </Alert>
      )}
      {problems.filter((p) => p.shot == null).map((p) => (
        <Alert key={p.code} severity="error" sx={{ py: 0, flexShrink: 0 }}>{t(`varkvid.problems.${p.code}`)}</Alert>
      ))}
      <Box ref={shotsRef} sx={{ flex: 1, minHeight: 0, overflowY: "auto", display: "flex", flexDirection: "column", gap: 1, pt: 0.75, pr: 0.5 }}>
        <TextField
          size="small"
          label={t("varkvid.plan.title")}
          value={plan.title || ""}
          onChange={(e) => {
            setPlanEdited(true);
            setPlan({ ...plan, title: e.target.value });
          }}
        />
        <TextField
          size="small"
          multiline
          maxRows={3}
          label={t("varkvid.plan.summary")}
          value={plan.summary || ""}
          onChange={(e) => {
            setPlanEdited(true);
            setPlan({ ...plan, summary: e.target.value });
          }}
        />
        <BannerAndNames
          key={planSerial}
          banner={plan.banner}
          sayAs={plan.say_as}
          onBanner={(banner) => {
            setPlanEdited(true);
            setProblems((found) => found.filter((p) => p.shot != null));
            setPlan((current) => ({ ...current, banner }));
          }}
          onSayAs={(names) => {
            setPlanEdited(true);
            setPlan((current) => ({ ...current, say_as: names }));
          }}
          t={t}
        />
        {planNotes.map((note, i) => (
          <Alert key={i} severity="warning" sx={{ py: 0, flexShrink: 0 }}>
            {t(`varkvid.notes.${note.code}`, { value: note.seconds ?? note.value, defaultValue: note.code })}
            {note.code === "planner_fallback" && plan.planner?.error_code && (
              <> {t(`varkvid.plannerErrors.${plan.planner.error_code}`, { model: plan.planner.model, defaultValue: "" })}</>
            )}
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
            banner={plan.banner}
            bothShapes={shapes.length > 1}
            notes={notesByShot[index] || NO_NOTES}
            problem={problems.find((p) => p.shot === index)}
            open={openShot === index}
            onToggle={toggleShot}
            onChange={changeShot}
            onMove={moveShot}
            onRemove={removeShot}
            onError={setError}
            onHear={hearShot}
            hearState={hearState(`shot:${index}`)}
            t={t}
          />
        ))}
        <Box sx={{ flexShrink: 0 }}>
          <Button size="small" sx={plainButtonSx} startIcon={<AddIcon />} onClick={addShot}>{t("varkvid.plan.addShot")}</Button>
        </Box>
      </Box>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexShrink: 0, pt: 0.5 }}>
        <TextField
          size="small"
          sx={{ flex: 1, minWidth: 0 }}
          label={t("varkvid.plan.redoNote")}
          value={redoNote}
          onChange={(e) => setRedoNote(e.target.value)}
          helperText={noteCount || undefined}
          slotProps={{ htmlInput: { maxLength: limits.notes } }}
        />
        <Tooltip title={cannotPlan}>
          <span>
            <Button
              sx={{ ...plainButtonSx, whiteSpace: "nowrap" }}
              startIcon={<ReplayIcon />}
              disabled={Boolean(busy) || starting || Boolean(cannotPlan)}
              onClick={() => askPlan(redoNote)}
            >
              {t(redoNote.trim() ? "varkvid.plan.change" : "varkvid.plan.redo")}
            </Button>
          </span>
        </Tooltip>
      </Stack>
    </Box>
  );

  const working = busy === "plan"
    ? t("varkvid.planningShort")
    : busy === "render"
      ? `${stageText(progress, t)}${progress?.share > 0 && progress.code !== "waiting" ? ` · ${Math.round(progress.share * 100)}%` : ""}`
      : t("layout.board.status.idle");

  return (
    <PageLayout title={t("varkvid.title")}>
      <PageStatus>
        {status && (
          <>
            <StatusChip
              label={t("varkvid.status.planner")}
              value={status.model || t("varkvid.status.noModel")}
              sub={status.model ? t("varkvid.status.plannerHelp") : t("varkvid.why.noModel")}
              tone={status.model ? "ok" : "error"}
              onClick={() => navigate("/settings")}
            />
            <StatusChip
              label={t("varkvid.status.voice")}
              value={engines.join(", ") || t("varkvid.status.noVoice")}
              sub={noVoice ? t("varkvid.needsVoice") : undefined}
              tone={noVoice ? "error" : "ok"}
            />
            {noMelt && <StatusChip label={t("varkvid.status.renderer")} value={t("varkvid.status.noMelt")} sub={t("varkvid.needsMelt")} tone="error" />}
          </>
        )}
        <StatusChip label={t("layout.board.status.queue")} value={working} tone={busy ? "warn" : "ok"} />
      </PageStatus>
      <PagePrimaryAction>{primary}</PagePrimaryAction>

      {(statusError || noMelt || noVoice || noModel || error) && (
        <Stack spacing={1} sx={{ mb: 1 }}>
          {statusError && <Alert severity="error">{statusError}</Alert>}
          {noModel && (
            <Alert severity="warning" action={<Button size="small" color="inherit" onClick={() => navigate("/settings")}>{t("varkvid.openSettings")}</Button>}>
              {t("varkvid.needsModel")}
            </Alert>
          )}
          {noMelt && (
            <Alert
              severity="warning"
              data-testid="varkvid-needs-melt"
              action={(
                <Button size="small" color="inherit" disabled={Boolean(installing)} onClick={() => installMelt(false)}>
                  {installing === "melt" ? <CircularProgress size={16} color="inherit" /> : t("varkvid.install.meltButton")}
                </Button>
              )}
            >
              {installing === "melt" ? installNote : t("varkvid.needsMelt")}
            </Alert>
          )}
          {noVoice && (
            <Alert
              severity="warning"
              data-testid="varkvid-needs-voice"
              action={(
                <Button size="small" color="inherit" disabled={Boolean(installing)} onClick={() => installVoice(false)}>
                  {installing === "voice" ? <CircularProgress size={16} color="inherit" /> : t("varkvid.install.voiceButton")}
                </Button>
              )}
            >
              {installing === "voice" ? installNote : t("varkvid.needsVoice")}
            </Alert>
          )}
          {error && <Alert severity="error" onClose={() => setError("")}>{error}</Alert>}
        </Stack>
      )}

      <CardWorkspace
        boardKey="varkvid"
        cards={[
          { id: "brief", title: t("varkvid.cards.brief"), layout: { x: 0, y: 0, w: 50, h: 48 }, body: briefCard },
          { id: "sound", title: t("varkvid.cards.sound"), layout: { x: 0, y: 48, w: 50, h: 30 }, body: soundCard },
          { id: "plan", title: t("varkvid.cards.plan"), layout: { x: 50, y: 0, w: 70, h: 78 }, body: planCard },
          {
            id: "videos",
            title: t("varkvid.cards.videos"),
            layout: { x: 120, y: 0, w: 55, h: 78 },
            body: (
              <VideosCard
                runs={runs}
                selectedId={selectedRun}
                shape={runShape}
                onSelect={setSelectedRun}
                onShape={setRunShape}
                rendering={busy === "render"}
                progress={progress}
                stopping={stopping}
                onStop={stop}
                canShotcut={Boolean(status?.shotcut)}
                onShotcut={onShotcut}
                onOpenPlan={(run) => (hasPlan ? setConfirm({ kind: "open", run }) : openPlanOf(run))}
                t={t}
              />
            ),
          },
        ]}
      />

      <ConfirmActionDialog
        open={Boolean(confirm)}
        onClose={() => setConfirm(null)}
        onConfirm={onConfirm}
        title={t(`varkvid.confirm.${confirm?.kind || "clear"}Title`)}
        description={t(`varkvid.confirm.${confirm?.kind || "clear"}Text`)}
        keeps={t("varkvid.confirm.keeps")}
        confirmLabel={t(CONFIRM_LABELS[confirm?.kind] || CONFIRM_LABELS.clear)}
      />
    </PageLayout>
  );
}
