import { BASE_URL, handleResponse } from "./apiClient";
import { translate } from "../i18n";

export const getVersion = async () => {
  try {
    const response = await fetch(`${BASE_URL}/system/version`);
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error fetching version:", err.message);
    return { error: err.message };
  }
};

export const clearPycache = async () => {
  const endpoint = `${BASE_URL}/meta/clear-pycache`;
  try {
    const response = await fetch(endpoint, { method: "POST" });
    const data = await handleResponse(response);
    if (typeof data === "object" && data !== null && data.error)
      throw new Error(data.error);
    return data;
  } catch (err) {
    console.error(
      "settingsService: Error clearing pycache folders:",
      err.message,
    );
    throw err;
  }
};

export const getProfile = async () => {
  const response = await fetch(`${BASE_URL}/settings/profile`);
  const body = await handleResponse(response);
  return body?.data ?? body;
};

export const setProfile = async (name) => {
  const response = await fetch(`${BASE_URL}/settings/profile`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  const data = await handleResponse(response);
  if (typeof data === "object" && data !== null && data.error) throw new Error(data.error);
  return data;
};

/**
 * Tools chat runs without asking: no approval card, no file card.
 * @returns {Promise<string[]>}
 */
export const getAlwaysApprovedTools = async () => {
  const response = await fetch(`${BASE_URL}/settings/chat_tools_always_approved`);
  const data = await handleResponse(response, { quiet: true });
  return data?.data?.tools || [];
};

/**
 * @param {{add?: string[], remove?: string[]}} change
 * @returns {Promise<string[]>} the stored list after the change
 */
export const updateAlwaysApprovedTools = async (change) => {
  const response = await fetch(`${BASE_URL}/settings/chat_tools_always_approved`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(change),
  });
  const data = await handleResponse(response);
  return data?.data?.tools || [];
};

/**
 * Whether a chat run that has read outside content (a web page, a file, the
 * clipboard, the screen, command output) asks before every later change.
 * @returns {Promise<boolean>}
 */
export const getAgentTaintApproval = async () => {
  const response = await fetch(`${BASE_URL}/settings/agent_taint_approval`);
  const data = await handleResponse(response, { quiet: true });
  return Boolean(data?.data?.agent_taint_approval);
};

/**
 * @param {boolean} enabled
 * @returns {Promise<boolean>} the stored value
 */
export const setAgentTaintApproval = async (enabled) => {
  const response = await fetch(`${BASE_URL}/settings/agent_taint_approval`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ agent_taint_approval: Boolean(enabled) }),
  });
  const data = await handleResponse(response);
  return Boolean(data?.data?.agent_taint_approval);
};

/**
 * How the start/stop scripts treat Ollama, as recorded in .env.
 * @returns {Promise<{keep_running: boolean, external: boolean, env_writable: boolean}>}
 */
export const getOllamaLifecycle = async () => {
  const response = await fetch(`${BASE_URL}/settings/ollama_lifecycle`);
  return await handleResponse(response);
};

/**
 * Persist the Ollama policy. Takes effect on the next stop/start; no restart needed.
 * @param {{keep_running?: boolean, external?: boolean}} body
 */
export const setOllamaLifecycle = async (body) => {
  const response = await fetch(`${BASE_URL}/settings/ollama_lifecycle`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await handleResponse(response);
  if (typeof data === "object" && data !== null && data.error) throw new Error(data.error);
  return data;
};

/**
 * The ComfyUI card's "I run ComfyUI myself" switch, as recorded in .env.
 * @returns {Promise<{external: boolean, env_writable: boolean}>}
 */
export const getComfyUILifecycle = async () => {
  const response = await fetch(`${BASE_URL}/settings/comfyui_lifecycle`);
  return await handleResponse(response);
};

/**
 * Persist the switch. The backend applies it at once; start.sh and stop.sh on their next run.
 * @param {{external: boolean}} body
 */
export const setComfyUILifecycle = async (body) => {
  const response = await fetch(`${BASE_URL}/settings/comfyui_lifecycle`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await handleResponse(response);
  if (typeof data === "object" && data !== null && data.error) throw new Error(data.error);
  return data;
};

export const getGenerationHistoryCounts = async () => {
  const endpoint = `${BASE_URL}/meta/generation-history`;
  try {
    const response = await fetch(endpoint);
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error fetching generation history counts:", err.message);
    return null;
  }
};

export const deleteGenerationHistory = async (include = []) => {
  const endpoint = `${BASE_URL}/meta/generation-history`;
  try {
    const response = await fetch(endpoint, {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ include }),
    });
    const data = await handleResponse(response);
    if (typeof data === "object" && data !== null && data.error)
      throw new Error(data.error);
    return data;
  } catch (err) {
    console.error("settingsService: Error deleting generation history:", err.message);
    throw err;
  }
};

