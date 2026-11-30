import React from "react";
import { MemoryRouter } from "react-router-dom";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SpeakLineDialog from "./SpeakLineDialog";
import { speakLineInSavedVoice } from "../../api/audioFoundryService";
import { fetchSavedVoiceClips } from "./videoGenPage";

vi.mock("../../api/audioFoundryService", () => ({ speakLineInSavedVoice: vi.fn() }));
vi.mock("./videoGenPage", async (original) => ({ ...(await original()), fetchSavedVoiceClips: vi.fn() }));

const VOICE = { filename: "my-voice.wav", display_name: "My voice", voice_id: "clone:my-voice.wav", consented: true };

const open = (props = {}) => {
  const onSpoken = vi.fn();
  render(
    <MemoryRouter>
      <SpeakLineDialog open onClose={() => {}} clipSeconds={5} guide={null} onSpoken={onSpoken} {...props} />
    </MemoryRouter>,
  );
  return onSpoken;
};

const speak = async (line) => {
  fireEvent.change(await screen.findByLabelText("Line to speak"), { target: { value: line } });
  fireEvent.click(screen.getByRole("button", { name: "Speak it" }));
};

describe("SpeakLineDialog", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    fetchSavedVoiceClips.mockResolvedValue([VOICE]);
  });

  it("points to Audio Studio when no voice is saved", async () => {
    fetchSavedVoiceClips.mockResolvedValue([]);
    open();
    expect(await screen.findByRole("link", { name: "Audio Studio" })).toHaveAttribute("href", "/audio");
    expect(screen.queryByLabelText("Line to speak")).toBeNull();
  });

  it("sets the recording as the guide by its document id and says what the clip drops", async () => {
    speakLineInSavedVoice.mockResolvedValue({ path: "/out/a.wav", document_id: 41, duration_s: 6.5 });
    const onSpoken = open();
    await speak("Good evening, everyone.");
    await waitFor(() => expect(onSpoken).toHaveBeenCalledWith({
      path: "41", name: "Spoken line (My voice)", spoken: true,
    }));
    expect(speakLineInSavedVoice).toHaveBeenCalledWith(expect.objectContaining({
      text: "Good evening, everyone.", voiceId: "clone:my-voice.wav",
    }));
    expect(screen.getByText(/Recording 6\.5 s; the clip is 5\.0 s\. .* last 1\.5 s of the line are not performed/))
      .toBeInTheDocument();
  });

  it("shows a refusal as it was returned and sets no guide", async () => {
    speakLineInSavedVoice.mockRejectedValue(new Error("Voice clip 'my-voice.wav' cannot be cloned: no consent has been recorded for it."));
    const onSpoken = open();
    await speak("Hello");
    expect(await screen.findByText(/cannot be cloned: no consent has been recorded/)).toBeInTheDocument();
    expect(onSpoken).not.toHaveBeenCalled();
  });
});
