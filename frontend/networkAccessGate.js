// Network Access decides which devices may use Guaardvark (backend/utils/network_access.py):
// in "off" only this machine, in "local" the local network too, in "internet" anyone.
// The backend refuses other devices on /api and /socket.io; this middleware asks it
// the same question for the page itself, so a refused device is told why instead of
// getting a page that cannot load. Vite keeps listening on every interface, so a
// change of mode needs no restart: each address's answer is kept CACHE_MS.
import os from "node:os";

export const CACHE_MS = 3000;
export const REFUSED_CODE = "network_access_device_refused";
const OWN_ADDRESSES_MS = 30000;
const NOT_ANSWERING = "Guaardvark on this machine is not answering yet, so it cannot say whether this device may use it. Try again in a moment.";

export function normalizeAddress(address) {
  const a = String(address || "").trim().toLowerCase();
  return (a.startsWith("::ffff:") ? a.slice(7) : a).split("%")[0];
}

export function isLoopback(address) {
  const a = normalizeAddress(address);
  return a === "::1" || a === "localhost" || /^127\./.test(a);
}

let own = { at: 0, set: new Set() };
function ownAddresses() {
  if (Date.now() - own.at > OWN_ADDRESSES_MS) {
    const set = new Set();
    for (const list of Object.values(os.networkInterfaces())) {
      for (const info of list || []) set.add(normalizeAddress(info.address));
    }
    own = { at: Date.now(), set };
  }
  return own.set;
}

// The backend's answer for a device at `address`: its refusal body, or null when let in.
// Sent from loopback with X-Forwarded-For, which the backend believes only from here.
export function backendAsk(flaskPort) {
  return async (address) => {
    const r = await fetch(`http://127.0.0.1:${flaskPort}/api/settings/network_access`, {
      headers: { "X-Forwarded-For": address },
      signal: AbortSignal.timeout(3000),
    });
    if (r.status !== 403) return null;
    const body = await r.json().catch(() => ({}));
    return body && body.code === REFUSED_CODE ? body : null;
  };
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function refuse(res, status, message) {
  res.statusCode = status;
  res.setHeader("Content-Type", "text/html; charset=utf-8");
  res.setHeader("Cache-Control", "no-store");
  res.end(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">`
    + `<title>Guaardvark</title><p style="font:16px/1.5 system-ui,sans-serif;max-width:36em;margin:3em auto;padding:0 1em">`
    + `${escapeHtml(message)}</p>`);
}

// Connect-style middleware. `ask(address)` resolves to a refusal body or null and
// may throw when the backend cannot be reached: then the last answer for that
// address stands, and with none the device is refused (fail closed).
export function createNetworkAccessGate(ask, { now = () => Date.now(), isThisMachine } = {}) {
  const local = isThisMachine || ((a) => isLoopback(a) || ownAddresses().has(a));
  const verdicts = new Map();
  return async function networkAccessGate(req, res, next) {
    const address = normalizeAddress(req.socket && req.socket.remoteAddress);
    const url = req.url || "";
    // /api and /socket.io go to the backend, which applies the same rule itself.
    if (!address || local(address) || url.startsWith("/api") || url.startsWith("/socket.io")) return next();
    let verdict = verdicts.get(address);
    if (!verdict || now() - verdict.at > CACHE_MS) {
      try {
        verdict = { at: now(), refusal: await ask(address), known: true };
      } catch {
        verdict = verdict && verdict.known ? { ...verdict, at: now() } : { at: now(), refusal: null, known: false };
      }
      verdicts.set(address, verdict);
    }
    if (!verdict.known) return refuse(res, 503, NOT_ANSWERING);
    if (verdict.refusal) return refuse(res, 403, verdict.refusal.error || "This device may not use Guaardvark.");
    return next();
  };
}

// The Vite plugin: the gate in front of the dev server and `vite preview` alike.
export function networkAccessGatePlugin(flaskPort) {
  const gate = createNetworkAccessGate(backendAsk(flaskPort));
  return {
    name: "network-access-gate",
    configureServer(server) { server.middlewares.use(gate); },
    configurePreviewServer(server) { server.middlewares.use(gate); },
  };
}