export const getChatHistoryCounts = async () => {
  const endpoint = `${BASE_URL}/enhanced-chat/history/all`;
  try {
    const response = await fetch(endpoint);
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error fetching chat history counts:", err.message);
    return null;
  }
};

export const clearChatHistory = async (sessionId = "all") => {
  const endpoint = `${BASE_URL}/enhanced-chat/history/all`;
  try {
    const response = await fetch(endpoint, { method: "DELETE" });
    const data = await handleResponse(response);
    if (typeof data === "object" && data !== null && data.error)
      throw new Error(data.error);
    
    try {
      localStorage.removeItem("guaardvark_chat_session_id");

      // Clear per-project session keys
      const lsKeysToRemove = [];
      for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i);
        if (key && key.startsWith("guaardvark_chat_session_id_")) {
          lsKeysToRemove.push(key);
        }
      }
      lsKeysToRemove.forEach(key => localStorage.removeItem(key));

      const keysToRemove = [];
      for (let i = 0; i < sessionStorage.length; i++) {
        const key = sessionStorage.key(i);
        if (key && key.startsWith("session_logged_")) {
          keysToRemove.push(key);
        }
      }
      keysToRemove.forEach(key => sessionStorage.removeItem(key));
      
      console.log("DEBUG: Cleared frontend session storage after chat history clear");
      console.log("DEBUG: Removed session logging flags:", keysToRemove.length);
      
      window.dispatchEvent(new CustomEvent('chatHistoryCleared', {
        detail: { sessionId }
      }));
      
    } catch (storageError) {
      console.warn("Failed to clear session storage:", storageError);
    }
    
    return data;
  } catch (err) {
    console.error(
      `settingsService: Error clearing chat history for ${sessionId}:`,
      err.message,
    );
    throw err;
  }
};

export const resetIndexStorage = async () => {
  const endpoint = `${BASE_URL}/meta/reset-index`;
  try {
    const response = await fetch(endpoint, { method: "POST" });
    const data = await handleResponse(response);
    if (typeof data === "object" && data !== null && data.error)
      throw new Error(data.error);
    return data;
  } catch (err) {
    console.error(
      "settingsService: Error resetting index storage:",
      err.message,
    );
    throw err;
  }
};

export const purgeIndex = async (options = {}) => {
  const endpoint = `${BASE_URL}/meta/purge-index`;
  try {
    const response = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(options),
    });
    const data = await handleResponse(response);
    if (typeof data === "object" && data !== null && data.error)
      throw new Error(data.error);
    return data;
  } catch (err) {
    console.error("settingsService: Error purging index:", err.message);
    throw err;
  }
};

/** The search reranker: enabled, installed, size, and any install in progress. */
export const getRerankerStatus = async () => {
  const response = await fetch(`${BASE_URL}/meta/reranker`);
  return await handleResponse(response, { quiet: true });
};

/** Start downloading the reranker's weights (the only path that fetches them). */
export const installReranker = async () => {
  const response = await fetch(`${BASE_URL}/meta/reranker/install`, { method: "POST" });
  return await handleResponse(response);
};

/** The PDF layout models Docling reads: enabled, installed, size, and any install in progress. */
export const getDoclingModelsStatus = async () => {
  const response = await fetch(`${BASE_URL}/meta/docling`);
  return await handleResponse(response, { quiet: true });
};

/** Start downloading the PDF layout models (the only path that fetches them). */
export const installDoclingModels = async () => {
  const response = await fetch(`${BASE_URL}/meta/docling/install`, { method: "POST" });
  return await handleResponse(response);
};

/** The agent's browser build: installed or not, and any install in progress. */
export const getAgentBrowserStatus = async () => {
  const response = await fetch(`${BASE_URL}/agent-browser`);
  return await handleResponse(response, { quiet: true });
};

/** Start downloading the agent's browser (the only path that fetches it). */
export const installAgentBrowser = async () => {
  const response = await fetch(`${BASE_URL}/agent-browser/install`, { method: "POST" });
  return await handleResponse(response);
};

