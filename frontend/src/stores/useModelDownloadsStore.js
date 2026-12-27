// frontend/src/stores/useModelDownloadsStore.js
// Model downloads outlive the dialog that starts them. This store is the one
// reader of each downloader's status: it polls while a download runs, toasts
// how it ended, tells pages their model list changed, and works through an
// "install all" list one item at a time. The model dialogs only render it.

import { useEffect, useRef, useState } from "react";
import axios from "axios";
import { create } from "zustand";
import { persist, createJSONStorage } from "zustand/middleware";
import { translate } from "../i18n";
import { networkAccessBlockOf, offerNetworkAccess } from "../api/networkAccess";

export const POLL_MS = 1000;

// Each server-side downloader. Infographic installs go through the image one.
// envelope: the status sits under `data` ({success, data}) rather than beside
// `success`. modelKey: the field naming the model being fetched.
export const DOWNLOAD_KINDS = {
  image: {
    statusUrl: "/api/batch-image/models/download-status",
    startUrl: "/api/batch-image/models/download",
    envelope: true,
    modelKey: "current_model",
  },
  video: {
    statusUrl: "/api/batch-video/models/download-status",
    startUrl: "/api/batch-video/models/download",
    envelope: true,
    modelKey: "current_model",
  },
  voice: {
    statusUrl: "/api/voice/models/download-status",
    startUrl: "/api/voice/models/download",
    envelope: true,
    modelKey: "current_model",
  },
  audio: {
    statusUrl: "/api/audio-foundry/models/download-status",
    startUrl: "/api/audio-foundry/models/download",
    envelope: false,
    modelKey: "current_id",
  },
  // The upscaling plugin's installs; idle while the plugin is stopped.
  upscale: {
    statusUrl: "/api/upscaling/models/download-status",
    startUrl: "/api/upscaling/models/download",
    envelope: true,
    modelKey: "current_model",
  },
  // Chat models pulled through the local Ollama (Manage Chat Models).
  ollama: {
    statusUrl: "/api/ollama-models/pull-status",
    startUrl: "/api/ollama-models/pull",
    envelope: true,
    modelKey: "current_model",
  },
};

const KINDS = Object.keys(DOWNLOAD_KINDS);
const perKind = (value) => Object.fromEntries(KINDS.map((k) => [k, typeof value === "function" ? value() : value]));

/** The model a status names, under the kind's own field. */
export const downloadModelOf = (kind, status) => status?.[DOWNLOAD_KINDS[kind].modelKey] ?? null;

// Timers and request ordering live outside the state: they are not rendered.
const timers = new Map();
const requestSeq = perKind(0);
const appliedSeq = perKind(0);
const queueBusy = new Set();

const schedule = (kind) => {
  if (timers.has(kind)) return;
  timers.set(
    kind,
    setTimeout(() => {
      timers.delete(kind);
      useModelDownloadsStore.getState().refresh(kind);
    }, POLL_MS),
  );
};

const initialState = () => ({
  // Last status read per downloader, as the server sent it; null until read.
  statuses: perKind(null),
  // Display names of the downloads started here, so the footer and the toast
  // say "Z-Image Turbo" rather than a repo path.
  names: perKind(null),
  // Bumped when a download ends; pages and dialogs reload their lists on it.
  versions: perKind(0),
  // Items an "install all" still has to start: { body, name, status }.
  queues: perKind(() => []),
  // A download another kind handed to the video downloader (image-editing
  // packs, FLUX, MiniMax Music). The kind that started it reports it, so the
  // video kind's own view of the same run stays out of the footer and toasts.
  videoMirrored: false,
  // The last install each downloader would not start: { n, message }, n counting
  // them. A page that asked for one and is waiting on it stops waiting on this.
  refusals: perKind(null),
  // showMessage(message, severity) from the app's snackbar.
  notify: null,
});

