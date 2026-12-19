// frontend/src/components/jobs/JobsTable.jsx
//
// Every job in one table: what it is, where it stands, and the one thing done
// to it most (run or stop); the rest is in its menu. The night shift's jobs are
// dragged by their handle to change the order they run in.
import React, { useRef, useState } from "react";
import PropTypes from "prop-types";
import { Box, IconButton, LinearProgress, Table, TableBody, TableCell, TableRow, Tooltip, Typography } from "@mui/material";
import AssignmentOutlinedIcon from "@mui/icons-material/AssignmentOutlined";
import DragIndicatorIcon from "@mui/icons-material/DragIndicator";
import ImageOutlinedIcon from "@mui/icons-material/ImageOutlined";
import MoreVertIcon from "@mui/icons-material/MoreVert";
import MovieOutlinedIcon from "@mui/icons-material/MovieOutlined";
import MusicNoteOutlinedIcon from "@mui/icons-material/MusicNoteOutlined";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import StopIcon from "@mui/icons-material/Stop";
import StatusPill from "../settings/ui/StatusPill";
import { moveBefore } from "./jobRows";
import { WHEN } from "../../api/nightShiftService";
import { parseServerTime } from "../../utils/serverTime";
import { uiLocale, useUiTranslation } from "../../i18n";

const TONE = {
  queued: "info", running: "info", paused: "warn", completed: "ok", failed: "error", cancelled: "warn",
};

const ICON = {
  video: MovieOutlinedIcon, music_video: MovieOutlinedIcon, film_crew: MovieOutlinedIcon, varkvid: MovieOutlinedIcon,
  video_render: MovieOutlinedIcon, images: ImageOutlinedIcon, infographic: ImageOutlinedIcon,
  music: MusicNoteOutlinedIcon, audio: MusicNoteOutlinedIcon,
};