export const optimizeIndex = async () => {
  const endpoint = `${BASE_URL}/meta/optimize-index`;
  try {
    const response = await fetch(endpoint, { method: "POST" });
    const data = await handleResponse(response);
    if (typeof data === "object" && data !== null && data.error)
      throw new Error(data.error);
    return data;
  } catch (err) {
    console.error("settingsService: Error optimizing index:", err.message);
    throw err;
  }
};

export const pauseIndexing = async () => {
  const endpoint = `${BASE_URL}/index/pause`;
  try {
    const response = await fetch(endpoint, { method: "POST" });
    const data = await handleResponse(response);
    if (typeof data === "object" && data !== null && data.error)
      throw new Error(data.error);
    return data;
  } catch (err) {
    console.error("settingsService: Error pausing indexing:", err.message);
    throw err;
  }
};

export const resumeIndexing = async () => {
  const endpoint = `${BASE_URL}/index/resume`;
  try {
    const response = await fetch(endpoint, { method: "POST" });
    const data = await handleResponse(response);
    if (typeof data === "object" && data !== null && data.error)
      throw new Error(data.error);
    return data;
  } catch (err) {
    console.error("settingsService: Error resuming indexing:", err.message);
    throw err;
  }
};

export const getIndexingPaused = async () => {
  const endpoint = `${BASE_URL}/index/paused`;
  try {
    const response = await fetch(endpoint);
    const data = await handleResponse(response);
    return data?.paused === true;
  } catch (err) {
    console.error("settingsService: Error checking indexing paused state:", err.message);
    return false;
  }
};

export const resumePendingIndexing = async () => {
  const endpoint = `${BASE_URL}/index/resume-pending`;
  try {
    const response = await fetch(endpoint, { method: "POST" });
    const data = await handleResponse(response);
    if (typeof data === "object" && data !== null && data.error)
      throw new Error(data.error);
    return data;
  } catch (err) {
    console.error("settingsService: Error resuming pending indexing:", err.message);
    throw err;
  }
};

export const buildCorpusSummaries = async (options = {}) => {
  // RAPTOR: minutes of sustained GPU work, so the backend queues it and returns a
  // task id rather than holding the request open.
  const endpoint = `${BASE_URL}/index/build-corpus-summaries`;
  try {
    const response = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(options),
    });
    const data = await handleResponse(response);
    if (typeof data === "object" && data !== null && data.error)
      throw new Error(data.error);
    return data;
  } catch (err) {
    console.error("settingsService: Error queuing corpus summary build:", err.message);
    throw err;
  }
};

export const runSelfTest = async (options = {}) => {
  const endpoint = `${BASE_URL}/meta/selftest`;
  try {
    const requestBody = {
      mode: options.mode || "basic",
      include_legacy: options.include_legacy !== undefined ? options.include_legacy : true,
      ...options
    };
    
    const response = await fetch(endpoint, { 
      method: "POST",
      headers: {
        "Content-Type": "application/json"
      },
      body: JSON.stringify(requestBody)
    });
    const data = await handleResponse(response);
    if (typeof data === "object" && data !== null && data.error)
      throw new Error(data.error);
    return data;
  } catch (err) {
    console.error("settingsService: Error running self-test:", err.message);
    throw err;
  }
};

export const testLLM = async () => {
  try {
    const response = await fetch(`${BASE_URL}/meta/test-llm`, { method: "POST" });
    const data = await handleResponse(response);
    if (typeof data === "object" && data !== null && data.error)
      throw new Error(data.error);
    return data;
  } catch (err) {
    console.error("settingsService: Error testing LLM:", err.message);
    throw err;
  }
};

