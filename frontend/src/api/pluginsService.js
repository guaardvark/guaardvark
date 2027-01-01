// frontend/src/api/pluginsService.js
/**
 * Plugin management API service
 */

import { BASE_URL as API_BASE_URL, handleResponse } from "./apiClient";

const BASE_URL = `${API_BASE_URL}/plugins`;

/**
 * List all registered plugins
 */
export const listPlugins = async () => {
  const response = await fetch(BASE_URL, { method: "GET" });
  return handleResponse(response);
};

/**
 * Get detailed info about a specific plugin
 */
export const getPlugin = async (pluginId) => {
  const response = await fetch(`${BASE_URL}/${pluginId}`, { method: "GET" });
  return handleResponse(response);
};

/**
 * Get plugin health status
 */
export const getPluginHealth = async (pluginId) => {
  const response = await fetch(`${BASE_URL}/${pluginId}/health`, {
    method: "GET",
  });
  return handleResponse(response);
};

/**
 * The operation gate's refusal of a start, stop or restart (cooling down,
 * another plugin operation in progress, the GPU in use), or null.
 *
 * The API answers 409 with the gate's result in error.context, so a refusal
 * arrives as the Error handleResponse throws. A response body with data.gated
 * is read the same way.
 * Returns { message, cooldown } (cooldown in whole seconds, or null).
 */
export const pluginGateRefusal = (errOrResponse) => {
  const context = errOrResponse?.data?.error?.context;
  const gate = context?.gated ? context : errOrResponse?.data?.gated ? errOrResponse.data : null;
  if (!gate) return null;
  return {
    message: gate.error || errOrResponse?.message || "",
    cooldown: gate.cooldown_remaining > 0 ? Math.ceil(gate.cooldown_remaining) : null,
  };
};

/**
 * Start a plugin. A refusal, the gate's included, throws with the reason.
 */
export const startPlugin = async (pluginId) => {
  const response = await fetch(`${BASE_URL}/${pluginId}/start`, {
    method: "POST",
  });
  return handleResponse(response);
};

/**
 * Stop a plugin
 */
export const stopPlugin = async (pluginId) => {
  const response = await fetch(`${BASE_URL}/${pluginId}/stop`, {
    method: "POST",
  });
  return handleResponse(response);
};

/**
 * Restart a plugin
 */
export const restartPlugin = async (pluginId) => {
  const response = await fetch(`${BASE_URL}/${pluginId}/restart`, {
    method: "POST",
  });
  return handleResponse(response);
};

/**
 * Enable a plugin
 */
export const enablePlugin = async (pluginId) => {
  const response = await fetch(`${BASE_URL}/${pluginId}/enable`, {
    method: "POST",
  });
  return handleResponse(response);
};

/**
 * Disable a plugin
 */
export const disablePlugin = async (pluginId) => {
  const response = await fetch(`${BASE_URL}/${pluginId}/disable`, {
    method: "POST",
  });
  return handleResponse(response);
};

/**
 * Get plugin configuration
 */
export const getPluginConfig = async (pluginId) => {
  const response = await fetch(`${BASE_URL}/${pluginId}/config`, {
    method: "GET",
  });
  return handleResponse(response);
};

/**
 * Update plugin configuration
 */
export const updatePluginConfig = async (pluginId, config) => {
  const response = await fetch(`${BASE_URL}/${pluginId}/config`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(config),
  });
  return handleResponse(response);
};

/**
 * Refresh plugin registry
 */
export const refreshPlugins = async () => {
  const response = await fetch(`${BASE_URL}/refresh`, {
    method: "POST",
  });
  return handleResponse(response);
};

/**
 * Get plugin logs
 */
/** The plugin's declared Install step: {state, installed, downloads, exit_code, log_tail}. */
export const getPluginInstall = async (pluginId) => {
  const response = await fetch(`${BASE_URL}/${pluginId}/install`, { method: "GET" });
  return handleResponse(response);
};

/** Run the plugin's declared Install step in the background. */
export const startPluginInstall = async (pluginId) => {
  const response = await fetch(`${BASE_URL}/${pluginId}/install`, { method: "POST" });
  return handleResponse(response);
};

/** Which path the indexer embeds through (GPU Embedding plugin or its own), and why. */
export const getEmbeddingPath = async () => {
  const response = await fetch(`${API_BASE_URL}/model/embedding/path`, { method: "GET" });
  return handleResponse(response);
};

export const getPluginLogs = async (pluginId, lines = 100) => {
  const response = await fetch(`${BASE_URL}/${pluginId}/logs?lines=${lines}`, {
    method: "GET",
  });
  return handleResponse(response);
};

/**
 * Get live GPU stats (nvidia-smi)
 */
export const getLiveGpuStats = async () => {
  const response = await fetch(`${BASE_URL}/stats/gpu`, { method: "GET" });
  return handleResponse(response);
};

/**
 * Get status of all plugins
 */
export const getAllPluginStatus = async () => {
  const response = await fetch(`${BASE_URL}/status`, { method: "GET" });
  return handleResponse(response);
};

// --- Vision Pipeline camera ---

export const startVisionCamera = async (deviceIndex = 0) => {
  const response = await fetch(`${BASE_URL}/vision_pipeline/camera/start`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ device_index: deviceIndex }),
  });
  return handleResponse(response);
};

export const stopVisionCamera = async () => {
  const response = await fetch(`${BASE_URL}/vision_pipeline/camera/stop`, {
    method: "POST",
  });
  return handleResponse(response);
};

export const getVisionCameraStatus = async () => {
  const response = await fetch(`${BASE_URL}/vision_pipeline/camera/status`, {
    method: "GET",
  });
  return handleResponse(response);
};

