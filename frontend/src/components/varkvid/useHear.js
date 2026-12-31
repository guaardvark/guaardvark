// Plays one voice sample at a time for the VarkVid page. A press on the sample
// that is loading or playing stops it. Samples heard on this visit are kept, so
// going back and forth between voices is instant.

import { useCallback, useEffect, useRef, useState } from "react";
import { hearVoice } from "../../api/varkvidService";

const KEPT = 40;
const SILENT = { key: null, state: "" };

export default function useHear(onError) {
  // key: which listen button; state: "loading" | "playing"
  const [now, setNow] = useState(SILENT);
  const nowRef = useRef(SILENT);
  const audioRef = useRef(null);
  const abortRef = useRef(null);
  const keptRef = useRef(new Map());

  const show = useCallback((next) => {
    nowRef.current = next;
    setNow(next);
  }, []);

  const quiet = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    audioRef.current?.pause();
    audioRef.current = null;
  }, []);

  const hear = useCallback(async (key, payload) => {
    const again = nowRef.current.key === key;
    quiet();
    if (again) return show(SILENT);
    const controller = new AbortController();
    abortRef.current = controller;
    show({ key, state: "loading" });
    const kept = keptRef.current;
    const id = JSON.stringify(payload);
    try {
      let url = kept.get(id);
      if (!url) {
        url = await hearVoice(payload, controller.signal);
        kept.set(id, url);
        if (kept.size > KEPT) {
          const [oldest] = kept.keys();
          URL.revokeObjectURL(kept.get(oldest));
          kept.delete(oldest);
        }
      }
      if (controller.signal.aborted) return undefined;
      const audio = new Audio(url);
      audioRef.current = audio;
      const done = () => audioRef.current === audio && show(SILENT);
      audio.onended = done;
      await audio.play();
      if (audioRef.current === audio) show({ key, state: "playing" });
    } catch (err) {
      if (controller.signal.aborted || err?.name === "AbortError") return undefined;
      show(SILENT);
      onError(err.message);
    }
    return undefined;
  }, [onError, quiet, show]);

  useEffect(() => {
    const kept = keptRef.current;
    return () => {
      quiet();
      kept.forEach((url) => URL.revokeObjectURL(url));
      kept.clear();
    };
  }, [quiet]);

  const stateOf = useCallback((key) => (now.key === key ? now.state : ""), [now]);
  return { hear, stateOf };
}
