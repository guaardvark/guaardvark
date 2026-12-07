// What the progress footer shows, built from both progress feeds:
// activeProcesses (job_progress: image batches, indexing, a clip's ComfyUI
// steps as video_render) and unifiedJobs (job:event: video batches, whose
// queued / GPU-wait / keyframe / post stages only arrive there). Model
// downloads come from useModelDownloadsStore through downloadEntries.

import { videoGenStageLabel } from "../videogen/stageLabels";
import { translate } from "../../i18n";

/** Friendly names for process types, in the interface's language. */
export const processTypeLabels = () => ({
  production: translate("layout.progressFooter.types.production"),
  lora_train: translate("layout.progressFooter.types.lora_train"),
  indexing: translate("layout.progressFooter.types.indexing"),
  image_generation: translate("layout.progressFooter.types.image_generation"),
  video_gen: translate("layout.progressFooter.types.video_gen"),
  video_render: translate("layout.progressFooter.types.video_render"),
  upscale: translate("layout.progressFooter.types.upscale"),
  model_download: translate("layout.progressFooter.types.model_download"),
  csv_processing: translate("layout.progressFooter.types.csv_processing"),
  file_generation: translate("layout.progressFooter.types.file_generation"),
  analysis: translate("layout.progressFooter.types.analysis"),
  upload: translate("layout.progressFooter.types.upload"),
  llm_processing: translate("layout.progressFooter.types.llm_processing"),
  web_scraping: translate("layout.progressFooter.types.web_scraping"),
  backup: translate("layout.progressFooter.types.backup"),
  training: translate("layout.progressFooter.types.training"),
  task_processing: translate("layout.progressFooter.types.task_processing"),
  voice_processing: translate("layout.progressFooter.types.voice_processing"),
  document_processing: translate("layout.progressFooter.types.document_processing"),
  wordpress_pull: translate("layout.progressFooter.types.wordpress_pull"),
  wordpress_push: translate("layout.progressFooter.types.wordpress_push"),
  wordpress_processing: translate("layout.progressFooter.types.wordpress_processing"),
  outreach: translate("layout.progressFooter.types.outreach"),
  code: translate("layout.progressFooter.types.code"),
  processing: translate("layout.progressFooter.types.processing"),
  unknown: translate("layout.progressFooter.types.unknown"),
});

// Chip prefixes for the generation kinds people queue side by side.
const chipLabels = () => ({
  image_generation: translate("layout.progressFooter.chips.image"),
  video_gen: translate("layout.progressFooter.chips.video"),
  video_render: translate("layout.progressFooter.chips.video"),
  upscale: translate("layout.progressFooter.chips.upscale"),
});

// Which running job leads when several run at once; waiting jobs always follow running ones.
const PRIORITY = [
  "production", "indexing", "video_gen", "video_render", "image_generation", "upscale", "model_download", "csv_processing",
  "file_generation", "analysis", "upload", "llm_processing", "web_scraping", "outreach", "backup",
  "training", "lora_train", "task_processing", "voice_processing", "document_processing",
  "wordpress_pull", "wordpress_push", "wordpress_processing", "code", "processing",
];

export const TERMINAL_PROCESS_STATUSES = new Set(["complete", "end", "error", "cancelled"]);
const ACTIVE_JOB_STATUSES = new Set(["pending", "running", "paused"]);
const CHIP_TEXT_MAX = 32;

/** The process type a job_progress entry carries, under either casing. */
export function processType(p) {
  return p?.processType || p?.process_type || "processing";
}

/** Friendly name for a process type. */
export function typeLabel(type) {
  return processTypeLabels()[type] || type;
}

function values(collection) {
  if (!collection) return [];
  if (typeof collection.values === "function" && !Array.isArray(collection)) {
    return Array.from(collection.values());
  }
  return Array.from(collection);
}

function clampPct(value) {
  return typeof value === "number" && Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : null;
}

function waitKind(reason, fallback) {
  if (!reason) return fallback;
  return /^waiting for the system/i.test(reason) ? "system" : "gpu";
}

// The idle plugin services a job waiting for RAM names ({id, name, rss_mb};
// backend/services/idle_services.py), offered for stopping in the job list.
function idleServicesOf(data, reason) {
  if (waitKind(reason, null) !== "system" || !Array.isArray(data?.idle_services)) return [];
  return data.idle_services.filter((s) => s && s.id);
}

/**
 * Active video batches: the job:event feed reconciled against the latest
 * /api/jobs/active seed, so a batch whose finishing event was missed drops out.
 * An event received after the seed was requested wins over the seed.
 * @param {Map<string, object>|Array<object>} unifiedJobs  job dicts (with _receivedAt)
 * @param {{fetchedAt: number, jobs: Array<object>}|null} seed
 * @returns {Array<object>} video_gen jobs whose status is pending, running or paused
 */