// --- ComfyUI update ---
// The backend wraps these as {success, message, data}; callers get `data`.

const unwrapData = (response) =>
  response && typeof response === "object" && "data" in response ? response.data : response;

/**
 * What an update would do: installed and target versions, package changes,
 * free disk, a kept older copy, and why it cannot run right now (`busy`).
 */
export const checkComfyUpdate = async () => {
  const response = await fetch(`${BASE_URL}/comfyui/update/check`, { method: "GET" });
  return unwrapData(await handleResponse(response));
};

/** Start the update. Resolves to the job status; throws with the reason when refused. */
export const startComfyUpdate = async () => {
  const response = await fetch(`${BASE_URL}/comfyui/update`, { method: "POST" });
  return unwrapData(await handleResponse(response));
};

/** Install ComfyUI on a machine that has none yet. Same contract as startComfyUpdate. */
export const installComfy = async () => {
  const response = await fetch(`${BASE_URL}/comfyui/install`, { method: "POST" });
  return unwrapData(await handleResponse(response));
};

/** The current or last update job: state, phase, percent, message, log tail. */
export const getComfyUpdateStatus = async () => {
  const response = await fetch(`${BASE_URL}/comfyui/update/status`, { method: "GET" });
  return unwrapData(await handleResponse(response));
};

/** Put the kept older copy of ComfyUI back. Same contract as startComfyUpdate. */
export const restoreComfyPrevious = async () => {
  const response = await fetch(`${BASE_URL}/comfyui/update/restore-previous`, { method: "POST" });
  return unwrapData(await handleResponse(response));
};

/** After a crash mid-update, put the old copy of ComfyUI back. Same contract as startComfyUpdate. */
export const repairComfyUpdate = async () => {
  const response = await fetch(`${BASE_URL}/comfyui/update/repair`, { method: "POST" });
  return unwrapData(await handleResponse(response));
};

// --- ComfyUI is not installed ---
// A render asked for on a machine without ComfyUI is refused before anything
// is queued (backend comfyui_update_service.not_installed) with the code below:
// under error.code in the standard error body, error_code in the older flat
// one, and in a failure record (error.details.failure.code). ComfyInstallOffer
// (components/plugins/ComfyUpdate.jsx, mounted once in App) answers
// COMFY_INSTALL_OFFER_EVENT with the install and repeats the request.

export const COMFY_NOT_INSTALLED_CODE = "COMFYUI_NOT_INSTALLED";
export const COMFY_INSTALL_OFFER_EVENT = "guaardvark:comfyui-install-offer";

const isObject = (value) => Boolean(value) && typeof value === "object";

/**
 * The refusal `source` carries (an Error from handleResponse or axios, or a
 * response body) as {message, installable}, or null when it is not one.
 */
export function comfyNotInstalledOf(source) {
  if (!isObject(source)) return null;
  const bodies = [source, source.data, source.response?.data].filter(isObject);
  for (const body of bodies) {
    const nested = isObject(body.error) ? body.error : null;
    const failure = [nested?.details?.failure, body.details?.failure, body.failure].find(isObject);
    const coded =
      nested?.code === COMFY_NOT_INSTALLED_CODE ||
      body.error_code === COMFY_NOT_INSTALLED_CODE ||
      failure?.code === COMFY_NOT_INSTALLED_CODE;
    if (coded) {
      const message = [nested?.message, body.error, body.message, failure?.message, source.message].find(
        (text) => typeof text === "string" && text,
      );
      const installable = [body.installable, failure?.installable, nested?.details?.installable].find(
        (flag) => typeof flag === "boolean",
      );
      return { message: message || "", installable: installable !== false };
    }
  }
  return null;
}

/**
 * When `source` says ComfyUI is not installed: offer the install, run `retry`
 * once ComfyUI is installed and started, and return true. Otherwise false.
 * `onDismiss` runs instead when the person closes the offer without a finished
 * install. Offers made while one is open join it: one install answers them all.
 */
export function offerComfyInstall(source, retry, { onDismiss } = {}) {
  const refusal = comfyNotInstalledOf(source);
  if (!refusal) return false;
  try {
    window.dispatchEvent(
      new CustomEvent(COMFY_INSTALL_OFFER_EVENT, { detail: { ...refusal, retry, onDismiss } }),
    );
  } catch {
    return false; // No window to show the offer in: the caller shows the sentence.
  }
  return true;
}

/**
 * Run `send` (a request that returns a promise). When it is refused because
 * ComfyUI is not installed, offer the install and resolve with the answer of
 * the same request sent again after it; a closed offer rejects with the
 * refusal. For a call whose caller only awaits it (a schedule save).
 */
export function withComfyInstallOffer(send) {
  return send().catch(
    (refused) =>
      new Promise((resolve, reject) => {
        const offered = offerComfyInstall(refused, () => send().then(resolve, reject), {
          onDismiss: () => reject(refused),
        });
        if (!offered) reject(refused);
      }),
  );
}

export default {
  listPlugins,
  getPlugin,
  getPluginHealth,
  startPlugin,
  stopPlugin,
  restartPlugin,
  enablePlugin,
  disablePlugin,
  getPluginConfig,
  updatePluginConfig,
  refreshPlugins,
  getPluginLogs,
  getLiveGpuStats,
  getAllPluginStatus,
  startVisionCamera,
  stopVisionCamera,
  getVisionCameraStatus,
  checkComfyUpdate,
  startComfyUpdate,
  getComfyUpdateStatus,
  restoreComfyPrevious,
  repairComfyUpdate,
};
