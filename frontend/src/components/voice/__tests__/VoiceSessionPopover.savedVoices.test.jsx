import React from "react";
import { describe, it, expect, beforeEach, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { VOICE_SETTINGS_KEY, readVoiceSettings } from "../../../config/voiceDefaults";

const voiceContext = { availableVoices: [], voiceEngine: "kokoro", defaultVoice: "af_heart" };
vi.mock("../../../contexts/VoiceSessionContext", async () => {
  const store = await import("../../../stores/useVoiceSessionStore");
  return {
    useVoiceSession: () => ({ clearError: () => {}, start: () => {}, stop: () => {}, stopSpeaking: () => {} }),
    useVoiceSessionState: (selector) => store.useVoiceSessionStore(selector),
  };
});
vi.mock("../../../contexts/VoiceContext", () => ({ useVoice: () => voiceContext }));
// Picking a reply voice is for this browser only: no request may follow it.
const fetchSpy = vi.fn();

import VoiceSessionPopover from "../VoiceSessionPopover";

const mine = { id: "clone:my-voice.wav", name: "My voice", engine: "chatterbox", available: true };
const heart = { id: "af_heart", name: "Heart", engine: "kokoro", available: true };

const openChooser = (voices, storedVoice) => {
  voiceContext.availableVoices = voices;
  localStorage.setItem(VOICE_SETTINGS_KEY, JSON.stringify({ voice: storedVoice }));
  render(
    <MemoryRouter>
      <VoiceSessionPopover anchorEl={document.body} open onClose={() => {}} />
    </MemoryRouter>
  );
  fireEvent.mouseDown(screen.getByRole("combobox"));
  return within(screen.getByRole("listbox"));
};

beforeEach(() => {
  localStorage.clear();
  fetchSpy.mockClear();
  vi.stubGlobal("fetch", fetchSpy);
});

describe("VoiceSessionPopover saved voices", () => {
  it("lists saved voices first, and choosing one changes this browser only", () => {
    const list = openChooser([mine, heart], "af_heart");
    // MUI gives the group headings the option role too.
    const options = list.getAllByRole("option").map((o) => o.textContent);
    expect(options).toEqual(["My voices", "My voice", "Built-in voices", "Heart"]);

    fireEvent.click(list.getByText("My voice"));
    expect(readVoiceSettings().voice).toBe(mine.id);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("keeps a chosen saved voice, with the reason, while Audio Foundry is stopped", () => {
    const list = openChooser([{ ...mine, available: false }, heart], mine.id);
    const stopped = list.getByRole("option", { name: "My voice (Audio Foundry is not running)" });
    expect(stopped).toHaveAttribute("aria-disabled", "true");
    expect(stopped).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText(/which is not running\. Replies are not spoken/)).toBeInTheDocument();
    expect(readVoiceSettings().voice).toBe(mine.id);
  });

  it("names a chosen saved voice that was removed instead of showing another", () => {
    const list = openChooser([heart], "clone:gone.wav");
    expect(list.getByRole("option", { name: "gone.wav (no longer saved)" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText(/deleted or its consent was withdrawn/)).toBeInTheDocument();
  });
});
