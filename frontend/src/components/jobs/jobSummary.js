// frontend/src/components/jobs/jobSummary.js
//
// What a job is, in the few words and one picture a card or a list row has
// room for: its kind, a title that tells it from its neighbours, the settings
// worth seeing at a glance, and the frame it starts from.
import { BASE_URL } from "../../api/apiClient";
import { frameUrl, isVideoJob, readVideoJob } from "./videoJob";
import { isImageJob, readImageJob } from "./imageJob";

const HANDOFF_KINDS = new Set([
  "infographic", "cast_lora", "model_training", "music_video", "music", "upscale", "swarm", "lesson_replay",
  "film_crew", "varkvid", "long_take", "tool_call",
]);

// Saved jobs of these types run on one prompt-in, text-out runner; the Text
// form (TaskActionModal) edits them all.
export const TEXT_JOB_TYPES = new Set([
  "content_generation", "bulk_content_generation", "data_analysis", "website_analysis", "custom",
]);

/** Whether a task is a Text, Code file or CSV file job, which TaskActionModal edits. */
export const isFormJob = (task) =>
  !task?.type || TEXT_JOB_TYPES.has(task.type) || ["code_generation", "file_generation", "csv_generation"].includes(task.type);

// A scheduled chat tool is filed under what it makes.
const TOOL_KEYS = {
  generate_csv: "jobs.kinds.csv", generate_bulk_csv: "jobs.kinds.csv", generate_file: "jobs.kinds.file",
  codegen: "jobs.kinds.code", generate_speech: "jobs.kinds.speech", web_search: "jobs.kinds.research",
  agent_task_execute: "jobs.kinds.agentTask", launch_swarm: "jobs.nightShift.kind.swarm",
  submit_improvement: "jobs.kinds.selfImprovement", generate_varkvid: "jobs.nightShift.kind.varkvid",
  generate_music_video: "jobs.nightShift.kind.music_video", generate_animation: "jobs.kinds.animation",
  long_take_step: "jobs.nightShift.kind.long_take",
};

const toolOf = (task) => {
  const config = task?.workflow_config_parsed;
  return (config && typeof config === "object" && config.request?.tool_name) || "";
};

/** The kind a job is filed under: the filter it answers to and its label. */
export const jobKind = (task) => {
  const type = task?.type || "";
  if (isVideoJob(task)) return "video";
  if (isImageJob(task)) return "images";
  if (type === "tool_call") return toolOf(task) || type;
  if (type.startsWith("social_outreach_")) return "outreach";
  if (type.startsWith("website_")) return "website";
  return type || "custom";
};

const TYPE_KEYS = {
  content_generation: "tasks.types.content_generation",
  file_generation: "tasks.types.file_generation",
  code_generation: "tasks.types.code_generation",
  bulk_content_generation: "tasks.types.bulk_content_generation",
  data_analysis: "tasks.types.data_analysis",
  website_analysis: "tasks.types.website_analysis",
  custom: "tasks.types.custom",
};

/** A kind's name. Kinds without an entry show their own name. */
export const kindLabel = (kind, t) => {
  if (!kind) return "";
  if (["video", "images", "outreach", "website"].includes(kind)) return t(`jobs.nightShift.kind.${kind}`);
  if (kind === "image_batch") return t("jobs.nightShift.kind.images");
  if (kind === "video_batch") return t("jobs.nightShift.kind.video");
  if (HANDOFF_KINDS.has(kind)) return t(`jobs.nightShift.kind.${kind}`);
  if (TOOL_KEYS[kind]) return t(TOOL_KEYS[kind]);
  if (JOB_KIND_KEYS[kind]) return t(JOB_KIND_KEYS[kind]);
  return TYPE_KEYS[kind] ? t(TYPE_KEYS[kind]) : kind.replace(/_/g, " ");
};

