/**
 * The app's one camera session, for video chat.
 *
 * Owns the camera MediaStream; nothing else in the app opens the camera.
 * While it runs, a few small frames from the last ~600 ms are kept in memory
 * (never on disk). When a voice turn ends, the sharpest of them is sent to
 * the backend's in-memory store (POST /api/camera/frames) while speech-to-
 * text is still running, and the chat request names it by id
 * (unifiedChatService). Typed turns take a frame at the moment of sending.
 *
 * Frames sent to the model are not mirrored; only the self-view is.
 * stop() ends every track, which turns the browser's camera indicator off,
 * and tells the backend to forget this session's frames.
 */

import { create } from "zustand";
import { BASE_URL } from "../api/apiClient";
import { translate } from "../i18n";
import { markTurn, noteTurn } from "../utils/turnTimeline";

// How often a frame goes into the ring, and how many are kept (~600 ms).
const RING_INTERVAL_MS = 150;
const RING_SIZE = 4;
const TURN_WINDOW_MS = 600;
// What the model gets: longest side and JPEG quality.
const FRAME_MAX_SIDE = 768;
const FRAME_QUALITY = 0.8;
// Sharpness is scored on a tiny grayscale copy.
const SHARPNESS_SIDE = 64;
// A frame taken at the end of speech is used by a send within this long;
// past it (a turn typed much later) a fresh frame is taken.
const SPEECH_FRAME_MAX_AGE_MS = 10000;

export const INITIAL_CAMERA_SESSION = Object.freeze({
  active: false,
  starting: false,
  error: null,
  errorCode: null,
  deviceId: null,
  deviceLabel: "",
  devices: [],
  // When a frame last went to the model, and a counter the self-view pulses on.
  lastSeenAt: null,
  seenSeq: 0,
});

/** Live camera state, written only by CameraSessionEngine. Not persisted. */
export const useCameraSessionStore = create(() => ({ ...INITIAL_CAMERA_SESSION }));

const cameraBlocked = () => translate("chat.camera.errors.blocked");
const noCamera = () => translate("chat.camera.errors.noCamera");
const cameraBusy = () => translate("chat.camera.errors.busy");
const MEDIA_ERRORS = {
  NotAllowedError: ["denied", cameraBlocked],
  PermissionDeniedError: ["denied", cameraBlocked],
  SecurityError: ["denied", cameraBlocked],
  NotFoundError: ["no-device", noCamera],
  DevicesNotFoundError: ["no-device", noCamera],
  OverconstrainedError: ["no-device", noCamera],
  NotReadableError: ["busy", cameraBusy],
  TrackStartError: ["busy", cameraBusy],
};