export const useModelDownloadsStore = create(
  persist(
    (set, get) => ({
      ...initialState(),

      setNotifier: (notify) => set({ notify }),

      /** Read one downloader's status now. Keeps polling while it runs. */
      refresh: async (kind) => {
        const cfg = DOWNLOAD_KINDS[kind];
        if (!cfg) return null;
        const seq = ++requestSeq[kind];
        let next;
        try {
          const res = await axios.get(cfg.statusUrl);
          const body = res?.data;
          if (!body?.success) throw new Error("status read failed");
          next = cfg.envelope ? body.data || {} : body;
        } catch {
          // A missed read during a download: try again on the next tick.
          if (get().statuses[kind]?.is_downloading) schedule(kind);
          return get().statuses[kind];
        }
        // A read sent before a newer read or a start answers for an older moment.
        if (seq < appliedSeq[kind]) return get().statuses[kind];
        appliedSeq[kind] = seq;
        get()._apply(kind, next);
        return next;
      },

      refreshAll: () => Promise.all(KINDS.map((k) => get().refresh(k))),

      /**
       * A dialog started a download: show it as running at once and poll it.
       * status: the optimistic status in the kind's own shape.
       */
      markStarted: (kind, status, name = null) => {
        // Reads already in flight predate this start.
        appliedSeq[kind] = ++requestSeq[kind];
        set((s) => ({
          statuses: { ...s.statuses, [kind]: { ...status, is_downloading: true } },
          names: { ...s.names, [kind]: name },
        }));
        schedule(kind);
      },

      /** Install each item in turn; items: [{ body, name, status }]. */
      installAll: (kind, items) => {
        if (!items?.length) return;
        set((s) => ({ queues: { ...s.queues, [kind]: [...s.queues[kind], ...items] } }));
        if (get().statuses[kind]?.is_downloading) schedule(kind);
        else get()._runQueue(kind);
      },

      /** A model of this kind was removed: pages reload their lists as after a download. */
      markChanged: (kind) => set((s) => ({ versions: { ...s.versions, [kind]: (s.versions[kind] || 0) + 1 } })),

      _apply: (kind, next) => {
        const state = get();
        const prev = state.statuses[kind];
        const was = Boolean(prev?.is_downloading);
        const now = Boolean(next?.is_downloading);
        const mirrorsVideo = kind !== "video" && next?.delegated_to === "video";
        set((s) => ({
          statuses: { ...s.statuses, [kind]: next },
          videoMirrored: s.videoMirrored || (now && mirrorsVideo),
        }));
        if (was && !now) get()._finish(kind, next);
        if (now) schedule(kind);
        else if (get().queues[kind]?.length) get()._runQueue(kind);
      },

      _finish: (kind, status) => {
        const state = get();
        const name = state.names[kind] || downloadModelOf(kind, status) || "";
        const quiet = kind === "video" && state.videoMirrored;
        if (!quiet) {
          if (status.status === "completed") {
            state.notify?.(translate("models.shared.downloadCompletedNamed", { name }), "success");
          } else if (status.status === "failed") {
            state.notify?.(
              translate("models.shared.downloadFailedNamed", {
                name,
                error: status.error || translate("models.shared.unknownError"),
              }),
              "error",
            );
          }
        }
        set((s) => ({
          names: { ...s.names, [kind]: null },
          versions: {
            ...s.versions,
            [kind]: s.versions[kind] + 1,
            // The video downloader fetched it, so video lists change too.
            ...(status.delegated_to === "video" && kind !== "video" ? { video: s.versions.video + 1 } : {}),
          },
          videoMirrored: kind === "video" ? false : s.videoMirrored,
        }));
      },

      _runQueue: async (kind) => {
        if (queueBusy.has(kind)) return;
        const [item, ...rest] = get().queues[kind] || [];
        if (!item) return;
        queueBusy.add(kind);
        set((s) => ({ queues: { ...s.queues, [kind]: rest } }));
        let startNext = false;
        const refused = (message) =>
          set((s) => ({ refusals: { ...s.refusals, [kind]: { n: (s.refusals[kind]?.n || 0) + 1, message: message || "" } } }));
        try {
          const res = await axios.post(DOWNLOAD_KINDS[kind].startUrl, item.body);
          const body = res?.data || {};
          if (body.success && (body.already_installed || body.data?.already_installed)) {
            set((s) => ({ versions: { ...s.versions, [kind]: s.versions[kind] + 1 } }));
            startNext = true;
          } else if (body.success) {
            get().markStarted(kind, item.status || {}, item.name);
          } else {
            const message = body.error || translate("models.shared.failedToStartDownload");
            get().notify?.(message, "error");
            refused(message);
            startNext = true;
          }
        } catch (err) {
          const block = networkAccessBlockOf(err);
          if (block) {
            // Network Access refused the download: the rest would be refused
            // too. The button puts them all back and starts again.
            const waiting = [item, ...(get().queues[kind] || [])];
            set((s) => ({ queues: { ...s.queues, [kind]: [] } }));
            refused(block.message);
            offerNetworkAccess(err, () => {
              set((s) => ({ queues: { ...s.queues, [kind]: [...waiting, ...(s.queues[kind] || [])] } }));
              return get()._runQueue(kind);
            });
          } else if (err?.response?.status === 409) {
            // Something else holds the downloader; the rest would be refused too.
            set((s) => ({ queues: { ...s.queues, [kind]: [] } }));
            get().notify?.(translate("models.shared.downloadInProgress"), "warning");
            refused(translate("models.shared.downloadInProgress"));
          } else {
            const reason = err?.response?.data?.error;
            const message = typeof reason === "string" ? reason : reason?.message || err?.message;
            get().notify?.(message || translate("models.shared.errorStartingDownload"), "error");
            refused(message || translate("models.shared.errorStartingDownload"));
            startNext = true;
          }
        } finally {
          queueBusy.delete(kind);
        }
        if (startNext) get()._runQueue(kind);
      },
    }),
    {
      name: "guaardvark-model-downloads",
      // Per tab: a reload keeps an "install all" going, another tab does not
      // start the same list again.
      storage: createJSONStorage(() => sessionStorage),
      partialize: (s) => ({ queues: s.queues, names: s.names }),
      merge: (persisted, current) => ({
        ...current,
        queues: { ...current.queues, ...(persisted?.queues || {}) },
        names: { ...current.names, ...(persisted?.names || {}) },
      }),
    },
  ),
);

