// frontend/src/api/remoteAccess.js
// Remote Access: pairing the phone app with this machine (plugins/remote_access).
// Its service is the remote_access plugin; "on" means that service answers.
import { BASE_URL, handleResponse } from "./apiClient";
import { disablePlugin, enablePlugin, startPlugin } from "./pluginsService";

export const REMOTE_ACCESS_PLUGIN = "remote_access";
export const REMOTE_ACCESS_PATH = "/remote-access";

// The plugin's start script waits up to 15 seconds for the service; a little longer covers the call itself.
const START_WAIT_MS = 20000;
const POLL_MS = 1000;

/**
 * Reads /remote-access/status.
 * @returns {Promise<{status?: {at_machine: boolean, machine?: string, running?: boolean, page_url?: string}, failure?: string}>}
 *   `failure` is the reason no status could be read, or undefined.
 */
export async function getRemoteAccessStatus() {
  try {
    const body = await handleResponse(await fetch(`${BASE_URL}/remote-access/status`));
    const status = body?.data || body;
    if (typeof status?.at_machine === "boolean") return { status };
    return { failure: "" };
  } catch (e) {
    return { failure: e?.message || "" };
  }
}

/**
 * Enables and starts the service, then waits until it answers.
 * @returns {Promise<{status?: object, timedOut?: boolean}>} Throws with the reason when the start is refused.
 */
export async function turnRemoteAccessOn(isAlive = () => true) {
  await enablePlugin(REMOTE_ACCESS_PLUGIN);
  await startPlugin(REMOTE_ACCESS_PLUGIN);
  const deadline = Date.now() + START_WAIT_MS;
  while (isAlive()) {
    const { status } = await getRemoteAccessStatus();
    if (status?.running) return { status };
    if (Date.now() >= deadline) return { status, timedOut: true };
    await new Promise((resolve) => setTimeout(resolve, POLL_MS));
  }
  return {};
}

/** Stops the service and leaves it off at the next start of Guaardvark. Paired phones stay paired. */
export async function turnRemoteAccessOff() {
  await disablePlugin(REMOTE_ACCESS_PLUGIN);
  return getRemoteAccessStatus();
}
