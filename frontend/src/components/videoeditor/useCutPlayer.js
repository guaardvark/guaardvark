// Plays the timeline before anything is rendered: the clips one after the
// other from their own files, with the song under them. Two <video> elements
// take turns, so the next clip is already loaded when its moment comes. The
// moment shown is kept in a ref and told to whoever subscribes (the playhead
// moves every frame); `now` is the same a few times a second, for text.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

// How far the song may drift from the picture before it is set right, in seconds.
const DRIFT_S = 0.2;
const TOLD_MS = 120;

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
  const running = useRef(false);
  const listeners = useRef(new Set());
  const list = useRef(items);
  list.current = items;
  const sound = useRef({ song, clipVolume });
  sound.current = { song, clipVolume };
  const [playing, setPlaying] = useState(false);
  const [now, setNow] = useState(0);
  const [shown, setShown] = useState({ slot: 0, key: null }); // which element is in front, and the clip in it
  const [broken, setBroken] = useState(null); // the key of a clip this browser cannot play
  const told = useRef(0);

  const total = items.length ? items[items.length - 1].start + items[items.length - 1].length : 0;
  const totalRef = useRef(total);
  totalRef.current = total;

  const tell = useCallback((force) => {
    listeners.current.forEach((fn) => fn(time.current));
    const at = performance.now();
    if (force || at - told.current > TOLD_MS) {
      told.current = at;
      setNow(time.current);
    }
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
    const at = Math.max(0, Math.min(totalRef.current, t));
    let i = all.findIndex((item) => at < item.start + item.length);
    if (i < 0) i = all.length - 1;
    const item = all[i];
    const into = item.from + Math.min(Math.max(0, item.length - 0.03), at - item.start);
    let slot = held.current.findIndex((one) => one?.key === item.key && one.url === item.url);
    if (slot < 0) slot = front.current === 0 && held.current[0] ? 1 : 0;
    load(slot, i, into);
    if (front.current !== slot) els.current[front.current]?.pause();
    front.current = slot;
    index.current = i;
    time.current = at;
    setShown((was) => (was.slot === slot && was.key === item.key ? was : { slot, key: item.key }));
    if (all[i + 1]) load(1 - slot, i + 1, all[i + 1].from);
    if (audio.current && sound.current.song && !running.current) audio.current.currentTime = at;
    tell(true);
  }, [load, tell]);

  const pause = useCallback(() => {
    running.current = false;
    setPlaying(false);
    els.current.forEach((el) => el?.pause());
    audio.current?.pause();
    tell(true);
  }, [tell]);

  const startSong = useCallback(() => {
    const el = audio.current;
    if (!el || !sound.current.song) return;
    if (Number.isFinite(el.duration) && time.current >= el.duration) return;
    el.currentTime = time.current;
    el.play().catch(() => {});
  }, []);

  const play = useCallback(() => {
    if (!list.current.length) return;
    if (time.current >= totalRef.current - 0.05) time.current = 0;
    running.current = true;
    setPlaying(true);
    level();
    show(time.current);
    els.current[front.current]?.play().catch(() => {});
    startSong();
  }, [level, show, startSong]);

  const toggle = useCallback(() => (running.current ? pause() : play()), [pause, play]);

  const seek = useCallback((t) => {
    show(t);
    if (running.current) {
      els.current[front.current]?.play().catch(() => {});
      startSong();
    }
  }, [show, startSong]);

  // The clock: the clip in front says what moment it is; at its end the next one takes over.
  useEffect(() => {
    if (!playing) return undefined;
    let frame = 0;
    let before = performance.now();
    const step = (stamp) => {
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
        const song = audio.current;
        if (song && sound.current.song && !song.paused && Math.abs(song.currentTime - time.current) > DRIFT_S) song.currentTime = time.current;
        tell(false);
      }
      frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [playing, pause, show, tell]);

  // An edit keeps the moment shown where it was, as far as there is still something there.
  const layout = items.map((item) => `${item.key}:${item.url}:${item.start}:${item.length}:${item.from}`).join("|");
  useEffect(() => {
    if (!items.length) {
      pause();
      time.current = 0;
      held.current = [null, null];
      els.current.forEach((el) => { if (el) { el.removeAttribute("src"); el.load(); } });
      setShown({ slot: 0, key: null });
      tell(true);
      return;
    }
    seek(Math.min(time.current, totalRef.current));
  }, [layout]);
  useEffect(level, [level, song?.volume, clipVolume]);
  useEffect(() => {
    if (running.current) startSong();
  }, [song?.url, startSong]);

  const attach = useMemo(() => [0, 1].map((slot) => (el) => {
    els.current[slot] = el;
    // The preview was taken off the page and is back: what was shown is shown again.
    if (!el) held.current[slot] = null;
    else if (slot === 1 && list.current.length) show(time.current);
  }), [show]);
  const subscribe = useCallback((fn) => {
    listeners.current.add(fn);
    fn(time.current);
    return () => listeners.current.delete(fn);
  }, []);
  const onError = useCallback((slot) => {
    if (els.current[slot]?.error) setBroken(held.current[slot]?.key || null);
  }, []);

  return { attach, audio, play, pause, toggle, seek, subscribe, time, now, playing, total, shown, broken, onError };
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