export function activeVideoJobs(unifiedJobs, seed) {
  const out = new Map();
  for (const job of values(unifiedJobs)) {
    if (job?.kind !== "video_gen") continue;
    if (seed && (job._receivedAt || 0) < seed.fetchedAt) continue;
    out.set(job.id, job);
  }
  for (const job of seed?.jobs || []) {
    if (job?.kind === "video_gen" && !out.has(job.id)) out.set(job.id, job);
  }
  return Array.from(out.values()).filter((j) => ACTIVE_JOB_STATUSES.has(j.status));
}

function videoJobEntry(job) {
  const md = job.metadata || {};
  const stage = md.stage || null;
  const reason = md.gpu_wait_reason || null;
  const waiting = Boolean(reason) || stage === "gpu_wait" || stage === "queued" || job.status === "pending";
  const done = (md.completed_videos || 0) + (md.failed_videos || 0);
  const total = md.total_videos || 0;
  let text = videoGenStageLabel(stage) || translate("layout.progressFooter.rendering");
  if (waiting) text = reason || (stage === "gpu_wait" ? translate("layout.progressFooter.waitingForGpu") : translate("layout.progressFooter.queued"));
  return {
    key: job.id,
    type: "video_gen",
    name: md.display_name || md.batch_id || job.native_id || "",
    waiting,
    waitKind: waiting ? waitKind(reason, stage === "gpu_wait" ? "gpu" : "queue") : null,
    idleServices: waiting ? idleServicesOf(md, reason) : [],
    text,
    progress: clampPct(job.progress),
    itemCount: total > 1 ? { current: done, total } : null,
    timestamp: job._receivedAt || 0,
    done,
    total,
  };
}

function processEntry(p) {
  const ad = p.additional_data || {};
  const reason = ad.gpu_wait_reason || null;
  const waiting = Boolean(reason) || p.status === "pending" || p.status === "queued";
  return {
    key: p.job_id,
    type: processType(p),
    name: "",
    waiting,
    waitKind: waiting ? waitKind(reason, "queue") : null,
    idleServices: waiting ? idleServicesOf(ad, reason) : [],
    text: p.message || translate("layout.progressFooter.processing"),
    progress: clampPct(p.progress) ?? 0,
    itemCount:
      ad.generated_count != null && ad.target_count != null
        ? { current: ad.generated_count, total: ad.target_count }
        : null,
    timestamp: p.timestamp || 0,
    // Opened by the backend only so GPU work is never invisible (footer_jobs.ensure).
    fallback: Boolean(ad.fallback),
  };
}

function rank(type) {
  const i = PRIORITY.indexOf(type);
  return i === -1 ? PRIORITY.length : i;
}

// Each uploaded file indexes under its own progress record, so a dropped
// folder lists one row per file. Two or more fold into one line that says how
// many are running and how many wait; a single indexing job is unchanged.
function foldIndexingEntries(entries) {
  const indexing = entries.filter((e) => e.type === "indexing");
  if (indexing.length <= 1) return entries;
  const rest = entries.filter((e) => e.type !== "indexing");
  const running = indexing.filter((e) => !e.waiting && (e.progress ?? 0) > 0);
  const lead = running.length
    ? running.reduce((best, e) => (e.timestamp > best.timestamp ? e : best))
    : null;
  const waitingCount = indexing.length - running.length;
  const folded = {
    key: "indexing-batch",
    type: "indexing",
    name: "",
    waiting: running.length === 0,
    waitKind: running.length === 0 ? "queue" : null,
    text: running.length
      ? translate("layout.progressFooter.indexingRunning", { text: lead.text, running: running.length, waiting: waitingCount })
      : translate("layout.progressFooter.documentsWaiting", { count: indexing.length }),
    progress: running.length ? lead.progress : 0,
    itemCount: null,
    timestamp: indexing.reduce((max, e) => Math.max(max, e.timestamp || 0), 0),
  };
  return [...rest, folded];
}

// Footer types that name the same kind of work: a video batch reports as video_gen,
// its GPU claim's fallback as video_render.
const WORK_KINDS = { video_gen: "video", video_render: "video" };
const workKind = (type) => WORK_KINDS[type] || type;

const sizeText = (value, unit) =>
  `${(Number(value) || 0).toFixed(unit === "MB" ? 0 : 1)} ${unit}`;

/**
 * One entry per model download in flight.
 * @param {Object<string, object|null>} statuses  useModelDownloadsStore statuses, by kind
 * @param {Object<string, string|null>} names     display names, by kind
 * @param {boolean} videoMirrored  another kind reports the video downloader's run
 * @param {(kind: string, status: object) => string|null} modelOf  the model a status names
 * @returns {Array<object>} footer entries of type model_download
 */
