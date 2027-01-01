import { useEffect, useState } from "react";

import { hasStudio } from "../config/profile";
import { useAppStore } from "../stores/useAppStore";

export const VOICE_CHAT_ENABLED_KEY = "guaardvark_voiceChatEnabled";
export const VOICE_CHAT_ENABLED_EVENT = "voiceChatEnabledChanged";

const read = () => {
  try {
    return localStorage.getItem(VOICE_CHAT_ENABLED_KEY) !== "false";
  } catch {
    return true;
  }
};

/** Turn voice chat on or off in this browser; every mic button and Settings follow. */
export function setVoiceChatEnabled(on) {
  try {
    localStorage.setItem(VOICE_CHAT_ENABLED_KEY, String(Boolean(on)));
  } catch (e) {
    console.warn("Failed to persist voice chat setting:", e);
  }
  window.dispatchEvent(new Event(VOICE_CHAT_ENABLED_EVENT));
}

/**
 * The Settings "Voice chat" switch, stored per browser and on by default.
 * Off dims the mic buttons; they stay in place and a click turns it back on.
 */
export function useVoiceChatSetting() {
  const [enabled, setEnabled] = useState(read);
  useEffect(() => {
    const update = () => setEnabled(read());
    const onStorage = (e) => {
      if (!e.key || e.key === VOICE_CHAT_ENABLED_KEY) update();
    };
    window.addEventListener(VOICE_CHAT_ENABLED_EVENT, update);
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener(VOICE_CHAT_ENABLED_EVENT, update);
      window.removeEventListener("storage", onStorage);
    };
  }, []);
  return enabled;
}

/** Whether this install has voice and the switch is on. */
export function useVoiceChatEnabled() {
  const installed = useAppStore((state) => hasStudio(state.profile));
  const enabled = useVoiceChatSetting();
  return installed && enabled;
}

export default useVoiceChatEnabled;
