// frontend/src/components/images/EditRunsPanel.jsx
// The Image Edit page's runs (backend/services/image_edit_runs.py) in two
// lists: the queue, with the edits waiting or rendering and the ones that
// failed or were cancelled, and the previous edits that made a picture.

import React, { useState } from "react";
import {
  Box,
  Button,
  Chip,
  IconButton,
  LinearProgress,
  Paper,
  Stack,
  Tooltip,
  Typography,
} from "@mui/material";
import { Close as CloseIcon, Replay as ReplayIcon, Tune as TuneIcon } from "@mui/icons-material";
import ConfirmPopover from "../common/ConfirmPopover";
import { guardedMediaSrc } from "../../utils/assetGuard";

export const ACTIVE_RUN = ["queued", "running"];
const UNFINISHED = ["failed", "cancelled"];

/** What a run is called in a list: its prompt, else its mode. */
const runLabel = (run, t) => (run.request?.prompt || "").trim() || t(`imageEdit.modes.${run.mode}`);

const runState = (run, t) => {
  if (run.status === "queued") return t("imageEdit.queue.waiting", { position: run.position || 1 });
  if (run.status === "running") {
    if (run.cancel_requested) return t("imageEdit.queue.stopping");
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
  return (
    <Box sx={{ ...rowSx, ...(run.status === "running" ? { borderColor: "primary.main", bgcolor: "action.hover" } : {}) }}>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", minHeight: 30 }}>
        <Typography variant="body2" noWrap title={label} sx={{ flex: 1, minWidth: 0, fontSize: "0.8rem" }}>
          {label}
        </Typography>
        <Tooltip title={!active && run.error ? run.error : ""}>
          <Typography variant="caption" noWrap sx={{ maxWidth: "55%",
            color: run.status === "failed" ? "error.main" : run.status === "cancelled" ? "warning.main" : "text.secondary" }}>
            {runState(run, t)}
          </Typography>
        </Tooltip>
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
        <Tooltip title={active
          ? (run.status === "running" ? t("imageEdit.queue.stop") : t("imageEdit.queue.cancel"))
          : t("imageEdit.queue.dismiss")}>
          <span>
            <IconButton size="small" sx={{ p: 0.25 }} disabled={Boolean(run.cancel_requested) && active}
              aria-label={active ? t("imageEdit.queue.cancel") : t("imageEdit.queue.dismiss")}
              onClick={() => (active ? onCancel(run) : onDelete(run))}>
              <CloseIcon sx={iconSx} />
            </IconButton>
          </span>
        </Tooltip>
      </Stack>
      {run.status === "running" && (
        <LinearProgress sx={{ position: "absolute", left: 0, right: 0, bottom: 0, height: 2 }} />
      )}
    </Box>
  );
};

const HistoryRow = ({ run, selected, onSelect, onAdjust, onDelete, t }) => {
  const [confirmAt, setConfirmAt] = useState(null);
  const label = runLabel(run, t);
  const scene = run.result?.stage === "scene";
  const when = new Date((run.created || 0) * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  return (
    <Box
      role="button"
      tabIndex={0}
      onClick={() => onSelect(run)}
      onKeyDown={(e) => {
        if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) {
          e.preventDefault();
          onSelect(run);
        }
      }}
      sx={{ display: "flex", alignItems: "center", gap: 1.25, px: 0.75, py: 0.5, cursor: "pointer", borderRadius: 1,
        borderBottom: "1px solid", borderColor: "divider", bgcolor: selected ? "action.selected" : "transparent",
        "&:hover": { bgcolor: "action.hover" } }}
    >
      <Box component="img" src={guardedMediaSrc(run.result.image_url)} alt="" loading="lazy"
        sx={{ width: 56, height: 42, flexShrink: 0, objectFit: "cover", borderRadius: 1, bgcolor: "grey.900" }} />
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Typography variant="body2" noWrap title={label} sx={{ fontWeight: 600 }}>{label}</Typography>
        <Typography variant="caption" noWrap sx={{ color: "text.secondary", display: "block", fontSize: "0.7rem" }}>
          {t(`imageEdit.modes.${run.mode}`)} · {when}
        </Typography>
      </Box>
      {scene && <Chip size="small" label={t("imageEdit.history.scene")} sx={{ height: 18, fontSize: "0.6rem" }} />}
      <Tooltip title={t("imageEdit.history.adjust")}>
        <IconButton size="small" aria-label={t("imageEdit.history.adjust")}
          onClick={(e) => { e.stopPropagation(); onAdjust(run); }}>
          <ReplayIcon sx={{ fontSize: 18 }} />
        </IconButton>
      </Tooltip>
      <Tooltip title={t("imageEdit.history.delete")}>
        <IconButton size="small" aria-label={t("imageEdit.history.delete")} aria-haspopup="dialog"
          onClick={(e) => { e.stopPropagation(); setConfirmAt(e.currentTarget); }}
          onKeyDown={(e) => e.stopPropagation()}>
          <CloseIcon sx={{ fontSize: 18 }} />
        </IconButton>
      </Tooltip>
      <ConfirmPopover
        anchorEl={confirmAt}
        message={t("imageEdit.history.deleteConfirm")}
        confirmLabel={t("imageEdit.history.deleteAction")}
        onConfirm={() => onDelete(run)}
        onClose={() => setConfirmAt(null)}
      />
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
            <Button size="small" color="inherit" onClick={onClear} sx={{ textTransform: "none", py: 0 }}>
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

/** The edits that made a picture, newest first. */
export const EditHistory = ({ runs, selectedId, onSelect, onAdjust, onDelete, t }) => {
  const rows = runs.filter((r) => r.status === "done" && r.result?.image_url);
  if (!rows.length) return null;
  return (
    <Paper variant="outlined" sx={{ p: 2, mt: 2 }}>
      <Typography variant="subtitle2" sx={{ mb: 0.5 }}>{t("imageEdit.history.title")}</Typography>
      <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mb: 1 }}>
        {t("imageEdit.history.help")}
      </Typography>
      <Box sx={{ maxHeight: 420, overflowY: "auto" }}>
        {rows.map((run) => (
          <HistoryRow key={run.id} run={run} selected={run.id === selectedId} onSelect={onSelect}
            onAdjust={onAdjust} onDelete={onDelete} t={t} />
        ))}
      </Box>
    </Paper>
  );
};
