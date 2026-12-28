// Agent Display dependency detector + installer + start/stop controls.
// Mirrors voiceService.installWhisper for the virtual display stack.

import { BASE_URL, handleResponse } from './apiClient';

const ROOT = `${BASE_URL}/agent-control`;

export async function getDisplayStatus() {
  const response = await fetch(`${ROOT}/display-status`);
  return handleResponse(response);
}

export async function installDisplay() {
  const response = await fetch(`${ROOT}/install-display`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
  });
  return handleResponse(response);
}

export async function startDisplay() {
  const response = await fetch(`${ROOT}/start-display`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
  });
  return handleResponse(response);
}

export async function stopDisplay({ force = false } = {}) {
  const response = await fetch(`${ROOT}/stop-display`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ force }),
  });
  return handleResponse(response);
}

export async function setBrowserSignins(enabled) {
  const response = await fetch(`${ROOT}/browser-signins`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  });
  return handleResponse(response);
}

export async function armDisplayIdle(seconds = 300) {
  const response = await fetch(`${ROOT}/display-idle-arm`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ seconds }),
  });
  return handleResponse(response);
}

export async function cancelDisplayIdle() {
  const response = await fetch(`${ROOT}/display-idle-disarm`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
  });
  return handleResponse(response);
}

/**
 * What a refused press says the agent display still needs installed
 * (code "display_packages_missing" from start-display, execute, a screen
 * capture, or a chat turn's chat:error), or null for any other answer.
 */
export function displayNeedOf(payload) {
  if (!payload || payload.code !== 'display_packages_missing') return null;
  return {
    packages: [...(payload.missing_apt_packages || []), ...(payload.missing_pip_packages || [])],
    installMethod: payload.install_method || null,
    manualCommand: payload.can_auto_install === false ? payload.manual_command || null : null,
    text: typeof payload.error === 'string' ? payload.error : '',
  };
}

/**
 * Run the display install and say how it ended: { ok: true }, or
 * { ok: false, manualCommand, error } where manualCommand is the line to run
 * by hand when the machine cannot be asked for its password from here.
 */
export async function runDisplayInstall() {
  try {
    const result = await installDisplay();
    if (result?.success) return { ok: true };
    return { ok: false, manualCommand: result?.manual_command || null, error: result?.error || '' };
  } catch (e) {
    const data = e?.data || {};
    return {
      ok: false,
      manualCommand: data.needs_manual_install ? data.manual_command || null : null,
      error: e?.message || '',
    };
  }
}

export default {
  getDisplayStatus,
  installDisplay,
  startDisplay,
  stopDisplay,
  setBrowserSignins,
  armDisplayIdle,
  cancelDisplayIdle,
};