export function downloadEntries(statuses, names, videoMirrored, modelOf) {
  const entries = [];
  for (const [kind, st] of Object.entries(statuses || {})) {
    if (!st?.is_downloading) continue;
    if (kind === "video" && videoMirrored) continue;
    const name = names?.[kind] || modelOf?.(kind, st) || "";
    // Voice and upscaling report megabytes, the others gigabytes.
    const mb = st.total_mb != null || st.downloaded_mb != null;
    const done = mb ? sizeText(st.downloaded_mb, "MB") : sizeText(st.downloaded_gb, "GB");
    const total = mb ? sizeText(st.total_mb, "MB") : sizeText(st.total_gb, "GB");
    let text;
    if (st.status === "starting") text = translate("layout.progressFooter.downloadStarting", { name });
    else if (st.status === "installing") text = translate("layout.progressFooter.downloadInstalling", { name });
    else text = translate("layout.progressFooter.downloadProgress", { name, done, total });
    entries.push({
      key: `model-download-${kind}`,
      type: "model_download",
      name,
      waiting: false,
      waitKind: null,
      text,
      progress: clampPct(st.progress) ?? 0,
      itemCount: null,
      timestamp: (Number(st.updated_at) || 0) * 1000,
    });
  }
  return entries;
}

/**
 * One entry per job in flight, running ones first. A clip's video_render steps
 * fold into their batch, matched by batch_id or by the batch's current item.
 * Fallback entries (GPU work with no report of its own) show unless an entry of the same kind of work does.
 * @param {Iterable<object>} processes  activeProcesses values
 * @param {Array<object>} videoJobs     activeVideoJobs(...)
 * @param {Array<object>} [downloads]   downloadEntries(...)
 * @returns {Array<object>} {key, type, name, waiting, waitKind, text, progress, itemCount, timestamp}
 */
export function buildFooterEntries(processes, videoJobs, downloads = []) {
  const entries = [...downloads];
  const byBatch = new Map();
  const byItem = new Map();
  for (const job of videoJobs || []) {
    const entry = videoJobEntry(job);
    entries.push(entry);
    byBatch.set(job.metadata?.batch_id || job.native_id, entry);
    if (job.metadata?.current_item) byItem.set(job.metadata.current_item, entry);
  }
  for (const p of values(processes)) {
    if (!p || TERMINAL_PROCESS_STATUSES.has(p.status)) continue;
    const type = processType(p);
    if (type === "video_render") {
      const batch = byBatch.get(p.additional_data?.batch_id) || byItem.get(p.job_id);
      if (batch) {
        const step = clampPct(p.progress) ?? 0;
        batch.waiting = false;
        batch.waitKind = null;
        batch.text = p.message || batch.text;
        batch.progress = batch.total > 1 ? ((batch.done + step / 100) / batch.total) * 100 : step;
        batch.timestamp = Math.max(batch.timestamp, p.timestamp || 0);
        continue;
      }
    }
    entries.push(processEntry(p));
  }
  // A fallback entry stands in for GPU work that reports nothing else. While an
  // entry of the same kind of work shows (a video batch's own job beside the
  // fallback its GPU claim opened), it would be that work listed twice; beside
  // unrelated work it is the only sign of its job, so it stays.
  const reportedKinds = new Set(entries.filter((e) => !e.fallback).map((e) => workKind(e.type)));
  const shown = entries.filter((e) => !e.fallback || !reportedKinds.has(workKind(e.type)));
  return foldIndexingEntries(shown).sort(
    (a, b) => Number(a.waiting) - Number(b.waiting) || rank(a.type) - rank(b.type) || b.timestamp - a.timestamp,
  );
}

/** The footer's main line for an entry: the type label unless the message names it. */
export function statusLine(entry) {
  const label = typeLabel(entry.type);
  const lower = entry.text.toLowerCase();
  const named = lower.includes(entry.type.replace(/_/g, " ")) || lower.includes(label.toLowerCase());
  return named ? entry.text : translate("layout.progressFooter.labelled", { label, text: entry.text });
}

/** Compact text for a job that is not the bar's: "Video: denoising 12/30 · 40%", "Image: waiting for GPU". */
export function chipText(entry) {
  const label = chipLabels()[entry.type] || typeLabel(entry.type);
  if (entry.waiting) {
    if (entry.waitKind === "gpu") return translate("layout.progressFooter.chipWaitingGpu", { label });
    if (entry.waitKind === "system") return translate("layout.progressFooter.chipWaitingSystem", { label });
    return translate("layout.progressFooter.chipQueued", { label });
  }
  const text = entry.text.length > CHIP_TEXT_MAX ? `${entry.text.slice(0, CHIP_TEXT_MAX - 1).trimEnd()}…` : entry.text;
  return entry.progress != null
    ? translate("layout.progressFooter.chipProgress", { label, text, percent: Math.round(entry.progress) })
    : translate("layout.progressFooter.labelled", { label, text });
}

/**
 * Everything the footer renders while something is in flight, or null.
 * The bar and main line follow the first running job (else the first waiting one).
 */
export function footerView(entries) {
  if (!entries || entries.length === 0) return null;
  const [primary, ...others] = entries;
  return {
    primary,
    statusText: statusLine(primary),
    progress: primary.progress ?? 0,
    itemCount: primary.itemCount,
    chips: others.map((e) => ({ key: e.key, text: chipText(e), waiting: e.waiting })),
    entries,
  };
}
