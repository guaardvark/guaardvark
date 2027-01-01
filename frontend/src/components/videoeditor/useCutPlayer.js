// Plays the timeline before anything is rendered: the clips one after the
// other from their own files, with the song under them. Two <video> elements
// take turns, so the next clip is already loaded when its moment comes. The
// moment shown and the play state are kept outside React's state and told to
// whoever asks for them: usePlayerNow for a moment in words, usePlayerState for
// playing and the clip in front, subscribe for every frame. The page that holds
// the player is therefore never drawn again because it plays.
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

// How far the song may drift from the picture before it is set right, in seconds.
const DRIFT_S = 0.2;
const TOLD_MS = 120;
// A video takes about this long to start moving, so the next clip is started, unseen and unheard, this much early.
const RUN_UP_S = 0.12;

/**
 * @param {Array} items  { key, url, start, length, from }: what plays when (cutClips.placesOf)
 * @param {{url: string, volume: number}|null} song
 * @param {number} clipVolume  0 to 1, the clips' own sound
 */
export default function useCutPlayer({ items, song, clipVolume = 1 }) {
  const els = useRef([null, null]);
  const held = useRef([null, null]); // { key, url }: what each element holds
  const front = useRef(0);
  const index = useRef(0);
  const time = useRef(0);
  const audio = useRef(null);
  const playingNow = useRef(false);
  const listeners = useRef(new Set());
  const list = useRef(items);
  list.current = items;
  const sound = useRef({ song, clipVolume });
  sound.current = { song, clipVolume };
  // shown: which element is in front, and the clip in it; broken: the key of a clip this browser cannot play.
  const state = useRef({ playing: false, shown: { slot: 0, key: null }, broken: null });
  const watchers = useRef(new Set());
  const change = useCallback((patch) => {
    state.current = { ...state.current, ...patch };
    watchers.current.forEach((fn) => fn());
  }, []);
  const frame = useRef(0);
  const started = useRef(null); // the key of the next clip, once it has been started early

  const total = items.length ? items[items.length - 1].start + items[items.length - 1].length : 0;
  const totalRef = useRef(total);
  totalRef.current = total;

  const tell = useCallback((force) => {
    listeners.current.forEach((fn) => fn(time.current, force));
  }, []);

  /** Put clip `i` into element `slot`, at `at` seconds into its file. */
  const load = useCallback((slot, i, at) => {
    const el = els.current[slot];
    const item = list.current[i];
    if (!el || !item) return;
    if (held.current[slot]?.url !== item.url) {
      el.src = item.url;
      el.load();
    }
    held.current[slot] = { key: item.key, url: item.url };
    const seek = () => { if (Math.abs(el.currentTime - at) > 0.01) el.currentTime = at; };
    if (el.readyState >= 1) seek();
    else el.addEventListener("loadedmetadata", () => { if (held.current[slot]?.url === item.url) seek(); }, { once: true });
  }, []);

  const level = useCallback(() => {
    const own = Math.min(1, Math.max(0, sound.current.clipVolume));
    els.current.forEach((el) => { if (el) { el.volume = own; el.muted = own === 0; } });
    if (audio.current) audio.current.volume = Math.min(1, Math.max(0, sound.current.song?.volume ?? 1));
  }, []);

  /** Show the moment `t`, loading the clip there and the one after it. */
  const show = useCallback((t) => {
    const all = list.current;
    if (!all.length) return;
    const moving = started.current; // a clip already moving is left to run
    started.current = null;
    let at = Math.max(0, Math.min(totalRef.current, t));
    let i = all.findIndex((item) => at < item.start + item.length);
    if (i < 0) i = all.length - 1;
    const item = all[i];
    const into = item.from + Math.min(Math.max(0, item.length - 0.03), at - item.start);
    let slot = held.current.findIndex((one) => one?.key === item.key && one.url === item.url);
    if (slot < 0) slot = front.current === 0 && held.current[0] ? 1 : 0;
    if (moving === item.key) at = item.start + Math.max(0, Math.min(RUN_UP_S, (els.current[slot]?.currentTime ?? item.from) - item.from));
    else load(slot, i, into);
    els.current[1 - slot]?.pause();
    level();
    front.current = slot;
    index.current = i;
    time.current = at;
    const was = state.current.shown;
    if (was.slot !== slot || was.key !== item.key) change({ shown: { slot, key: item.key } });
    if (all[i + 1]) load(1 - slot, i + 1, all[i + 1].from);
    if (audio.current && sound.current.song && !playingNow.current) audio.current.currentTime = at;
    tell(true);
  }, [load, level, tell, change]);

  const pause = useCallback(() => {
    playingNow.current = false;
    cancelAnimationFrame(frame.current);
    if (state.current.playing) change({ playing: false });
    els.current.forEach((el) => el?.pause());
    audio.current?.pause();
    tell(true);
  }, [tell, change]);

  const startSong = useCallback(() => {
    const el = audio.current;
    if (!el || !sound.current.song) return;
    if (Number.isFinite(el.duration) && time.current >= el.duration) return;
    el.currentTime = time.current;
    el.play().catch(() => {});
  }, []);

  // The clock: the clip in front says what moment it is; at its end the next one takes over.
  const run = useCallback(() => {
    let before = performance.now();
    const step = (stamp) => {
      if (!playingNow.current) return;
      const gone = Math.max(0, (stamp - before) / 1000);
      before = stamp;
      const item = list.current[index.current];
      const el = els.current[front.current];
      if (!item || !el) { pause(); return; }
      // A clip the browser cannot play still takes its time, so the rest keeps its place.
      const into = el.error ? time.current - item.start + gone : el.currentTime - item.from;
      if (into >= item.length - 0.015 || el.ended) {
        if (index.current + 1 >= list.current.length) {
          time.current = totalRef.current;
          pause();
          return;
        }
        show(item.start + item.length + 0.0001);
        els.current[front.current]?.play().catch(() => {});
      } else {
        time.current = item.start + Math.max(0, into);
        const under = audio.current;
        if (under && sound.current.song && !under.paused && Math.abs(under.currentTime - time.current) > DRIFT_S) under.currentTime = time.current;
        tell(false);
        const next = list.current[index.current + 1];
        const waiting = els.current[1 - front.current];
        if (next && item.length - into < RUN_UP_S && started.current !== next.key && held.current[1 - front.current]?.key === next.key && waiting?.readyState >= 2) {
          started.current = next.key;
          waiting.muted = true;
          waiting.play().catch(() => {});
        }
      }
      frame.current = requestAnimationFrame(step);
    };
    cancelAnimationFrame(frame.current);
    frame.current = requestAnimationFrame(step);
  }, [pause, show, tell]);
  useEffect(() => () => { playingNow.current = false; cancelAnimationFrame(frame.current); }, []);

  const play = useCallback(() => {
    if (!list.current.length) return;
    if (time.current >= totalRef.current - 0.05) time.current = 0;
    playingNow.current = true;
    change({ playing: true });
    level();
    show(time.current);
    els.current[front.current]?.play().catch(() => {});
    startSong();
    run();
  }, [level, show, startSong, run, change]);

  const toggle = useCallback(() => (playingNow.current ? pause() : play()), [pause, play]);

  const seek = useCallback((t) => {
    show(t);
    if (playingNow.current) {
      els.current[front.current]?.play().catch(() => {});
      startSong();
    }
  }, [show, startSong]);

  // An edit keeps the moment shown where it was, as far as there is still something there.
  const layout = items.map((item) => `${item.key}:${item.url}:${item.start}:${item.length}:${item.from}`).join("|");
  useEffect(() => {
    if (!items.length) {
      pause();
      time.current = 0;
      held.current = [null, null];
      els.current.forEach((el) => { if (el) { el.removeAttribute("src"); el.load(); } });
      change({ shown: { slot: 0, key: null } });
      tell(true);
      return;
    }
    seek(Math.min(time.current, totalRef.current));
  }, [layout]);
  useEffect(level, [level, song?.volume, clipVolume]);
  useEffect(() => {
    if (playingNow.current) startSong();
  }, [song?.url, startSong]);

  const attach = useMemo(() => [0, 1].map((slot) => (el) => {
    els.current[slot] = el;
    // The preview was taken off the page and is back: what was shown is shown again.
    if (!el) held.current[slot] = null;
    else if (slot === 1 && list.current.length) show(time.current);
  }), [show]);
  const subscribe = useCallback((fn) => {
    listeners.current.add(fn);
    fn(time.current, true);
    return () => listeners.current.delete(fn);
  }, []);
  const onError = useCallback((slot) => {
    if (els.current[slot]?.error) change({ broken: held.current[slot]?.key || null });
  }, [change]);

  const watch = useCallback((fn) => {
    watchers.current.add(fn);
    return () => watchers.current.delete(fn);
  }, []);

  return useMemo(() => ({ attach, audio, play, pause, toggle, seek, subscribe, watch, state, time, total, onError }),
    [attach, play, pause, toggle, seek, subscribe, watch, total, onError]);
}

/** { playing, shown, broken } of a player, kept up to date where it is used. */
export const usePlayerState = (player) => useSyncExternalStore(player.watch, () => player.state.current);

/** The moment a player shows, a few times a second; `on` false leaves it as it was. */
export function usePlayerNow(player, on = true) {
  const { subscribe, time } = player;
  const [now, setNow] = useState(time.current);
  useEffect(() => {
    if (!on) return undefined;
    let told = 0;
    return subscribe((moment, force) => {
      const at = performance.now();
      if (!force && at - told < TOLD_MS) return;
      told = at;
      setNow(moment);
    });
  }, [subscribe, on]);
  return now;
}

/** The length of the video at `url` in seconds; null until it is known. */
export function useVideoLength(url) {
  const [known, setKnown] = useState({ url: null, seconds: null });
  useEffect(() => {
    if (!url) return undefined;
    const el = document.createElement("video");
    el.preload = "metadata";
    el.onloadedmetadata = () => { if (Number.isFinite(el.duration)) setKnown({ url, seconds: el.duration }); };
    el.src = url;
    return () => { el.onloadedmetadata = null; el.removeAttribute("src"); };
  }, [url]);
  return known.url === url ? known.seconds : null;
}
