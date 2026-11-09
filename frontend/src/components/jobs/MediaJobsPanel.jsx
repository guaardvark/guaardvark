// Media jobs on the Jobs page: video batches, music videos, image batches,
// and an editor render while it is still running. Finished batches stay listed.
// Scheduler tasks stay on the cards. Indexing stays on Activity.

import React, { useCallback, useEffect, useState } from "react";
import PropTypes from "prop-types";
import {
  Alert,
  Box,
  LinearProgress,
  Paper,
  Snackbar,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from "@mui/material";
import CancelIcon from "@mui/icons-material/Cancel";
import PauseIcon from "@mui/icons-material/Pause";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import RefreshIcon from "@mui/icons-material/Refresh";
import ActionButton from "../settings/ui/ActionButton";
import ChoiceChips from "../settings/ui/ChoiceChips";
import ConfirmActionDialog from "../settings/ui/ConfirmActionDialog";
import StatusPill from "../settings/ui/StatusPill";
import {
  cancelJob,
  JOB_KINDS_FOR_MEDIA_PANEL,
  listJobs,
  pauseJob,
  resumeJob,
} from "../../api/jobsService";
import { formatUiError } from "../../utils/uiError";
import { translate, useUiTranslation } from "../../i18n";

const ACTIVE = ["pending", "running", "paused"];
const FINISHED = ["completed", "failed", "cancelled"];
// A shared limit is cut again after the kinds are merged, and the newest
// video batches filled all 100 rows of that cut, hiding the music video.
// Each kind is fetched on its own so one busy kind cannot crowd the others out.
const PER_KIND_LIMIT = 50;

const KIND_KEYS = {
  video_gen: "tasks.media.kinds.video",
  music_video: "tasks.media.kinds.musicVideo",
  video_render: "tasks.media.kinds.render",
  image_batch: "tasks.media.kinds.image",
};

const statusLabel = (status) =>
  ({
    pending: translate("jobs.status.pending"),
    running: translate("jobs.status.running"),
    paused: translate("jobs.status.paused"),
    completed: translate("jobs.status.completed"),
    failed: translate("jobs.status.failed"),
    cancelled: translate("jobs.status.cancelled"),
  })[status] ?? status;

const statusTone = (status) =>
  ({
    running: "info",
    pending: "info",
    paused: "warn",
    failed: "error",
    completed: "ok",
    cancelled: "warn",
  })[status] || "neutral";

const keepsKey = (kind) =>
  kind === "image_batch" ? "tasks.media.keeps.images" : "tasks.media.keeps.clips";

/**
 * Media jobs list with kind and state filters, pause/resume for video batches, and cancel.
 * @param {object} props
 * @param {boolean} [props.embedded] Inside a board card that already shows the title.
 * @param {function} [props.onJobsChange] Called with the loaded jobs after each load,
 *   so the page can count running media jobs without fetching them again.
 */
const MediaJobsPanel = ({ embedded = false, onJobsChange }) => {
  const { t } = useUiTranslation();
  const [jobs, setJobs] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [kindFilter, setKindFilter] = useState("all");
  const [stateFilter, setStateFilter] = useState("all");
  const [pendingConfirm, setPendingConfirm] = useState(null);
  const [feedback, setFeedback] = useState({ open: false, message: "", severity: "info" });

  const fetchJobs = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const kinds = JOB_KINDS_FOR_MEDIA_PANEL || [];
      const settled = await Promise.allSettled(
        kinds.map((kind) => listJobs({ kinds: [kind], limit: PER_KIND_LIMIT })),
      );
      const merged = [];
      const seen = new Set();
      let firstError = null;
      settled.forEach((result, index) => {
        if (result.status === "rejected") {
          firstError = firstError || result.reason;
          return;
        }
        const wanted = kinds[index];
        for (const job of result.value?.jobs || []) {
          if (job.kind !== wanted || seen.has(job.id)) continue;
          seen.add(job.id);
          merged.push(job);
        }
      });
      if (firstError && merged.length === 0) throw firstError;
      merged.sort((a, b) => {
        const rank = (job) => (ACTIVE.includes(job.status) ? 1 : 0);
        const byActive = rank(b) - rank(a);
        if (byActive !== 0) return byActive;
        const time = (job) => Date.parse(job.finished_at || job.started_at || "") || 0;
        return time(b) - time(a);
      });
      setJobs(merged);
    } catch (err) {
      setError(formatUiError(err.response?.data?.error) || err.message || t("tasks.media.loadFailed"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchJobs();
  }, [fetchJobs]);

  useEffect(() => {
    onJobsChange?.(jobs);
  }, [jobs, onJobsChange]);

  const hasActive = jobs.some((job) => ACTIVE.includes(job.status));
  useEffect(() => {
    if (!hasActive) return undefined;
    const interval = setInterval(fetchJobs, 10000);
    return () => clearInterval(interval);
  }, [hasActive, fetchJobs]);

  const visible = jobs.filter((job) => {
    if (kindFilter !== "all" && job.kind !== kindFilter) return false;
    if (stateFilter === "active") return ACTIVE.includes(job.status);
    if (stateFilter === "finished") return FINISHED.includes(job.status);
    return true;
  });

  const requestCancel = (job) => {
    setPendingConfirm({
      title: t("tasks.media.cancelTitle", { label: job.label || job.id }),
      description: t("tasks.media.cancelDescription"),
      keeps: t(keepsKey(job.kind)),
      confirmLabel: t("tasks.media.cancel"),
      run: () => cancelMediaJob(job.id),
    });
  };

  // Pause keeps the batch and its finished clips; a running batch stops after
  // the clip in progress. Resume sends it to the back of the queue.
  const pauseOrResume = async (job, paused) => {
    try {
      const res = await (paused ? pauseJob(job.id) : resumeJob(job.id));
      const ok = paused ? res?.paused : res?.resumed;
      setFeedback({
        open: true,
        message: ok
          ? t(paused ? (job.status === "running" ? "tasks.video.pausing" : "tasks.video.paused") : "tasks.video.resumed")
          : res?.reason || t("tasks.video.pauseRefused"),
        severity: ok ? "success" : "warning",
      });
      fetchJobs();
    } catch (err) {
      setFeedback({
        open: true,
        message: formatUiError(err.response?.data?.error) || err.message || t("tasks.video.pauseRefused"),
        severity: "error",
      });
    }
  };

  const cancelMediaJob = async (jobId) => {
    try {
      const res = await cancelJob(jobId);
      if (res?.cancelled) {
        setFeedback({ open: true, message: t("tasks.media.cancelled"), severity: "success" });
        fetchJobs();
      } else {
        setFeedback({
          open: true,
          message: res?.reason || t("tasks.media.cancelRefused"),
          severity: "warning",
        });
      }
    } catch (err) {
      setFeedback({
        open: true,
        message: formatUiError(err.response?.data?.error) || err.message || t("tasks.media.cancelFailed"),
        severity: "error",
      });
    }
  };

  const kindOptions = [
    { value: "all", label: t("tasks.media.kinds.all") },
    ...(JOB_KINDS_FOR_MEDIA_PANEL || []).map((kind) => ({
      value: kind,
      label: t(KIND_KEYS[kind] || kind),
    })),
  ];
  const stateOptions = ["all", "active", "finished"].map((value) => ({
    value,
    label: t(`tasks.media.state.${value}`),
  }));

  const Frame = embedded ? Box : Paper;
  const frameSx = embedded ? { p: 1.5 } : { p: 2, mb: 2, mt: 2, borderRadius: 2 };

  return (
    <Frame sx={frameSx}>
      <Snackbar
        open={feedback.open}
        autoHideDuration={4000}
        onClose={(_event, reason) => {
          if (reason === "clickaway") return;
          setFeedback((prev) => ({ ...prev, open: false }));
        }}
        anchorOrigin={{ vertical: "bottom", horizontal: "center" }}
      >
        <Alert
          severity={feedback.severity || "info"}
          variant="filled"
          onClose={() => setFeedback((prev) => ({ ...prev, open: false }))}
        >
          {feedback.message}
        </Alert>
      </Snackbar>

      <ConfirmActionDialog
        open={Boolean(pendingConfirm)}
        title={pendingConfirm?.title || ""}
        description={pendingConfirm?.description}
        keeps={pendingConfirm?.keeps}
        confirmLabel={pendingConfirm?.confirmLabel}
        onConfirm={() => {
          const run = pendingConfirm?.run;
          setPendingConfirm(null);
          run?.();
        }}
        onClose={() => setPendingConfirm(null)}
      />

      <Stack direction="row" sx={{ alignItems: "flex-start", justifyContent: "space-between", mb: 1.5, gap: 1, flexWrap: "wrap" }}>
        <Box sx={{ minWidth: 0 }}>
          {!embedded && (
            <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
              {t("tasks.media.title")}
            </Typography>
          )}
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {t("tasks.media.intro")}
          </Typography>
        </Box>
        <ActionButton startIcon={<RefreshIcon />} onClick={fetchJobs} tooltip={t("tasks.media.refresh")}>
          {t("tasks.media.refresh")}
        </ActionButton>
      </Stack>

      <Stack direction="row" sx={{ gap: 1, mb: 1.5, flexWrap: "wrap", alignItems: "center" }}>
        <Box data-native-contextmenu data-testid="media-kind-filter">
          <ChoiceChips
            ariaLabel={t("tasks.media.kind")}
            options={kindOptions}
            value={kindFilter}
            onChange={setKindFilter}
          />
        </Box>
        <Box data-native-contextmenu data-testid="media-status-filter">
          <ChoiceChips
            ariaLabel={t("tasks.media.state.label")}
            options={stateOptions}
            value={stateFilter}
            onChange={setStateFilter}
          />
        </Box>
      </Stack>

      {error && <Alert severity="error" sx={{ mb: 1.5 }}>{error}</Alert>}
      {loading && jobs.length === 0 && <LinearProgress sx={{ mb: 1 }} />}

      {visible.length === 0 && !(loading && jobs.length === 0) && !error ? (
        <Box>
          <Typography variant="body2" sx={{ color: "text.secondary" }}>
            {jobs.length === 0 ? t("tasks.media.empty") : t("tasks.media.emptyFiltered")}
          </Typography>
          {jobs.length > 0 && (
            <Box sx={{ mt: 1 }}>
              <ActionButton onClick={() => { setKindFilter("all"); setStateFilter("all"); }}>
                {t("tasks.media.showAll")}
              </ActionButton>
            </Box>
          )}
        </Box>
      ) : null}
      {visible.length > 0 && (
        <Box sx={{ overflowX: "auto" }}>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell sx={{ fontWeight: 600 }}>{t("tasks.media.kind")}</TableCell>
                <TableCell sx={{ fontWeight: 600 }}>{t("tasks.media.label")}</TableCell>
                <TableCell sx={{ fontWeight: 600 }}>{t("tasks.media.status")}</TableCell>
                <TableCell sx={{ fontWeight: 600, width: 180 }}>{t("tasks.media.progress")}</TableCell>
                <TableCell sx={{ fontWeight: 600, width: 120 }} align="right">{t("tasks.media.actions")}</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {visible.map((job) => (
                <TableRow key={job.id} hover>
                  <TableCell>{t(KIND_KEYS[job.kind] || job.kind)}</TableCell>
                  <TableCell>{job.label}</TableCell>
                  <TableCell>
                    <StatusPill label={statusLabel(job.status)} tone={statusTone(job.status)} />
                  </TableCell>
                  <TableCell>
                    {job.progress != null ? (
                      <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                        <Box sx={{ width: 80 }}>
                          <LinearProgress
                            variant="determinate"
                            value={Math.max(0, Math.min(100, job.progress))}
                            sx={{ height: 6, borderRadius: 3 }}
                          />
                        </Box>
                        <Typography variant="caption">{Math.round(job.progress)}%</Typography>
                      </Stack>
                    ) : (
                      <Typography variant="caption" sx={{ color: "text.secondary" }}>—</Typography>
                    )}
                  </TableCell>
                  <TableCell align="right" sx={{ whiteSpace: "nowrap" }}>
                    {job.metadata?.pausable && (
                      <ActionButton
                        startIcon={<PauseIcon />}
                        onClick={() => pauseOrResume(job, true)}
                        tooltip={t(job.status === "running" ? "tasks.video.pauseRunningHelp" : "tasks.video.pauseHelp")}
                        sx={{ mr: 1 }}
                        data-testid={`video-job-pause-${job.native_id}`}
                      >
                        {t("tasks.video.pause")}
                      </ActionButton>
                    )}
                    {job.metadata?.resumable && (
                      <ActionButton
                        startIcon={<PlayArrowIcon />}
                        onClick={() => pauseOrResume(job, false)}
                        tooltip={t(job.metadata?.pause_requested ? "tasks.video.keepGoingHelp" : "tasks.video.resumeHelp")}
                        sx={{ mr: 1 }}
                        data-testid={`video-job-resume-${job.native_id}`}
                      >
                        {t(job.metadata?.pause_requested ? "tasks.video.keepGoing" : "tasks.video.resume")}
                      </ActionButton>
                    )}
                    {job.cancellable && (
                      <ActionButton startIcon={<CancelIcon />} onClick={() => requestCancel(job)}>
                        {t("tasks.media.cancel")}
                      </ActionButton>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Box>
      )}
    </Frame>
  );
};

MediaJobsPanel.propTypes = {
  embedded: PropTypes.bool,
  onJobsChange: PropTypes.func,
};

export default MediaJobsPanel;