const diagnosticsCall = async (path, { method = "GET", body } = {}) => {
  const response = await fetch(`${BASE_URL}/meta/${path}`, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await handleResponse(response);
  if (typeof data === "object" && data !== null && data.error)
    throw new Error(data.error);
  return data?.run ?? null;
};

// Diagnostics and the test suite run in the background. Each call below
// returns the run's snapshot: its steps, the check or test in hand, counts
// and failures. Poll getDiagnosticRun(id) while `running` is true.
export const startSelfTest = (options = {}) =>
  diagnosticsCall("selftest/start", {
    method: "POST",
    body: { mode: options.mode || "basic", include_legacy: options.include_legacy ?? true },
  });

export const startTestSuite = (scope = "quick") =>
  diagnosticsCall("run-tests", { method: "POST", body: { scope } });

export const getDiagnosticRun = (runId) => diagnosticsCall(`runs/${encodeURIComponent(runId)}`);

/** The newest run of a kind ("diagnostics" or "tests"), or null. */
export const getLatestDiagnosticRun = (kind) =>
  diagnosticsCall(`runs/latest?kind=${encodeURIComponent(kind)}`);

export const cancelDiagnosticRun = (runId) =>
  diagnosticsCall(`runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" });

/**
 * Network Access (backend/utils/network_access.py snapshot()):
 * { mode: "off"|"local"|"internet", modes, web_search, model_code_network,
 *   trust_local_network, effective: {outbound, inbound, web_search,
 *   model_code_network, trust_local_network}, pinned, pinned_note,
 *   trust_local_network_manageable, trust_local_network_note }
 * The three switches are the stored values; `effective` is what applies under
 * the current mode. Throws on failure (error.status, error.data).
 */
export const getNetworkAccess = async () => {
  const response = await fetch(`${BASE_URL}/settings/network_access`, { cache: "no-store" });
  const body = await handleResponse(response, { quiet: true });
  return body?.data ?? body;
};

/**
 * Change any of { mode, web_search, model_code_network, trust_local_network }
 * and get the new snapshot back. Only this machine, or a browser signed in
 * with the API key, may change it: another device gets 403
 * (network_control_key_required, local_only or api_key_required). A pinned
 * mode, Trust local network that cannot be managed here, or web search while
 * the screen agent runs answer 409 with the reason as the message.
 */
export const updateNetworkAccess = async (changes) => {
  const response = await fetch(`${BASE_URL}/settings/network_access`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(changes),
  });
  const body = await handleResponse(response, { quiet: true });
  return body?.data ?? body;
};

export const getWebAccess = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/web_access`);
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error getting web access setting:",
      err.message,
    );
    return { error: err.message };
  }
};

export const setWebAccess = async (enabled) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/web_access`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ allow_web_search: !!enabled }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error setting web access:", err.message);
    return { error: err.message };
  }
};

export const getAdvancedDebug = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/advanced_debug`);
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error getting advanced debug setting:",
      err.message,
    );
    return { error: err.message };
  }
};

export const setAdvancedDebug = async (enabled) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/advanced_debug`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ advanced_debug: !!enabled }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error setting advanced debug:",
      err.message,
    );
    return { error: err.message };
  }
};

export const getVerbatimPrompts = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/verbatim_prompts`);
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error getting verbatim prompts setting:",
      err.message,
    );
    return { error: err.message };
  }
};

export const getImageKeepLoaded = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/image_keep_loaded`);
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error getting image keep-loaded setting:", err.message);
    return { error: err.message };
  }
};

export const setImageKeepLoaded = async (minutes) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/image_keep_loaded`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ minutes: Number(minutes) || 0 }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error setting image keep-loaded:", err.message);
    return { error: err.message };
  }
};

export const setVerbatimPrompts = async (enabled) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/verbatim_prompts`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: !!enabled }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error setting verbatim prompts:",
      err.message,
    );
    return { error: err.message };
  }
};

export const getChatImageModel = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/chat_image_model`);
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error getting chat image model:",
      err.message,
    );
    return { error: err.message };
  }
};

/** Stills / cast-train / max-quality registry (Ollama-picker style for media). */
export const getMediaModels = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/media_models`);
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error getting media models:", err.message);
    return { error: err.message };
  }
};

/**
 * @param {{ stills_model?: string, cast_train_base?: string, max_quality_model?: string }} patch
 */
export const setMediaModels = async (patch) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/media_models`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch || {}),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error setting media models:", err.message);
    return { error: err.message };
  }
};

export const setChatImageModel = async (model) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/chat_image_model`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model: model || "auto" }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error setting chat image model:",
      err.message,
    );
    return { error: err.message };
  }
};

export const getBehaviorLearning = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/behavior_learning`);
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error getting behavior learning setting:",
      err.message,
    );
    return { error: err.message };
  }
};