/** For tests: forget every status, queue and timer. */
export const resetModelDownloads = () => {
  timers.forEach((t) => clearTimeout(t));
  timers.clear();
  queueBusy.clear();
  KINDS.forEach((k) => {
    requestSeq[k] = 0;
    appliedSeq[k] = 0;
  });
  useModelDownloadsStore.setState(initialState());
};

/** The kind's last status, or `fallback` before the first read. */
export const useDownloadStatus = (kind, fallback) =>
  useModelDownloadsStore((s) => s.statuses[kind]) || fallback;

/** True while an "install all" still has items to start for this kind. */
export const useInstallAllPending = (kind) => useModelDownloadsStore((s) => (s.queues[kind]?.length || 0) > 0);

/**
 * Calls onChange each time a download of this kind ends (not on mount), so a
 * page reloads its model list even when the dialog was closed long ago.
 */
export function useModelsChanged(kind, onChange) {
  const version = useModelDownloadsStore((s) => s.versions[kind]);
  const callbackRef = useRef(onChange);
  useEffect(() => {
    callbackRef.current = onChange;
  });
  const seenRef = useRef(version);
  useEffect(() => {
    if (version === seenRef.current) return;
    seenRef.current = version;
    callbackRef.current?.();
  }, [version]);
}

/**
 * For a Settings control that follows its own install (reranker, docling,
 * identity): says so when that install ends, and loads again when the model is
 * installed or removed somewhere else.
 */
export function useOwnInstall(kind, running, load) {
  const markChanged = useModelDownloadsStore((s) => s.markChanged);
  const wasRunning = useRef(false);
  useModelsChanged(kind, load);
  useEffect(() => {
    if (wasRunning.current && !running) markChanged(kind);
    wasRunning.current = running;
  }, [kind, running, markChanged]);
}

