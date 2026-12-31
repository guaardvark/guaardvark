import React from "react";
import { describe, it, expect, beforeEach, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

const listAudioDocuments = vi.fn();
vi.mock("../../api/videoOverlayService", () => ({
  listAudioDocuments: (...args) => listAudioDocuments(...args),
}));

import AudioTracks, { trackKind, trackName } from "./AudioTracks";

// Shaped like the audio-library route's rows (docs 494, 400 and a Kokoro line).
const SONG = { id: 494, filename: "Tell Me of Christmas r1 s55.wav", uploaded_at: "2026-12-21T19:54:47-05:00", metadata: { backend: "ace_step_1.5_turbo", title: "Tell Me of Christmas r1 s55", requested_duration_s: 160 } };
const SOUND = { id: 400, filename: "c58c48fa25f54522be45cb50dcd9fe84.wav", uploaded_at: "2026-12-20T10:00:00-05:00", metadata: { backend: "stable_audio_3_medium", prompt: "Vintage manual typewriter carriage return", requested_duration_s: 4 } };
const LINE = { id: 300, filename: "3f2a9c0d1e4b5a6978c0d1e2f3a4b5c6.wav", uploaded_at: "2026-12-19T10:00:00-05:00", metadata: { backend: "kokoro", text: "[yell]Get me a muffin recipe![/yell]" } };
const UPLOAD = { id: 200, filename: "my demo.wav", uploaded_at: "2026-12-18T10:00:00-05:00", metadata: {} };

beforeEach(() => {
  listAudioDocuments.mockReset();
  listAudioDocuments.mockResolvedValue([SONG, SOUND, LINE, UPLOAD]);
});

describe("trackKind and trackName", () => {
  it("files each track under the tab that made it and leaves out audio not made here", () => {
    expect(trackKind(SONG.metadata)).toBe("music");
    expect(trackKind({ source: "music_generation" })).toBe("music");
    expect(trackKind(SOUND.metadata)).toBe("fx");
    expect(trackKind(LINE.metadata)).toBe("voice");
    expect(trackKind(UPLOAD.metadata)).toBeNull();
  });

  it("names a track by its title, else a readable file name, else what was asked for without markup", () => {
    expect(trackName(SONG)).toBe("Tell Me of Christmas r1 s55");
    expect(trackName(SOUND)).toBe("Vintage manual typewriter carriage return");
    expect(trackName(LINE)).toBe("Get me a muffin recipe!");
    expect(trackName(UPLOAD)).toBe("my demo");
  });
});

describe("AudioTracks", () => {
  it("lists the open tab's tracks, opens one and adjusts one", async () => {
    const onOpen = vi.fn();
    const onAdjust = vi.fn();
    render(<AudioTracks tab={1} onOpen={onOpen} onAdjust={onAdjust} />);
    fireEvent.click(await screen.findByText("Tell Me of Christmas r1 s55"));
    expect(onOpen).toHaveBeenCalledWith(SONG);
    expect(screen.queryByText("Vintage manual typewriter carriage return")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Adjust" }));
    expect(onAdjust).toHaveBeenCalledWith(SONG);
  });

  it("says what will appear when a tab has nothing yet", async () => {
    listAudioDocuments.mockResolvedValue([UPLOAD]);
    render(<AudioTracks tab={2} onOpen={() => {}} />);
    expect(await screen.findByText("Sounds you make appear here.")).toBeTruthy();
  });

  it("says the list failed and offers another try", async () => {
    listAudioDocuments.mockRejectedValueOnce(new Error("Network Error"));
    render(<AudioTracks tab={1} onOpen={() => {}} />);
    expect(await screen.findByText("The tracks could not be loaded: Network Error")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Tell Me of Christmas r1 s55")).toBeTruthy();
  });
});
