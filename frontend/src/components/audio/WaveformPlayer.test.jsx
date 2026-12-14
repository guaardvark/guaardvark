import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, it, expect, vi, afterEach } from "vitest";

vi.mock("./UnifiedWaveform", () => ({ default: () => null }));

import WaveformPlayer from "./WaveformPlayer";

const CANNOT_PLAY = "This file could not be played in the browser. Download it to play it elsewhere.";
const playButton = () => screen.getByTestId("PlayArrowIcon").closest("button");

describe("WaveformPlayer", () => {
  afterEach(() => vi.restoreAllMocks());

  it("moves the slider without MUI's slide transition", () => {
    // The value changes on every animation frame; a 150 ms transition that
    // restarts each frame kept the thumb in place while the song played.
    const { container } = render(<WaveformPlayer src="/song.flac" duration={120} onDownload={() => {}} />);
    for (const part of [".MuiSlider-thumb", ".MuiSlider-track"]) {
      const el = container.querySelector(part);
      expect(el).not.toBeNull();
      expect(getComputedStyle(el).transition).toBe("none");
    }
  });

  it("goes back to Play and says so when the browser cannot play the file", async () => {
    vi.spyOn(HTMLMediaElement.prototype, "play").mockRejectedValue(
      Object.assign(new Error("no supported source"), { name: "NotSupportedError" }),
    );
    render(<WaveformPlayer src="/song.mp3" duration={120} onDownload={() => {}} />);
    await act(async () => fireEvent.click(playButton()));
    expect(screen.getByTestId("PlayArrowIcon")).toBeInTheDocument();
    expect(screen.getByText(CANNOT_PLAY)).toBeInTheDocument();
  });

  it("treats a pause before playback began as no failure", async () => {
    vi.spyOn(HTMLMediaElement.prototype, "play").mockRejectedValue(
      Object.assign(new Error("interrupted by pause"), { name: "AbortError" }),
    );
    render(<WaveformPlayer src="/song.mp3" duration={120} onDownload={() => {}} />);
    await act(async () => fireEvent.click(playButton()));
    expect(screen.getByTestId("PlayArrowIcon")).toBeInTheDocument();
    expect(screen.queryByText(CANNOT_PLAY)).not.toBeInTheDocument();
  });

  it("starts a new song stopped", async () => {
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    const { rerender } = render(<WaveformPlayer src="/a.wav" duration={120} onDownload={() => {}} />);
    await act(async () => fireEvent.click(playButton()));
    expect(screen.getByTestId("PauseIcon")).toBeInTheDocument();
    rerender(<WaveformPlayer src="/b.mp3" duration={90} onDownload={() => {}} />);
    expect(screen.getByTestId("PlayArrowIcon")).toBeInTheDocument();
  });

  it("holds the download button while a download starts and frees it after a failure", async () => {
    let fail;
    const onDownload = vi.fn(() => new Promise((_, reject) => { fail = reject; }));
    render(<WaveformPlayer src="/song.wav" duration={120} onDownload={onDownload} />);
    const button = screen.getByRole("button", { name: "Download" });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(onDownload).toHaveBeenCalledTimes(1);
    expect(onDownload).toHaveBeenCalledWith("/song.wav");
    expect(button).toBeDisabled();
    await act(async () => fail(new Error("HTTP 404")));
    expect(button).toBeEnabled();
  });
});
