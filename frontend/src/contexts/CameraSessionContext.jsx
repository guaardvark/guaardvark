import React, { useEffect } from "react";
import CameraSelfView from "../components/voice/CameraSelfView";
import { useVoiceSession } from "./VoiceSessionContext";
import { getCameraSessionEngine, useCameraSessionStore } from "./cameraSessionEngine";

/**
 * Ties the one camera session to the one voice session: the end of each
 * utterance takes the frame that turn is about, while speech-to-text runs.
 * Leaving the page closes the camera and forgets its frames on the server.
 * Never opens the camera by itself; the camera button does.
 */
export function CameraSessionProvider({ children }) {
  const voice = useVoiceSession();

  useEffect(() => {
    const engine = getCameraSessionEngine();
    const unsubscribe = voice.onSpeech(({ type, at }) => {
      if (type === "end") engine.captureForSpeechEnd(at);
    });
    const onPageHide = () => engine.stop();
    window.addEventListener("pagehide", onPageHide);
    return () => {
      unsubscribe();
      window.removeEventListener("pagehide", onPageHide);
    };
  }, [voice]);

  const cameraOn = useCameraSessionStore((s) => s.active);
  useEffect(() => {
    voice.setVideoChat(cameraOn);
  }, [voice, cameraOn]);

  return (
    <>
      {children}
      <CameraSelfView />
    </>
  );
}

/** The camera session's actions. */
export function useCameraSession() {
  return getCameraSessionEngine();
}

/** Select from the live camera state, e.g. useCameraSessionState((s) => s.active). */
export const useCameraSessionState = (selector) => useCameraSessionStore(selector);

export default CameraSessionProvider;
