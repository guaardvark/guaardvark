import React from "react";
import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import {
  VOICE_DEFAULTS,
  VOICE_SETTINGS_KEY,
  groupReplyVoices,
  isSavedVoiceId,
  normalizeVoiceSettings,
  systemVoiceIdFor,
  readVoiceSettings,
  updateVoiceSettings,
  vadConfigFrom,
} from "../voiceDefaults";
import VoiceSessionEngine from "../../contexts/voiceSessionEngine";
import { useVoiceSessionStore } from "../../stores/useVoiceSessionStore";
import { mergePersistedAppState } from "../../stores/useAppStore";

vi.mock("../../contexts/VoiceContext", () => ({ useVoice: () => ({ availableVoices: [] }) }));
const setSystemVoice = vi.fn();
vi.mock("../../api/savedVoicesService", () => ({
  getSystemVoice: async () => ({ voice: "", label: "", stored: "" }),
  setSystemVoice: (...args) => setSystemVoice(...args),
}));

vi.mock("../../api/singInVoiceService", () => ({
  getSingSetting: async () => ({ enabled: false }),
  setSingSetting: async () => ({ enabled: false }),
}));

import VoiceSettingsContent from "../../components/settings/VoiceSettingsContent";

beforeEach(() => {
  localStorage.clear();
});

const sliderValue = (name) =>
  Number(screen.getByRole("slider", { name }).getAttribute("aria-valuenow"));

describe("voice defaults", () => {
  it("Settings → Voice shows the values the voice session listens with", () => {
    // SettingsPage seeds its state from readVoiceSettings().
    const settings = readVoiceSettings();
    render(
      <MemoryRouter>
        <VoiceSettingsContent
          voiceSettings={settings}
          availableVoices={[]}
          voiceStatus={null}
          voiceError={null}
          isVoiceLoading={false}
          voiceModelsStatus={null}
          handleVoiceSettingChange={() => {}}
          testVoice={() => {}}
          systemName="Guaardvark"
        />
      </MemoryRouter>
    );
    const engine = new VoiceSessionEngine({ store: useVoiceSessionStore });
    engine.configure({ settings: readVoiceSettings() });

    expect(sliderValue("Speech threshold")).toBe(engine.settings.silenceThreshold);
    expect(sliderValue("Pause that ends a message")).toBe(engine.settings.silenceTimeout);
    expect(sliderValue("Longest single message")).toBe(engine.settings.maxSegmentDuration);
    expect(engine.settings.silenceThreshold).toBe(VOICE_DEFAULTS.silenceThreshold);
    expect(vadConfigFrom(settings).threshold).toBe(VOICE_DEFAULTS.silenceThreshold);
    expect(screen.getByLabelText(/Hey Guaardvark/)).not.toBeChecked();
    expect(engine.settings.wakeWordEnabled).toBe(false);
  });

  it("fills missing and malformed stored values from the defaults", () => {
    localStorage.setItem(
      VOICE_SETTINGS_KEY,
      JSON.stringify({ silenceThreshold: "loud", silenceTimeout: 99999, wakeWordEnabled: "yes", voice: "ryan" })
    );
    const s = readVoiceSettings();
    expect(s.silenceThreshold).toBe(VOICE_DEFAULTS.silenceThreshold);
    expect(s.silenceTimeout).toBe(5000);
    expect(s.wakeWordEnabled).toBe(false);
    expect(s.voice).toBe("ryan");
    expect(normalizeVoiceSettings(null)).toEqual({ ...VOICE_DEFAULTS });
  });

  it("updateVoiceSettings merges, stores and announces", () => {
    const heard = vi.fn();
    window.addEventListener("voiceSettingsChanged", heard);
    updateVoiceSettings({ wakeWordEnabled: true });
    updateVoiceSettings({ silenceTimeout: 2000 });
    window.removeEventListener("voiceSettingsChanged", heard);
    expect(heard).toHaveBeenCalledTimes(2);
    expect(readVoiceSettings()).toMatchObject({ wakeWordEnabled: true, silenceTimeout: 2000 });
  });
});

