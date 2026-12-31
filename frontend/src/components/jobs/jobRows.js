// frontend/src/components/jobs/jobRows.js
//
// One list out of the two places jobs are kept: scheduler tasks (/api/tasks)
// and the records each feature keeps of its own work (/api/jobs). A scheduled
// job and the batch it started are the same work, so they make one row.
import { BASE_URL } from "../../api/apiClient";
import { parseServerTime } from "../../utils/serverTime";
import { jobKind, jobSummary, kindLabel, kindOfJob } from "./jobSummary";

const STATUS = {
  waiting: "waiting",
  pending: "queued", queued: "queued",
  "in-progress": "running", running: "running", processing: "running",
  paused: "paused",
  completed: "completed", complete: "completed",
  failed: "failed", error: "failed",
  cancelled: "cancelled", canceled: "cancelled",
};

/** One of waiting, queued, running, paused, completed, failed, cancelled. */
export const rowStatus = (status) => STATUS[String(status || "").toLowerCase()] || "queued";

export const GROUPS = {
  scheduled: ["waiting"],
  active: ["queued", "running", "paused"],
  completed: ["completed"],
  failed: ["failed", "cancelled"],
};

const inGroup = (row, group) => GROUPS[group].includes(row.status);

/** Whether a row belongs under a status filter; "all" takes every row. */
export const matchesStatus = (row, filter) => !GROUPS[filter] || inGroup(row, filter);

// What a hand-off follows -> the /api/jobs kind of the same work.
const FOLLOWED = {
  video_batch: "video_gen", image_batch: "image_batch", infographic: "image_batch", music: "audio",
  upscale: "upscale", film_crew: "production", cast_lora: "lora_train", model_training: "training",
  music_video: "music_video",
};

const handoffOf = (task) => {
  let config = task?.handler_config;
  if (typeof config === "string") {
    try {
      config = JSON.parse(config);
    } catch {
      return null;
    }
  }
  return config?.handoff?.batch_id ? config.handoff : null;
};

// Labels of render batches start with their kind, which the row already says.
export const PREFIX = /^(VideoGen( \[[^\]]*\])?|Images|Infographic|MusicVideo|Style analysis): /;

const PREVIEW = { video_gen: ["batch-video", "completed_videos"], image_batch: ["batch-image", "completed_images"] };

const thumbOf = (job) => {
  const [route, made] = PREVIEW[job.kind] || [];
  return route && job.metadata?.[made] > 0 ? `${BASE_URL}/${route}/preview/${encodeURIComponent(job.native_id)}` : null;
};

const timeOf = (value, zone) => parseServerTime(value, zone)?.getTime() || 0;

const taskRow = (task, t) => {
  const about = jobSummary(task, t);
  // A repeating job between two runs is pending until its next one.
  const status = task.cron_expression && task.status === "pending" ? "waiting" : rowStatus(task.status);
  return {
    id: `task:${task.id}`,
    task,
    job: null,
    status,
    kind: jobKind(task),
    kindLabel: kindLabel(about.kind, t),
    title: about.title || task.name || `#${task.id}`,
    text: about.text,
    details: about.details,
    thumb: about.thumb,
    progress: task.progress ?? null,
    error: task.error_message || null,
    // updated_at is UTC; the others are this machine's time.
    time: ["completed", "failed", "cancelled"].includes(status)
      ? timeOf(task.updated_at, "utc")
      : timeOf(task.last_run_at) || timeOf(task.created_at),
  };
};

const jobRow = (job, t) => {
  const kind = kindOfJob(job);
  const title = job.metadata?.display_name || String(job.label || job.id).replace(PREFIX, "");
  const model = job.metadata?.model || job.metadata?.base_model;
  return {
    id: job.id,
    task: null,
    job,
    status: job.status === "pending" ? "queued" : rowStatus(job.status),
    kind,
    kindLabel: kindLabel(kind, t),
    title,
    text: "",
    details: [model].filter(Boolean),
    thumb: thumbOf(job),
    progress: job.progress ?? null,
    error: job.error_message || null,
    time: timeOf(job.finished_at) || timeOf(job.started_at),
  };
};

const ended = (status) => GROUPS.completed.includes(status) || GROUPS.failed.includes(status);

/**
 * Every job as one row. A record a task follows is left out, unless the task
 * has ended and the work has not (a film waiting for its storyboards to be
 * approved). The render of a batch's clip is left out: its batch has a row.
 */
export const jobRows = (tasks, jobs, t) => {
  const followed = new Map();
  tasks.forEach((task) => {
    const ref = handoffOf(task);
    const kind = ref && FOLLOWED[ref.kind];
    if (kind) followed.set(`${kind}:${ref.batch_id}`, rowStatus(task.status));
  });
  const own = jobs.filter((job) => {
    if (job.kind === "video_render" && job.metadata?.batch_id) return false;
    const by = followed.get(`${job.kind}:${job.native_id}`);
    return !by || (ended(by) && !ended(rowStatus(job.status)));
  });
  return [...tasks.map((task) => taskRow(task, t)), ...own.map((job) => jobRow(job, t))];
};

// What is running, then what is waiting, then what ended.
const groupRank = (row) => (row.status === "running" ? 0 : inGroup(row, "active") ? 1 : row.status === "waiting" ? 2 : 3);

// Among waiting jobs: the night's line in its order, then set times, then held ones.
const waitRank = (row) => ({ night_shift: 0, at: 1 })[row.task?.schedule_type] ?? 2;

export const sortRows = (rows) =>
  [...rows].sort((a, b) => {
    const byGroup = groupRank(a) - groupRank(b);
    if (byGroup) return byGroup;
    if (a.status === "waiting") {
      const byWait = waitRank(a) - waitRank(b);
      if (byWait) return byWait;
      if (waitRank(a) === 0) return (a.task.queue_rank ?? Infinity) - (b.task.queue_rank ?? Infinity);
      if (waitRank(a) === 1) return timeOf(a.task.due_date, "utc") - timeOf(b.task.due_date, "utc");
    }
    return b.time - a.time;
  });

/** Moves `id` to where `overId` is. */
export const moveBefore = (ids, id, overId) => {
  if (id === overId) return ids;
  const from = ids.indexOf(id);
  const to = ids.indexOf(overId);
  if (from < 0 || to < 0) return ids;
  const next = ids.slice();
  next.splice(from, 1);
  next.splice(to, 0, id);
  return next;
};
