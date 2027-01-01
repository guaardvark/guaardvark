// frontend/src/api/nightShiftService.js
//
// Client for /api/night-shift (backend/api/night_shift_api.py): jobs held for
// the night shift or for a time, their order, and the window they run in.
import { BASE_URL, handleResponse } from "./apiClient";
import { withComfyInstallOffer } from "./pluginsService";

// HOLD pauses one scheduled job: it stays in the list with no time until it
// is scheduled again or run now.
export const WHEN = { NIGHT_SHIFT: "night_shift", AT: "at", NOW: "now", HOLD: "hold" };

// Told to every listener after a job is scheduled, so the Jobs page, the
// footer count and the dashboard card re-read instead of waiting for a poll.
export const NIGHT_SHIFT_CHANGED_EVENT = "guaardvark:night-shift-changed";
const announce = () => {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(NIGHT_SHIFT_CHANGED_EVENT));
};

const call = async (path, method = "GET", body) => {
  const response = await fetch(`${BASE_URL}/night-shift${path}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const parsed = await handleResponse(response);
  if (parsed && typeof parsed === "object" && parsed.error) {
    throw new Error(parsed.error?.message || parsed.error);
  }
  return parsed?.data ?? parsed;
};

const changed = async (promise) => {
  const out = await promise;
  announce();
  return out;
};

// When a job runs, as the API takes it: { when } or { when: "at", at: ISO }.
const whenBody = ({ when, at }) => (when === WHEN.AT ? { when, at: new Date(at).toISOString() } : { when });

export const getNightShiftStatus = () => call("/status");

export const setNightShiftWindow = (start, end) => changed(call("/window", "PUT", { start, end }));

export const setNightShiftPaused = (paused) => changed(call("/pause", "POST", { paused }));

// Hold an existing job for the night shift or a time, or start a held one now.
export const scheduleJob = (taskId, choice) => changed(call(`/jobs/${taskId}/schedule`, "POST", whenBody(choice)));

export const setNightShiftOrder = (ids) => changed(call("/order", "POST", { ids }));

// Save a job to start later. `request` is the body its page would have sent
// now; `type` and `variant` name the start route and `path` fills the ids in
// it, such as the Cast member a training run is for
// (backend/services/job_handoff.py).
// A job whose render needs ComfyUI is refused on a machine without it
// (COMFYUI_NOT_INSTALLED): the install is offered where Schedule was pressed
// and the job is saved once ComfyUI is running.
export const createScheduledBatch = ({ type, variant, name, request, path }, choice) =>
  changed(
    withComfyInstallOffer(() => call("/jobs", "POST", { type, variant, name, request, path, ...whenBody(choice) })),
  );

// Save a new job from the Jobs page: a feature with its prompt and options, a
// chat tool call, or a feature page's own request. It starts now, waits for its
// time or is held, as `choice` says; a file it writes never replaces one that
// is already there.
export const createJob = (body, choice) =>
  changed(withComfyInstallOffer(() => call("/jobs", "POST", { ...body, new_file: true, ...whenBody(choice) })));

// Change a job that has not started: its name, or the request it will send.
// Refused with the reason when the request could not run, or once it started.
export const updateScheduledJob = (taskId, { name, request, variant }) =>
  changed(withComfyInstallOffer(() => call(`/jobs/${taskId}`, "PUT", { name, request, variant })));

// What can be scheduled: features that take one prompt, and the kinds their
// own pages schedule (backend/services/schedulable.py).
export const getScheduleKinds = async () => (await call("/kinds")).kinds || [];