export const setBehaviorLearning = async (enabled) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/behavior_learning`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ behavior_learning_enabled: !!enabled }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error setting behavior learning:",
      err.message,
    );
    return { error: err.message };
  }
};

export const getModelCodeNetwork = async () => {
  try {
    return await handleResponse(await fetch(`${BASE_URL}/settings/model_code_network`));
  } catch (err) {
    return { error: err.message };
  }
};

export const setModelCodeNetwork = async (enabled) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/model_code_network`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model_code_network: !!enabled }),
    });
    return await handleResponse(response);
  } catch (err) {
    return { error: err.message };
  }
};

export const getPlanModeDefault = async () => {
  try {
    return await handleResponse(await fetch(`${BASE_URL}/settings/plan_mode_default`));
  } catch (err) {
    return { error: err.message };
  }
};

export const setPlanModeDefault = async (enabled) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/plan_mode_default`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan_mode_default: !!enabled }),
    });
    return await handleResponse(response);
  } catch (err) {
    return { error: err.message };
  }
};

export const getChatThinkingDefault = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/chat_thinking_default`);
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error getting chat thinking default:",
      err.message,
    );
    return { error: err.message };
  }
};

export const setChatThinkingDefault = async (enabled) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/chat_thinking_default`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chat_thinking_default: !!enabled }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error setting chat thinking default:",
      err.message,
    );
    return { error: err.message };
  }
};

export const getRulesEnabled = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/rules_enabled`);
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error getting rules_enabled setting:",
      err.message,
    );
    return { error: err.message };
  }
};

export const setRulesEnabled = async (enabled) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/rules_enabled`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rules_enabled: !!enabled }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error setting rules_enabled:",
      err.message,
    );
    return { error: err.message };
  }
};

export const purgeBehaviorLearning = async () => {
  try {
    const response = await fetch(`${BASE_URL}/rules/learned`, {
      method: "DELETE",
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error purging learned rules:", err.message);
    throw err;
  }
};

export const getBranding = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/branding`);
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error getting branding:", err.message);
    return { error: err.message };
  }
};

export const updateBranding = async (formData) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/branding`, {
      method: "POST",
      body: formData,
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error updating branding:", err.message);
    return { error: err.message };
  }
};

export const triggerReboot = async () => {
  try {
    const response = await fetch(`${BASE_URL}/reboot`, { method: "POST" });
    if (response.status === 202) {
      return { message: translate("messages.settings.rebootStarted") };
    }
    const data = await handleResponse(response);
    if (typeof data === "object" && data !== null && data.error)
      throw new Error(data.error);
    return data;
  } catch (err) {
    // Refused (this device needs the API key): nothing restarted, and the
    // caller shows the advice handleResponse put in the message.
    if (err.authRefused) throw err;
    console.warn(
      "settingsService: Error triggering reboot (might be expected if server restarted):",
      err.message,
    );
    return {
      warning: translate("messages.settings.rebootConnectionLost"),
      error: err.message,
    };
  }
};

export const getConfineToolPaths = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/confine_tool_paths`);
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error getting tool path limit:", err.message);
    return { error: err.message };
  }
};

export const setConfineToolPaths = async (enabled) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/confine_tool_paths`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confine_tool_paths: !!enabled }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error setting tool path limit:", err.message);
    return { error: err.message };
  }
};

// Job order (backend/services/job_arbiter.py): off keeps every queue's own order.
export const getJobPriority = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/job_priority`);
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error getting job order:", err.message);
    return { error: err.message };
  }
};

export const setJobPriority = async (enabled) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/job_priority`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ job_priority_enabled: !!enabled }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error setting job order:", err.message);
    return { error: err.message };
  }
};

// Job order as one of "fifo", "balanced", "interactive" (backend/utils/settings_utils.py).
export const setJobOrderMode = async (mode) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/job_priority`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ job_order_mode: mode }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error setting job order:", err.message);
    return { error: err.message };
  }
};

// Commercial-safe models (backend/services/model_license.py): off unless set.
export const getCommercialSafeModels = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/commercial_safe_models`);
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error getting commercial-safe models:", err.message);
    return { error: err.message };
  }
};

export const setCommercialSafeModels = async (enabled) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/commercial_safe_models`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ commercial_safe_models: !!enabled }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error setting commercial-safe models:", err.message);
    return { error: err.message };
  }
};

