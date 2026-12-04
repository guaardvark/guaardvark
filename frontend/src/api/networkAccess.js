// frontend/src/api/networkAccess.js
// Network Access refusals as the UI sees them, and the one way through.
//
// Network Access (Settings → Network Access, backend/utils/network_access.py)
// is Off, Local network or Internet. Work that needs more than the current
// mode is refused with HTTP 409 and
//   {error, code: "network_access_off", needed, purpose, mode, host}
// where `error` is a sentence for the person and `needed` is the mode that
// would allow it. The same body arrives under `network_access` in a failed
// job's progress data and in a chat tool result.
//
// Every refusal is announced on NETWORK_ACCESS_BLOCKED_EVENT, and
// NetworkAccessNotice (mounted once in App) shows the sentence with a
// "Turn on Network Access" button. installNetworkAccessWatch() announces the
// refusals of every fetch and axios request, so no page needs code of its own
// for that. A page that can repeat the refused action calls
// offerNetworkAccess(error, retry): the notice then runs `retry` once the mode
// is changed. A page that shows the refusal where the action was uses
// NetworkAccessAlert, and the notice stays quiet.
//
// Checks a page runs on its own (on mount, on a timer) are not something the
// person asked for, so their refusals should not raise the notice. Such a
// request passes `networkAccessQuiet: true` in its fetch init or axios config;
// the refusal still reaches the caller, which can show it in place (a chip).
/* eslint-env browser */

export const NETWORK_ACCESS_OFF_CODE = "network_access_off";
// Another device, refused because the mode keeps other devices out.
export const DEVICE_REFUSED_CODE = "network_access_device_refused";
// Changing Network Access from another device without the API key.
export const NETWORK_CONTROL_KEY_CODE = "network_control_key_required";

export const NETWORK_ACCESS_MODES = Object.freeze(["off", "local", "internet"]);
export const NETWORK_ACCESS_SECTION_ID = "settings-network-access";
export const NETWORK_ACCESS_SETTINGS_PATH = `/settings#${NETWORK_ACCESS_SECTION_ID}`;

export const NETWORK_ACCESS_BLOCKED_EVENT = "guaardvark:network-access-blocked";
export const NETWORK_ACCESS_CHANGED_EVENT = "guaardvark:network-access-changed";

// The fetch init / axios config key that keeps a refusal out of the notice.
export const NETWORK_ACCESS_QUIET = "networkAccessQuiet";

const INSTALLED = Symbol.for("guaardvark.networkAccessWatch");
const OFFERED = Symbol.for("guaardvark.networkAccessOffered");

const isObject = (value) => Boolean(value) && typeof value === "object";

function normalise(body) {
  return {
    code: NETWORK_ACCESS_OFF_CODE,
    message: (typeof body.error === "string" && body.error) || (typeof body.message === "string" && body.message) || "",
    needed: body.needed === "local" ? "local" : "internet",
    mode: NETWORK_ACCESS_MODES.includes(body.mode) ? body.mode : null,
    purpose: typeof body.purpose === "string" ? body.purpose : "",
    host: typeof body.host === "string" ? body.host : "",
  };
}

// The places a refusal body is found: the body itself, an Error from
// handleResponse (error.data) or axios (error.response.data), a progress
// entry or chat tool result (network_access, additional_data.network_access).
function candidates(source) {
  const data = isObject(source.data) ? source.data : null;
  const responseData = isObject(source.response?.data) ? source.response.data : null;
  return [
    source,
    data,
    responseData,
    source.network_access,
    source.additional_data?.network_access,
    source.result?.network_access,
    data?.network_access,
    data?.additional_data?.network_access,
    responseData?.network_access,
  ];
}

/**
 * The Network Access refusal `source` carries, as
 * {code, message, needed, mode, purpose, host}, or null.
 */
export function networkAccessBlockOf(source) {
  if (!isObject(source)) return null;
  if (isObject(source.networkAccess) && source.networkAccess.code === NETWORK_ACCESS_OFF_CODE) {
    return source.networkAccess;
  }
  const found = candidates(source).find((c) => isObject(c) && c.code === NETWORK_ACCESS_OFF_CODE);
  return found ? normalise(found) : null;
}

/** The sentence of a refusal of this device by the mode, or null. */
export function deviceRefusalOf(source) {
  if (!isObject(source)) return null;
  const found = candidates(source).find((c) => isObject(c) && c.code === DEVICE_REFUSED_CODE);
  if (!found) return null;
  return {
    code: DEVICE_REFUSED_CODE,
    message: (typeof found.error === "string" && found.error) || (typeof found.message === "string" && found.message) || "",
    needed: found.needed === "local" ? "local" : "internet",
  };
}

/** Same refusal, for showing it once: what is needed for which host. */
export const blockKey = (block) => `${block.code}|${block.needed}|${block.purpose || ""}|${block.host || ""}`;