function newSessionId() {
  const g = typeof crypto !== "undefined" ? crypto : null;
  if (g?.randomUUID) return g.randomUUID();
  // randomUUID exists only on secure origins; getRandomValues also works over plain http on a LAN.
  const bytes = new Uint8Array(16);
  g.getRandomValues(bytes);
  return `cam_${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

function stopTracks(stream) {
  try {
    stream?.getTracks?.().forEach((track) => track.stop());
  } catch {
    // Already stopped.
  }
}

/** Variance of a 4-neighbour Laplacian over grayscale pixels: higher is sharper. */
export function laplacianVariance(gray, width, height) {
  let sum = 0;
  let sumSq = 0;
  let n = 0;
  for (let y = 1; y < height - 1; y += 1) {
    for (let x = 1; x < width - 1; x += 1) {
      const i = y * width + x;
      const lap = 4 * gray[i] - gray[i - 1] - gray[i + 1] - gray[i - width] - gray[i + width];
      sum += lap;
      sumSq += lap * lap;
      n += 1;
    }
  }
  if (!n) return 0;
  const mean = sum / n;
  return sumSq / n - mean * mean;
}

function defaultDeps() {
  const g = typeof window !== "undefined" ? window : globalThis;
  return {
    isSecureContext: () => g.isSecureContext !== false,
    hasMediaDevices: () => Boolean(g.navigator?.mediaDevices?.getUserMedia),
    getUserMedia: (constraints) => g.navigator.mediaDevices.getUserMedia(constraints),
    enumerateDevices: () => g.navigator.mediaDevices.enumerateDevices(),
    createVideo: () => g.document.createElement("video"),
    createCanvas: () => g.document.createElement("canvas"),
    fetch: (...args) => g.fetch(...args),
    now: () => Date.now(),
  };
}

export class CameraSessionEngine {
  constructor({ store = useCameraSessionStore, deps = {} } = {}) {
    this.store = store;
    this.deps = { ...defaultDeps(), ...deps };
    this.stream = null;
    this.video = null;
    this.ring = [];
    this.ringTimer = null;
    this.sharpCanvas = null;
    this.sessionId = null;
    this.pendingSpeechFrame = null;
    this.opening = null;
  }

  // --------------------------------------------------------------- actions

  /** Open the camera. A second call while one is opening or open is a no-op. */
  start({ deviceId } = {}) {
    if (this.stream && !deviceId) return Promise.resolve(true);
    if (this.opening) return this.opening;
    this.opening = this._open(deviceId).finally(() => {
      this.opening = null;
    });
    return this.opening;
  }

  async _open(deviceId) {
    if (!this.deps.isSecureContext()) {
      this._set({ error: translate("chat.camera.errors.insecure"), errorCode: "insecure" });
      return false;
    }
    if (!this.deps.hasMediaDevices()) {
      this._set({ error: translate("chat.camera.errors.unsupported"), errorCode: "unsupported" });
      return false;
    }
    this._set({ starting: true, error: null, errorCode: null });
    let stream;
    try {
      stream = await this.deps.getUserMedia({
        video: {
          ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
          width: { ideal: 1280 },
          height: { ideal: 720 },
        },
        audio: false,
      });
    } catch (err) {
      const [code, message] = MEDIA_ERRORS[err?.name] || [
        "error",
        () => translate("chat.camera.errors.startFailed", { reason: err?.message || err }),
      ];
      this._set({ starting: false, error: message(), errorCode: code });
      return false;
    }
    // Switching cameras: the old stream goes only once the new one is open.
    if (this.stream) this._closeStream({ forget: false });
    this.stream = stream;
    if (!this.sessionId) this.sessionId = newSessionId();
    const track = stream.getVideoTracks?.()[0];
    if (track) track.onended = () => this._onTrackEnded();
    const video = this.deps.createVideo();
    video.muted = true;
    video.playsInline = true;
    video.srcObject = stream;
    try {
      await video.play();
    } catch {
      // Autoplay of a muted camera stream is allowed; a refusal still leaves
      // frames drawable once data arrives.
    }
    this.video = video;
    this.ringTimer = setInterval(() => this._tick(), RING_INTERVAL_MS);
    this._set({
      active: true,
      starting: false,
      deviceId: track?.getSettings?.().deviceId || deviceId || null,
      deviceLabel: track?.label || "",
    });
    this.listDevices();
    // Start loading the chat model now, so the first question does not wait
    // for it. The backend skips this while the GPU is busy.
    this.deps.fetch(`${BASE_URL}/camera/warm`, { method: "POST" }).catch(() => {});
    return true;
  }

  /** Close the camera and forget every frame of this session, here and on the server. */
  stop() {
    this._closeStream({ forget: true });
    this._set({ ...INITIAL_CAMERA_SESSION, devices: this.store.getState().devices });
  }

  async listDevices() {
    try {
      const all = await this.deps.enumerateDevices();
      const devices = all
        .filter((d) => d.kind === "videoinput")
        .map((d, i) => ({ deviceId: d.deviceId, label: d.label || translate("chat.camera.deviceN", { n: i + 1 }) }));
      this._set({ devices });
      return devices;
    } catch {
      return [];
    }
  }

  /** Take the frame a spoken question is about: called at the end of speech. */
  captureForSpeechEnd(at = this.deps.now()) {
    if (!this.stream) return;
    const promise = this._sendFrame(TURN_WINDOW_MS).catch(() => null);
    this.pendingSpeechFrame = { at, promise };
  }

  /**
   * The frame for the turn being sent: the one taken at the end of speech
   * when it is recent, otherwise one taken now. Resolves to
   * `{frameId, capturedAt}` or null (camera off, upload failed).
   */
  async frameForSend() {
    if (!this.stream) return null;
    const pending = this.pendingSpeechFrame;
    this.pendingSpeechFrame = null;
    const fresh = pending && this.deps.now() - pending.at <= SPEECH_FRAME_MAX_AGE_MS;
    const result = await (fresh ? pending.promise : this._sendFrame(0).catch(() => null));
    if (result) {
      markTurn("frameReady");
      noteTurn("frameBytes", result.bytes);
    }
    return result;
  }

  /** Mark that a frame went to the model (the self-view pulses). */
  markSeen(at = this.deps.now()) {
    this._set((s) => ({ lastSeenAt: at, seenSeq: s.seenSeq + 1 }));
  }

  /** The current frame as a File, for attaching it to the next message. */
  async currentFrameFile() {
    const canvas = this._drawNow(1280);
    if (!canvas) return null;
    const blob = await new Promise((resolve) => canvas.toBlob((b) => resolve(b), "image/jpeg", 0.9));
    if (!blob) return null;
    const stamp = new Date(this.deps.now()).toISOString().replace(/[:.]/g, "-");
    return new File([blob], `camera-${stamp}.jpg`, { type: "image/jpeg" });
  }

  /** The stream for a self-view <video>; null while the camera is off. */
  getStream() {
    return this.stream;
  }

  // -------------------------------------------------------------- internals

  _tick() {
    const canvas = this._drawNow(FRAME_MAX_SIDE, this.ring.length >= RING_SIZE ? this.ring.shift().canvas : null);
    if (!canvas) return;
    this.ring.push({ canvas, at: this.deps.now(), score: this._sharpness(canvas) });
  }

  /** Draw the current video frame into a canvas no larger than `maxSide`. */
  _drawNow(maxSide, reuse = null) {
    const video = this.video;
    if (!video || video.readyState < 2 || !video.videoWidth) return null;
    const scale = Math.min(1, maxSide / Math.max(video.videoWidth, video.videoHeight));
    const w = Math.round(video.videoWidth * scale);
    const h = Math.round(video.videoHeight * scale);
    const canvas = reuse || this.deps.createCanvas();
    if (canvas.width !== w) canvas.width = w;
    if (canvas.height !== h) canvas.height = h;
    canvas.getContext("2d").drawImage(video, 0, 0, w, h);
    return canvas;
  }

  _sharpness(canvas) {
    try {
      if (!this.sharpCanvas) this.sharpCanvas = this.deps.createCanvas();
      const scale = SHARPNESS_SIDE / Math.max(canvas.width, canvas.height);
      const w = Math.max(3, Math.round(canvas.width * scale));
      const h = Math.max(3, Math.round(canvas.height * scale));
      this.sharpCanvas.width = w;
      this.sharpCanvas.height = h;
      const ctx = this.sharpCanvas.getContext("2d", { willReadFrequently: true });
      ctx.drawImage(canvas, 0, 0, w, h);
      const { data } = ctx.getImageData(0, 0, w, h);
      const gray = new Float32Array(w * h);
      for (let i = 0; i < gray.length; i += 1) {
        gray[i] = 0.299 * data[i * 4] + 0.587 * data[i * 4 + 1] + 0.114 * data[i * 4 + 2];
      }
      return laplacianVariance(gray, w, h);
    } catch {
      return 0;
    }
  }

  /** The sharpest ring frame of the last `windowMs`, or the current frame. */
  _pick(windowMs) {
    const since = this.deps.now() - windowMs;
    const recent = windowMs > 0 ? this.ring.filter((f) => f.at >= since) : [];
    if (recent.length) {
      const best = recent.reduce((a, b) => (b.score > a.score ? b : a));
      return { canvas: best.canvas, at: best.at };
    }
    const canvas = this._drawNow(FRAME_MAX_SIDE);
    return canvas ? { canvas, at: this.deps.now() } : null;
  }

  async _sendFrame(windowMs) {
    const picked = this._pick(windowMs);
    if (!picked || !this.sessionId) return null;
    const blob = await new Promise((resolve) =>
      picked.canvas.toBlob((b) => resolve(b), "image/jpeg", FRAME_QUALITY)
    );
    if (!blob) return null;
    const form = new FormData();
    form.append("frame", blob, "frame.jpg");
    form.append("camera_session", this.sessionId);
    form.append("captured_at", String(picked.at));
    const response = await this.deps.fetch(`${BASE_URL}/camera/frames`, { method: "POST", body: form });
    if (!response.ok) return null;
    const json = await response.json();
    return json?.frame_id ? { frameId: json.frame_id, capturedAt: picked.at, bytes: blob.size } : null;
  }

  _closeStream({ forget }) {
    clearInterval(this.ringTimer);
    this.ringTimer = null;
    stopTracks(this.stream);
    this.stream = null;
    if (this.video) {
      try {
        this.video.pause();
        this.video.srcObject = null;
      } catch {
        // Already released.
      }
    }
    this.video = null;
    this.ring = [];
    this.pendingSpeechFrame = null;
    if (forget && this.sessionId) {
      const id = this.sessionId;
      this.sessionId = null;
      this.deps
        .fetch(`${BASE_URL}/camera/frames/${encodeURIComponent(id)}`, { method: "DELETE", keepalive: true })
        .catch(() => {});
    }
  }

  _onTrackEnded() {
    if (!this.stream) return;
    this._closeStream({ forget: true });
    this._set({
      ...INITIAL_CAMERA_SESSION,
      devices: this.store.getState().devices,
      error: translate("chat.camera.errors.ended"),
      errorCode: "ended",
    });
  }

  clearError() {
    this._set({ error: null, errorCode: null });
  }

  _set(patch) {
    this.store.setState(patch);
  }
}

let shared = null;

/** The one camera session of this page. */
export function getCameraSessionEngine() {
  if (!shared) shared = new CameraSessionEngine();
  return shared;
}

export default CameraSessionEngine;