/**
 * For a page whose control needs a model that is not installed: install it,
 * then carry on with what was pressed. `start(item, { then, failed })` begins
 * the install of `item` ({ kind, body, name, key? }, `body` being what the
 * kind's start route takes). `then()` runs once `isReady(item)` is true;
 * `failed(message)` runs when the install could not start or did not finish
 * (message null: the download ended and the model is still not ready).
 * An `isReady` that answers undefined (no list of the page's holds this model)
 * leaves the verdict to the download: one that ends without failing is ready.
 * `isReady` and `reload` (re-read the page's model list after a download) are
 * given on every render, so they see the page's newest state; `then` and
 * `failed` are kept from the press, so they should read state through refs.
 * `waiting` is the item being installed, or null, for drawing; `pending()`
 * answers the same from inside a handler, where it is already null by the
 * time `then` or `failed` runs.
 */
export function useInstallThen({ isReady, reload } = {}) {
  const [waiting, setWaiting] = useState(null);
  const [, reread] = useState(0);
  const job = useRef(null);
  const page = useRef({ isReady, reload });
  page.current = { isReady, reload };
  const statuses = useModelDownloadsStore((s) => s.statuses);
  const refusals = useModelDownloadsStore((s) => s.refusals);
  const versions = useModelDownloadsStore((s) => s.versions);

  const start = (item, { then, failed } = {}) => {
    const store = useModelDownloadsStore.getState();
    // The downloader's status is its last download's until this one starts, so
    // a failure counts only once this one was seen running; a start it refused
    // (Network Access off, another download) is counted from the press.
    job.current = {
      item,
      then,
      failed,
      running: false,
      refusals: store.refusals[item.kind]?.n || 0,
      version: store.versions[item.kind] || 0,
      ended: false,
      reread: false,
    };
    setWaiting(item);
    store.installAll(item.kind, [
      {
        body: item.body,
        name: item.name,
        status: { [DOWNLOAD_KINDS[item.kind].modelKey]: item.body.model_id || item.body.model_path || item.body.id },
      },
    ]);
  };

  // Runs on every render while an install is awaited: the page's own state
  // (its model list) is part of what decides the end.
  useEffect(() => {
    const j = job.current;
    if (!j) return;
    const end = () => {
      job.current = null;
      setWaiting(null);
    };
    const ready = page.current.isReady?.(j.item);
    if (ready === true) {
      end();
      j.then?.(j.item);
      return;
    }
    const refusal = refusals[j.item.kind];
    if ((refusal?.n || 0) > j.refusals) {
      end();
      j.failed?.(refusal.message || "", j.item);
      return;
    }
    const status = statuses[j.item.kind];
    if (status?.is_downloading) {
      j.running = true;
      return;
    }
    if (j.running && status?.status === "failed") {
      end();
      j.failed?.(status.error || "", j.item);
      return;
    }
    // The download ended (or the downloader says the files are there): the
    // page's list is read again, and a list read after that still without
    // the model means its files are present but it cannot render.
    if ((versions[j.item.kind] || 0) > j.version) {
      if (ready === undefined) {
        // No list of the page's says whether this model is ready: the
        // download that ended without failing is the answer.
        end();
        j.then?.(j.item);
        return;
      }
      if (!j.ended) {
        j.ended = true;
        Promise.resolve()
          .then(() => page.current.reload?.(j.item))
          .catch(() => {})
          .finally(() => {
            j.reread = true;
            reread((n) => n + 1);
          });
      } else if (j.reread) {
        end();
        j.failed?.(null, j.item);
      }
    }
  });

  const cancel = () => {
    job.current = null;
    setWaiting(null);
  };

  // `then` runs before the page has drawn again, when `waiting` still names
  // the finished install; what it calls asks `pending()` instead.
  const pending = () => job.current?.item || null;

  return { waiting, pending, start, cancel };
}