// "I meet these conditions" for one license, by the key a refusal or a model row
// names it with; revoke withdraws it. The server describes the license from its own
// records. Both answer with the switch and the list.
export const acknowledgeCommercialLicense = async (ack) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/commercial_safe_models/acknowledge`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: ack?.key }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error acknowledging a license:", err.message);
    return { error: err.message };
  }
};

export const revokeCommercialLicense = async (key) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/commercial_safe_models/revoke`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error withdrawing a license acknowledgement:", err.message);
    return { error: err.message };
  }
};

export const getLlmDebug = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/llm_debug`);
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error getting LLM debug setting:",
      err.message,
    );
    return { error: err.message };
  }
};

export const setLlmDebug = async (enabled) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/llm_debug`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ llm_debug: !!enabled }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error setting LLM debug:", err.message);
    return { error: err.message };
  }
};

export const getRagFeatures = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/rag-features`);
    return await handleResponse(response);
  } catch (err) {
    console.error(
      "settingsService: Error getting RAG features:",
      err.message,
    );
    return { error: err.message };
  }
};

export const updateRagFeatures = async (features) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/rag-features`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(features),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error updating RAG features:", err.message);
    return { error: err.message };
  }
};

export const clearBehaviorLog = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/clear_behavior_log`, {
      method: "POST",
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error clearing behavior log:", err.message);
    return { error: err.message };
  }
};

export const getMusicDirectory = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/music_directory`);
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error getting music directory:", err.message);
    return { error: err.message };
  }
};

export const setMusicDirectory = async (path) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/music_directory`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ music_directory: path }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error setting music directory:", err.message);
    return { error: err.message };
  }
};

/** Chat model while rendering: { choice, models: [{name, size, parameter_size}], automatic }. */
export const getChatModelWhileRendering = async () => {
  const response = await fetch(`${BASE_URL}/settings/chat_model_while_rendering`);
  return await handleResponse(response);
};

/** choice: "auto", "same" or one of the offered model names. */
export const setChatModelWhileRendering = async (choice) => {
  const response = await fetch(`${BASE_URL}/settings/chat_model_while_rendering`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ choice }),
  });
  const data = await handleResponse(response);
  if (typeof data === "object" && data !== null && data.error) throw new Error(data.error);
  return data;
};

/** Keep ready: { enabled, state, detail, model, env_writable }. */
export const getChatKeepReady = async () => {
  const response = await fetch(`${BASE_URL}/settings/chat_keep_ready`);
  return await handleResponse(response);
};

/** Turn Keep ready on or off for this machine; applies at once. */
export const setChatKeepReady = async (enabled) => {
  const response = await fetch(`${BASE_URL}/settings/chat_keep_ready`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
  });
  const data = await handleResponse(response);
  if (typeof data === "object" && data !== null && data.error) throw new Error(data.error);
  return data;
};

// Chat cards (About you, Project Now, Index) and the lookup over earlier chats and outputs.
export const getContextCards = async () => {
  const response = await fetch(`${BASE_URL}/settings/context_cards`);
  const data = await handleResponse(response);
  if (typeof data === "object" && data !== null && data.error) throw new Error(data.error);
  return data?.data ?? data;
};

export const setContextCards = async (changes) => {
  const response = await fetch(`${BASE_URL}/settings/context_cards`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(changes),
  });
  const data = await handleResponse(response);
  if (typeof data === "object" && data !== null && data.error) throw new Error(data.error);
  return data?.data ?? data;
};

// The opt-in install counter (backend/services/install_counter.py): off unless a person turns it on.
// Each call answers with the switch, the last outcome and the exact body a count sends; the two
// POSTs add `result`, what that press did.
export const getInstallCounter = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/install_counter`);
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error getting the install counter:", err.message);
    return { error: err.message };
  }
};

export const setInstallCounter = async (enabled) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/install_counter`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: !!enabled }),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error setting the install counter:", err.message);
    return { error: err.message };
  }
};

export const getOutsideAgents = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/outside_agents`);
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error getting the outside agents switches:", err.message);
    return { error: err.message };
  }
};

export const setOutsideAgents = async (changes) => {
  try {
    const response = await fetch(`${BASE_URL}/settings/outside_agents`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(changes),
    });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error setting the outside agents switches:", err.message);
    return { error: err.message };
  }
};

export const forgetInstallCounter = async () => {
  try {
    const response = await fetch(`${BASE_URL}/settings/install_counter/forget`, { method: "POST" });
    return await handleResponse(response);
  } catch (err) {
    console.error("settingsService: Error forgetting the install counter:", err.message);
    return { error: err.message };
  }
};