// Kinds of /api/jobs, under the names the same work has as a scheduled job.
const JOB_KIND_NAMES = {
  video_gen: "video", image_batch: "images", lora_train: "cast_lora", training: "model_training",
  production: "film_crew",
};
const JOB_KIND_KEYS = {
  audio: "jobs.kinds.audio", video_render: "jobs.kinds.render", video_analysis: "jobs.kinds.videoAnalysis",
  self_improvement: "jobs.kinds.selfImprovement", experiment: "jobs.kinds.experiment",
  connection_publish: "jobs.kinds.publish",
};

/** The kind an /api/jobs job is filed under. An infographic batch is an image batch with its own name. */
export const kindOfJob = (job) => {
  if (job?.kind === "image_batch" && job.metadata?.batch_kind === "infographic") return "infographic";
  if (job?.kind === "audio" && job.metadata?.intent === "music") return "music";
  return JOB_KIND_NAMES[job?.kind] || job?.kind || "custom";
};

const PREVIEW_ROUTE = { video_batch: "batch-video", image_batch: "batch-image", infographic: "batch-image" };

/**
 * A picture of what a started job has made so far: its batch's preview. Null
 * before it starts, and when the listing says the batch has no picture.
 */
export const outputThumb = (task) => {
  if (task?.has_output_preview === false) return null;
  let handler = task?.handler_config;
  if (typeof handler === "string") {
    try {
      handler = JSON.parse(handler);
    } catch {
      handler = null;
    }
  }
  const ref = handler?.handoff;
  const route = ref?.batch_id ? PREVIEW_ROUTE[ref.kind] : null;
  return route ? `${BASE_URL}/${route}/preview/${encodeURIComponent(ref.batch_id)}` : null;
};

// Names a job gets when nothing named it: the tool's own name.
const GENERIC_NAME = /^(generate (video|image)|tool|video batch|image batch)$/i;

const firstLine = (text) => String(text || "").split("\n").find((line) => line.trim())?.trim() || "";

const seconds = (job) => {
  if (job.seconds != null) return job.seconds;
  return job.frames && job.fps ? Math.round((job.frames / job.fps) * 10) / 10 : null;
};

/**
 * @returns {{kind: string, title: string, text: string, details: string[], thumb: string|null}}
 *   `text` is the prompt or description; `details` are short settings (model, shape, length).
 */
export const jobSummary = (task, t) => {
  const kind = jobKind(task);
  const name = String(task?.name || "").trim();
  if (kind === "video") {
    const job = readVideoJob(task);
    const prompt = firstLine(job.prompts[0]);
    const length = seconds(job);
    return {
      kind,
      title: !name || GENERIC_NAME.test(name) ? prompt || name : name,
      text: job.prompts.filter((p) => p.trim()).join(" · "),
      details: [
        job.model || null,
        job.aspect || job.size || null,
        length != null ? t("jobs.summary.seconds", { seconds: length }) : null,
        job.prompts.length > 1 ? t("jobs.summary.clips", { count: job.prompts.length }) : null,
      ].filter(Boolean),
      // The listing says when the first frame's file is gone; it is not requested then.
      thumb: outputThumb(task) || (task?.has_first_frame === false ? null : frameUrl(job.firstImages[0])),
    };
  }
  if (kind === "images") {
    const job = readImageJob(task);
    const prompt = firstLine(job.prompts[0]);
    return {
      kind,
      title: !name || GENERIC_NAME.test(name) ? prompt || name : name,
      text: job.prompts.filter((p) => p.trim()).join(" · "),
      details: [
        job.model && job.model !== "auto" ? job.model : null,
        job.width && job.height ? `${job.width} × ${job.height}` : null,
        job.prompts.length > 1 ? t("jobs.summary.pictures", { count: job.prompts.length }) : null,
      ].filter(Boolean),
      thumb: outputThumb(task),
    };
  }
  return {
    kind,
    title: name,
    text: String(task?.description || task?.prompt_text || "").trim(),
    details: [task?.project?.name || task?.project_info?.name, task?.client_name, task?.output_filename].filter(Boolean),
    thumb: outputThumb(task),
  };
};