const shortTime = (value) => {
  const date = value instanceof Date ? value : value ? new Date(value) : null;
  return date && !Number.isNaN(date.getTime())
    ? date.toLocaleString(uiLocale(), { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
    : "";
};

const Picture = ({ row }) => {
  // A preview that is not there (a batch whose files were deleted) gives way to the kind's icon.
  const [broken, setBroken] = useState(null);
  const Icon = ICON[row.kind] || AssignmentOutlinedIcon;
  if (row.thumb && broken !== row.thumb) {
    return (
      <Box
        component="img"
        src={row.thumb}
        alt=""
        loading="lazy"
        onError={() => setBroken(row.thumb)}
        sx={{ width: 64, height: 40, objectFit: "cover", borderRadius: 0.75, flexShrink: 0, bgcolor: "action.hover" }}
      />
    );
  }
  return (
    <Box sx={{ width: 64, height: 40, borderRadius: 0.75, flexShrink: 0, bgcolor: "action.hover", color: "text.secondary", display: "flex", alignItems: "center", justifyContent: "center" }}>
      <Icon fontSize="small" />
    </Box>
  );
};

Picture.propTypes = { row: PropTypes.object.isRequired };

/**
 * @param {Array}    rows      jobRows, in the order to show them
 * @param {object}   night     scheduler row id -> its /api/night-shift/status row
 * @param {function} onOpen    (row) opens the job's settings
 * @param {function} onRun     (row) starts a waiting job
 * @param {function} onStop    (row) stops a job
 * @param {function} onMenu    (event, row) opens the row's menu
 * @param {function} onReorder (ids) saves the night's order; resolves when it is saved
 * @param {function} canStop   (row) whether the job can be stopped from here
 */
const JobsTable = ({ rows, night, onOpen, onRun, onStop, onMenu, onReorder, canStop }) => {
  const { t } = useUiTranslation();
  const [order, setOrder] = useState(null); // the night's ids while a drag is in progress or being saved
  const [dragId, setDragId] = useState(null);
  const rowRefs = useRef(new Map());
  const orderRef = useRef(null);

  const inLine = (row) => row.status === "waiting" && row.task?.schedule_type === WHEN.NIGHT_SHIFT && !row.task.cron_expression;
  const line = rows.filter(inLine).map((row) => row.task.id);
  const byTask = new Map(rows.filter(inLine).map((row) => [row.task.id, row]));
  const places = order || line;
  // The night's jobs take their places in the order being dragged; the other rows stay put.
  let next = 0;
  const shown = rows.map((row) => (inLine(row) ? byTask.get(places[next++]) || row : row));

  const startDrag = (event, id) => {
    if (event.button !== undefined && event.button !== 0) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture?.(event.pointerId);
    orderRef.current = line;
    setOrder(line);
    setDragId(id);
  };
  const drag = (event) => {
    if (dragId == null || !orderRef.current) return;
    const over = orderRef.current.find((id) => {
      const box = rowRefs.current.get(id)?.getBoundingClientRect();
      return box && event.clientY >= box.top && event.clientY < box.bottom;
    });
    if (over == null || over === dragId) return;
    orderRef.current = moveBefore(orderRef.current, dragId, over);
    setOrder(orderRef.current);
  };
  const endDrag = async () => {
    if (dragId == null) return;
    const ids = orderRef.current || [];
    setDragId(null);
    if (!ids.every((id, i) => line[i] === id)) await onReorder(ids);
    orderRef.current = null;
    setOrder(null);
  };
  // Arrow keys on the handle move a row for people not using a pointer.
  const nudge = (id, step) => {
    const to = line.indexOf(id) + step;
    if (to >= 0 && to < line.length) onReorder(moveBefore(line, id, line[to]));
  };

  const standing = (row) => {
    const { task } = row;
    if (row.status === "waiting") {
      const place = places.indexOf(task.id);
      if (inLine(row)) return { text: t("jobs.nightShift.placeInLine", { place: place + 1 }) };
      if (task.cron_expression) return { text: t("jobs.nightShift.when.repeats", { cron: task.cron_expression }) };
      if (task.schedule_type === WHEN.AT && task.due_date) {
        return { text: shortTime(parseServerTime(task.due_date, "utc")), late: Boolean(night?.[task.id]?.late) };
      }
      return { text: t("jobs.nightShift.when.held") };
    }
    const when = shortTime(row.time);
    if (row.status === "running") {
      return { pill: true, text: row.progress > 0 ? `${Math.round(row.progress)}%` : when };
    }
    return { pill: true, text: when };
  };

  return (
    <Table size="small" data-testid="jobs-table">
      <TableBody>
        {shown.map((row) => {
          const where = standing(row);
          const settings = [row.kindLabel, ...row.details].join(" · ");
          const taskId = row.task?.id;
          const movable = inLine(row);
          return (
            <TableRow
              key={row.id}
              hover
              ref={(el) => (movable && el ? rowRefs.current.set(taskId, el) : rowRefs.current.delete(taskId))}
              data-testid={`job-row-${row.id}`}
              onContextMenu={(e) => onMenu(e, row)}
              sx={movable && dragId === taskId ? { bgcolor: "action.selected" } : undefined}
            >
              <TableCell sx={{ width: 28, px: 0.5 }}>
                {movable && (
                  <Tooltip title={dragId == null ? t("jobs.nightShift.dragHelp") : ""} disableFocusListener>
                    <Box
                      role="button"
                      tabIndex={0}
                      aria-label={t("jobs.nightShift.dragLabel", { name: row.title })}
                      data-testid={`job-handle-${taskId}`}
                      onPointerDown={(e) => startDrag(e, taskId)}
                      onPointerMove={drag}
                      onPointerUp={endDrag}
                      onPointerCancel={endDrag}
                      onKeyDown={(e) => {
                        if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
                        e.preventDefault();
                        nudge(taskId, e.key === "ArrowUp" ? -1 : 1);
                      }}
                      sx={{ display: "flex", cursor: dragId === taskId ? "grabbing" : "grab", touchAction: "none", color: "text.secondary" }}
                    >
                      <DragIndicatorIcon fontSize="small" />
                    </Box>
                  </Tooltip>
                )}
              </TableCell>
              <TableCell sx={{ maxWidth: 0, width: "100%", py: 0.75 }}>
                <Box
                  role="button"
                  tabIndex={0}
                  data-testid={`job-open-${row.id}`}
                  onClick={() => onOpen(row)}
                  onKeyDown={(e) => {
                    if (e.key !== "Enter" && e.key !== " ") return;
                    e.preventDefault();
                    onOpen(row);
                  }}
                  sx={{ display: "flex", alignItems: "center", gap: 1.25, minWidth: 0, cursor: "pointer", "&:hover .job-title": { textDecoration: "underline" } }}
                >
                  <Picture row={row} />
                  <Box sx={{ minWidth: 0 }}>
                    <Typography className="job-title" variant="body2" noWrap title={row.title}>{row.title}</Typography>
                    <Typography variant="caption" noWrap title={row.status === "failed" && row.error ? row.error : settings} sx={{ display: "block", color: row.status === "failed" && row.error ? "error.main" : "text.secondary" }}>
                      {row.status === "failed" && row.error ? row.error : settings}
                    </Typography>
                  </Box>
                </Box>
                {row.status === "running" && (
                  <LinearProgress
                    variant={row.progress > 0 ? "determinate" : "indeterminate"}
                    value={Math.max(0, Math.min(100, row.progress || 0))}
                    sx={{ height: 3, borderRadius: 2, mt: 0.5 }}
                  />
                )}
              </TableCell>
              <TableCell sx={{ whiteSpace: "nowrap" }}>
                <Box sx={{ display: "flex", alignItems: "center", gap: 0.75 }}>
                  {where.pill && <StatusPill label={t(`jobs.rowStatus.${row.status}`)} tone={TONE[row.status]} />}
                  <Typography variant="caption">{where.text}</Typography>
                  {where.late && <StatusPill label={t("jobs.nightShift.late")} tone="warn" />}
                </Box>
              </TableCell>
              <TableCell align="right" sx={{ whiteSpace: "nowrap", px: 0.5 }}>
                {row.status === "waiting" && !row.task.cron_expression && (
                  <Tooltip title={t("jobs.nightShift.runNow")}>
                    <IconButton size="small" aria-label={t("jobs.nightShift.runNowNamed", { name: row.title })} data-testid={`job-run-${row.id}`} onClick={() => onRun(row)}>
                      <PlayArrowIcon fontSize="small" />
                    </IconButton>
                  </Tooltip>
                )}
                {canStop(row) && (
                  <Tooltip title={t("jobs.row.stop")}>
                    <IconButton size="small" aria-label={t("jobs.row.stopNamed", { name: row.title })} data-testid={`job-stop-${row.id}`} onClick={() => onStop(row)}>
                      <StopIcon fontSize="small" />
                    </IconButton>
                  </Tooltip>
                )}
                <IconButton size="small" aria-label={t("jobs.row.moreNamed", { name: row.title })} data-testid={`job-menu-${row.id}`} onClick={(e) => onMenu(e, row)}>
                  <MoreVertIcon fontSize="small" />
                </IconButton>
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
};

JobsTable.propTypes = {
  rows: PropTypes.arrayOf(PropTypes.object).isRequired,
  night: PropTypes.object,
  onOpen: PropTypes.func.isRequired,
  onRun: PropTypes.func.isRequired,
  onStop: PropTypes.func.isRequired,
  onMenu: PropTypes.func.isRequired,
  onReorder: PropTypes.func.isRequired,
  canStop: PropTypes.func.isRequired,
};

export default JobsTable;
