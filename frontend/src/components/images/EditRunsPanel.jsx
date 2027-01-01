// frontend/src/components/images/EditRunsPanel.jsx
// The Image Edit page's queue (backend/services/image_edit_runs.py): the edits
// waiting or rendering, and the ones that failed or were cancelled. Those that
// made a picture are MadeStrip's.

import React from "react";
import {
  Box,
  Button,
  Chip,
  IconButton,
  LinearProgress,
  Stack,
  Tooltip,
  Typography,
} from "@mui/material";
import { Close as CloseIcon, Replay as ReplayIcon, Tune as TuneIcon } from "@mui/icons-material";

export const ACTIVE_RUN = ["queued", "running"];
const UNFINISHED = ["failed", "cancelled"];

/** What a run is called in a list: its prompt, else the picture's own name, else its mode. */
export const runLabel = (run, t) => (run.request?.prompt || "").trim() || run.request?.name || t(`imageEdit.modes.${run.mode}`);

/** The upscaler finishes a picture it has started, whatever is pressed. */
const pastStopping = (run) => run.status === "running" && run.stage === "upscaling";

const runState = (run, t) => {
  if (run.status === "queued") return t("imageEdit.queue.waiting", { position: run.position || 1 });
  if (run.status === "running") {
    if (run.cancel_requested) return t(pastStopping(run) ? "imageEdit.queue.stoppingAfter" : "imageEdit.queue.stopping");
    if (run.stage === "installing" && run.progress != null) {
      return t("imageEdit.queue.stages.downloading", { percent: Math.round(run.progress) });
    }
    if (["starting", "installing", "upscaling"].includes(run.stage)) return t(`imageEdit.queue.stages.${run.stage}`);
    return run.note || t("imageEdit.job.running", { seconds: Math.round(run.elapsed_s || 0) });
  }
  return t(`imageEdit.queue.${run.status}`);
};

const rowSx = {
  position: "relative", overflow: "hidden", px: 0.75, border: "1px solid", borderColor: "divider", borderRadius: 1,
};
const iconSx = { fontSize: 16 };

const QueueRow = ({ run, onCancel, onRetry, onAdjust, onDelete, t }) => {
  const active = ACTIVE_RUN.includes(run.status);
  const label = runLabel(run, t);
  const endLabel = t(`imageEdit.queue.${pastStopping(run) ? "stopAfter" : run.status === "running" ? "stop" : active ? "cancel" : "dismiss"}`);
  // What a run under way is doing or waiting for is read in full, on a line of its own.
  const below = run.status === "running" && (run.note || run.stage || run.cancel_requested);
  const state = (
    <Typography variant="caption" noWrap={!below} sx={{ maxWidth: below ? "none" : "55%", lineHeight: below ? 1.3 : undefined, pb: below ? 0.5 : 0,
      display: below ? "block" : undefined,
      color: run.status === "failed" ? "error.main" : run.status === "cancelled" ? "warning.main" : "text.secondary" }}>
      {runState(run, t)}
    </Typography>
  );
  return (
    <Box sx={{ ...rowSx, ...(run.status === "running" ? { borderColor: "primary.main", bgcolor: "action.hover" } : {}) }}>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", minHeight: 30 }}>
        <Typography variant="body2" noWrap title={label} sx={{ flex: 1, minWidth: 0, fontSize: "0.8rem" }}>
          {label}
        </Typography>
        {!below && <Tooltip title={!active && run.error ? run.error : ""}>{state}</Tooltip>}
        {!active && (
          <>
            <Tooltip title={t("imageEdit.queue.retry")}>
              <IconButton size="small" sx={{ p: 0.25 }} aria-label={t("imageEdit.queue.retry")} onClick={() => onRetry(run)}>
                <ReplayIcon sx={iconSx} />
              </IconButton>
            </Tooltip>
            <Tooltip title={t("imageEdit.history.adjust")}>
              <IconButton size="small" sx={{ p: 0.25 }} aria-label={t("imageEdit.history.adjust")} onClick={() => onAdjust(run)}>
                <TuneIcon sx={iconSx} />
              </IconButton>
            </Tooltip>
          </>
        )}
        <Tooltip title={endLabel}>
          <span>
            <IconButton size="small" sx={{ p: 0.25 }} disabled={Boolean(run.cancel_requested) && active}
              aria-label={endLabel}
              onClick={() => (active ? onCancel(run) : onDelete(run))}>
              <CloseIcon sx={iconSx} />
            </IconButton>
          </span>
        </Tooltip>
      </Stack>
      {below && state}
      {run.status === "running" && (
        <LinearProgress sx={{ position: "absolute", left: 0, right: 0, bottom: 0, height: 2 }} />
      )}
    </Box>
  );
};

/** The queue: every run that has not made a picture (yet). Renders nothing when there is none. */
export const EditQueue = ({ runs, onCancel, onRetry, onAdjust, onDelete, onClear, t }) => {
  // Oldest first: the order they render in.
  const rows = runs.filter((r) => ACTIVE_RUN.includes(r.status) || UNFINISHED.includes(r.status)).reverse();
  if (!rows.length) return null;
  const active = rows.filter((r) => ACTIVE_RUN.includes(r.status)).length;
  return (
    <Box>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", justifyContent: "space-between", mb: 0.5 }}>
        <Typography variant="overline" sx={{ color: "text.secondary", lineHeight: 1.6 }}>
          {t("imageEdit.queue.title")}
        </Typography>
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          {rows.length > active && (
            <Button size="small" color="inherit" onClick={onClear} sx={{ textTransform: "none", letterSpacing: 0, whiteSpace: "nowrap", py: 0 }}>
              {t("imageEdit.queue.clear")}
            </Button>
          )}
          <Chip size="small" variant="outlined" color={active ? "primary" : "default"}
            label={t("imageEdit.queue.active", { count: active })} />
        </Stack>
      </Stack>
      <Stack spacing={0.5} sx={{ maxHeight: 200, overflowY: "auto", pr: 0.25 }}>
        {rows.map((run) => (
          <QueueRow key={run.id} run={run} onCancel={onCancel} onRetry={onRetry} onAdjust={onAdjust}
            onDelete={onDelete} t={t} />
        ))}
      </Stack>
    </Box>
  );
};