function dispatch(name, detail) {
  try {
    window.dispatchEvent(new CustomEvent(name, { detail }));
  } catch {
    // No window (tests without jsdom).
  }
}

/**
 * Tell NetworkAccessNotice about a refusal. `offered`: a page asked for the
 * button itself (offerNetworkAccess), so the notice shows at once and runs
 * `retry` after the change.
 */
export function announceNetworkAccessBlocked(block, { retry, offered = false } = {}) {
  if (!block) return;
  dispatch(NETWORK_ACCESS_BLOCKED_EVENT, { block, retry, offered });
}

/**
 * When `source` (an error, a response body, a progress entry, a tool result)
 * is a Network Access refusal: show the "Turn on Network Access" button, which
 * runs `retry` after turning it on, and return true. Otherwise return false.
 */
export function offerNetworkAccess(source, retry) {
  const block = networkAccessBlockOf(source);
  if (!block) return false;
  if (isObject(source)) {
    try {
      source[OFFERED] = true;
    } catch {
      // A frozen object: the notice still shows once.
    }
  }
  announceNetworkAccessBlocked(block, { retry, offered: true });
  return true;
}

/** Tell the page that Network Access changed; `snapshot` is the route's answer. */
export function notifyNetworkAccessChanged(snapshot) {
  dispatch(NETWORK_ACCESS_CHANGED_EVENT, { snapshot: snapshot || null });
}

/** Run `callback(snapshot)` whenever Network Access changes in this tab. Returns the unsubscribe. */
export function onNetworkAccessChanged(callback) {
  const listener = (event) => callback(event.detail?.snapshot || null);
  window.addEventListener(NETWORK_ACCESS_CHANGED_EVENT, listener);
  return () => window.removeEventListener(NETWORK_ACCESS_CHANGED_EVENT, listener);
}

const announceBody = (body) => {
  const block = networkAccessBlockOf(body);
  if (block) {
    announceNetworkAccessBlocked(block);
    return;
  }
  const refused = deviceRefusalOf(body);
  if (refused) announceNetworkAccessBlocked(refused);
};

const requestUrl = (input) => {
  if (typeof input === "string") return input;
  if (input instanceof URL) return input.href;
  return input?.url || "";
};

/**
 * Run once at startup: every fetch and axios answer from this app's backend
 * that is a Network Access refusal (409 network_access_off, 403
 * network_access_device_refused) is announced. Responses reach their callers
 * unchanged. `isBackendUrl` decides which URLs are the backend (apiAuth.js).
 */
export function installNetworkAccessWatch({ axios, target = window, isBackendUrl } = {}) {
  const ours = (url) => (isBackendUrl ? isBackendUrl(url) : true);

  if (target && typeof target.fetch === "function" && !target.fetch[INSTALLED]) {
    const baseFetch = target.fetch;
    const watchedFetch = async (input, init) => {
      const response = await baseFetch.call(target, input, init);
      if (init?.[NETWORK_ACCESS_QUIET]) return response;
      if ((response.status === 409 || response.status === 403) && ours(response.url || requestUrl(input))) {
        const type = response.headers?.get?.("content-type") || "";
        if (type.includes("application/json")) {
          response
            .clone()
            .json()
            .then(announceBody)
            .catch(() => {});
        }
      }
      return response;
    };
    watchedFetch[INSTALLED] = true;
    // Keep marks other wrappers left on the fetch they wrapped.
    // Defined, not assigned: some marks (Symbol.toStringTag) are read-only
    // further up the prototype chain, and assigning those throws.
    Object.getOwnPropertySymbols(baseFetch).forEach((symbol) => {
      if (symbol === INSTALLED) return;
      try {
        Object.defineProperty(watchedFetch, symbol, Object.getOwnPropertyDescriptor(baseFetch, symbol));
      } catch {
        // A mark that cannot be copied is left behind; the wrapper works without it.
      }
    });
    target.fetch = watchedFetch;
  }

  if (axios && !axios[INSTALLED]) {
    axios.interceptors.response.use(
      (response) => response,
      (error) => {
        const response = error?.response;
        if (response && (response.status === 409 || response.status === 403)) {
          const url = response.config?.url || error?.config?.url || "";
          const quiet = Boolean(response.config?.[NETWORK_ACCESS_QUIET] || error?.config?.[NETWORK_ACCESS_QUIET]);
          if (ours(url)) {
            const block = networkAccessBlockOf(response.data);
            if (block) {
              error.networkAccess = block;
              if (!quiet) announceNetworkAccessBlocked(block);
            } else if (!quiet) {
              announceBody(response.data);
            }
          }
        }
        return Promise.reject(error);
      },
    );
    axios[INSTALLED] = true;
  }
}

/** True once offerNetworkAccess has shown the button for `source`. */
export const wasOffered = (source) => isObject(source) && Boolean(source[OFFERED]);
