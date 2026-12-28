// The cut engine behind the Video Editor's Cut card (/api/cane): footage, an
// optional song and a style become a checked cut with a plan in sentences,
// then an MP4 and an editable Shotcut project. Arranging and rendering are
// jobs of a local service that the Plugins page starts and stops.
import axios from "axios";
import { networkAccessBlockOf } from "./networkAccess";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";
const BASE = `${API_BASE}/cane`;
const PLUGIN = "citizen_cane";

const data = (res) => res.data?.data ?? res.data;

/** What the backend said went wrong, as one sentence. */
export const cutError = (e) =>
  e?.response?.data?.error?.message || e?.response?.data?.message || e?.response?.data?.error || e?.message || String(e);

const isDown = (e) => e?.response?.status === 503 && e?.response?.data?.error?.code === "SERVICE_DOWN";

/** True when a request failed because the cut service is stopped. */
export const isCutServiceDown = (e) => isDown(e);

/** The styles a cut can be made in, or null when this install has no cut engine. */
export const listCutStyles = async () => {
  try {
    return data(await axios.get(`${BASE}/styles`)).styles || [];
  } catch (e) {
    if (e?.response?.status === 404) return null;
    throw e;
  }
};

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** The cut service's Install step: { installed, state, downloads, log_tail }. */
export const cutInstallStatus = async () => data(await axios.get(`${API_BASE}/plugins/${PLUGIN}/install`));

/** Thrown when the cut service's packages are not installed; `downloads` says what Install fetches. */
export class CutNotInstalled extends Error {
  constructor(downloads) {
    super("not installed");
    this.downloads = downloads || "";
  }
}

/** Run the Install step and wait for it to end; `onUpdate` sees each status on the way. */
export const installCutEngine = async (onUpdate) => {
  await axios.post(`${API_BASE}/plugins/${PLUGIN}/install`, {}).catch((e) => {
    // An install already under way is followed, not started twice. A 409 that
    // Network Access sent is a refusal, and goes back for the way through.
    if (e?.response?.status !== 409 || networkAccessBlockOf(e)) throw e;
  });
  for (;;) {
    const status = await cutInstallStatus();
    onUpdate?.(status);
    if (status.installed) return status;
    if (status.state !== "running" && status.state !== "installing") {
      throw new Error((status.log_tail || "").trim().split("\n").slice(-3).join(" ") || "The install did not finish.");
    }
    await pause(1500);
  }
};

/** Start the cut service; answers once it takes requests. */
export const startCutService = async () => {
  // Its packages are downloaded only by the Install step, which the person presses.
  const install = await cutInstallStatus().catch(() => null);
  if (install && !install.installed) throw new CutNotInstalled(install.downloads);
  // Asking for a cut is the person switching the service on; a plugin that is off is enabled first.
  await axios.post(`${API_BASE}/plugins/${PLUGIN}/enable`, {}).catch(() => {});
  let refusal = null;
  for (let attempt = 0; attempt < 40; attempt += 1) {
    try {
      await axios.get(`${BASE}/health`);
      return;
    } catch (e) {
      if (!isDown(e)) throw e;
    }
    try {
      await axios.post(`${API_BASE}/plugins/${PLUGIN}/start`, {});
    } catch (e) {
      // Starts are held back for a few seconds after another service started; the answer says how long.
      refusal = cutError(e);
      const wait = Number(e?.response?.data?.error?.context?.cooldown_remaining) || 0;
      if (wait > 0) await pause(Math.min(wait, 15) * 1000);
    }
    await pause(750);
  }
  throw new Error(refusal || "The cut service did not start. Look at it on the Plugins page.");
};

/** A new job. A stopped service is started first, once. `onStarting` is told when that happens. */
export const submitCutJob = async (body, onStarting) => {
  try {
    return data(await axios.post(`${BASE}/jobs`, body));
  } catch (e) {
    if (!isDown(e)) throw e;
    onStarting?.();
    await startCutService();
    return data(await axios.post(`${BASE}/jobs`, body));
  }
};

/** The job's record, held up to `waitS` seconds until its status or stage changes. */
export const getCutJob = async (id, waitS = 0) =>
  data(await axios.get(`${BASE}/jobs/${id}`, { params: waitS ? { wait_s: waitS } : undefined, timeout: (waitS + 30) * 1000 }));

export const cancelCutJob = async (id) => data(await axios.post(`${BASE}/jobs/${id}/cancel`, {}));

/** The address of a file a job wrote, from the full path in its result. */
export const cutFileUrl = (job, path) => {
  if (!job?.dir || !path || !path.startsWith(job.dir)) return null;
  const name = path.slice(job.dir.length).replace(/^\/+/, "");
  return `${BASE}/jobs/${job.id}/file/${name.split("/").map(encodeURIComponent).join("/")}`;
};

/** Open the job's Shotcut project; a stopped service is started first, since it holds the job's record. */
export const openCutInShotcut = async (id) => {
  const open = () => axios.post(`${BASE}/jobs/${id}/open-in-shotcut`, {});
  try {
    return data(await open());
  } catch (e) {
    if (!isDown(e)) throw e;
    await startCutService();
    return data(await open());
  }
};

/** Add the job's finished video to the library under `name`: { id, filename }. */
export const cutToLibrary = async (id, name) => data(await axios.post(`${BASE}/jobs/${id}/library`, { name }));

/** Where a library file plays from. */
export const libraryFileUrl = (id) => `${API_BASE}/files/document/${id}/download`;

const ENDED = ["done", "failed", "cancelled", "interrupted"];

/** Follow a job to its end; `onUpdate` sees each record on the way. `stillWanted()` false stops following. */
export const followCutJob = async (id, onUpdate, stillWanted = () => true) => {
  let job = await getCutJob(id);
  while (!ENDED.includes(job.status) && stillWanted()) {
    onUpdate?.(job);
    job = await getCutJob(id, 10);
  }
  onUpdate?.(job);
  return job;
};