describe("saved voices", () => {
  const mine = { id: "clone:my-voice.wav", name: "My voice", engine: "chatterbox", available: true };
  const heart = { id: "af_heart", name: "Heart", engine: "kokoro", available: true };
  const piper = { id: "libritts", name: "LibriTTS", engine: "piper-tts", available: true };

  const renderVoices = (voices, voice, onChange = () => {}) =>
    render(
      <MemoryRouter>
        <VoiceSettingsContent
          voiceSettings={{ ...readVoiceSettings(), voice }}
          availableVoices={voices}
          voiceStatus={null}
          voiceError={null}
          isVoiceLoading={false}
          voiceModelsStatus={null}
          handleVoiceSettingChange={onChange}
          testVoice={() => {}}
          systemName="Guaardvark"
        />
      </MemoryRouter>
    );

  it("a saved voice id is clone:<clip>, and saved voices are grouped first", () => {
    expect(isSavedVoiceId("clone:my-voice.wav")).toBe(true);
    expect(isSavedVoiceId("clone:")).toBe(false);
    expect(isSavedVoiceId("af_heart")).toBe(false);
    expect(groupReplyVoices([heart, mine, piper])).toEqual({ saved: [mine], builtIn: [heart, piper] });
  });

  it("only a voice Audio Foundry speaks can be the system voice", () => {
    expect(systemVoiceIdFor(mine)).toBe("clone:my-voice.wav");
    expect(systemVoiceIdFor(heart)).toBe("af_heart");
    expect(systemVoiceIdFor(piper)).toBe("");
    expect(systemVoiceIdFor(undefined)).toBe("");
  });

  it("Settings → Voice lists saved voices under My voices and points to Audio Studio", () => {
    const chosen = vi.fn();
    renderVoices([mine, heart], "af_heart", chosen);
    expect(screen.getByText("My voices")).toBeInTheDocument();
    screen.getByText("My voice").click();
    expect(chosen).toHaveBeenCalledWith("voice", "clone:my-voice.wav");
    expect(screen.getByRole("link", { name: "Audio Studio" })).toHaveAttribute("href", "/audio");
    // Picking a reply voice leaves the system voice alone.
    expect(setSystemVoice).not.toHaveBeenCalled();
  });

  it("a saved voice stays shown, with the reason, while Audio Foundry is stopped", () => {
    const chosen = vi.fn();
    renderVoices([{ ...mine, available: false }, piper], mine.id, chosen);
    screen.getByText("My voice (Audio Foundry is not running)").click();
    expect(chosen).not.toHaveBeenCalled();
    expect(screen.getByText(/which is not running\. Replies are not spoken/)).toBeInTheDocument();
  });

  it("a chosen saved voice that was removed is named, not swapped", () => {
    renderVoices([piper], "clone:gone.wav");
    expect(screen.getByText("gone.wav (no longer saved)")).toBeInTheDocument();
    expect(screen.getByText(/deleted or its consent was withdrawn/)).toBeInTheDocument();
  });
});

describe("persisted activation mode", () => {
  const current = { voiceActivationMode: "handsfree", themeName: "x" };

  it("a browser with the old Listener toggle on opens in Hands-free and drops the old key", () => {
    const merged = mergePersistedAppState({ listenerModeEnabled: true, themeName: "y" }, current);
    expect(merged.voiceActivationMode).toBe("handsfree");
    expect(merged).not.toHaveProperty("listenerModeEnabled");
    expect(merged.themeName).toBe("y");
  });

  it("an explicit mode wins over the old toggle", () => {
    expect(mergePersistedAppState({ listenerModeEnabled: true, voiceActivationMode: "push" }, current).voiceActivationMode).toBe("push");
  });

  it("an unknown stored mode falls back to the default", () => {
    expect(mergePersistedAppState({ voiceActivationMode: "shout" }, { ...current, voiceActivationMode: "toggle" }).voiceActivationMode).toBe("toggle");
  });
});
