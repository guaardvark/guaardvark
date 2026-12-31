import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import voiceService from "../../../api/voiceService";
import VoiceChatPopup from "../VoiceChatPopup";

// The browser's analyser is the only stand-in: 256 bands of 0 to 255.
let bands;
let frames;
const nextFrame = () => act(() => frames.splice(0).forEach((run) => run()));

const play = (loudness) => {
  bands = new Uint8Array(256).fill(loudness);
  voiceService.isTTSPlaying = true;
  voiceService.ttsAnalyzer = {
    analyzer: { getByteFrequencyData: (out) => out.set(bands) },
    dataArray: new Uint8Array(256),
  };
};

const show = (props = {}) =>
  render(<VoiceChatPopup open onClose={() => {}} isListening onToggleListening={() => {}} waveformActive {...props} />);

beforeEach(() => {
  frames = [];
  vi.stubGlobal("requestAnimationFrame", (run) => frames.push(run));
  vi.stubGlobal("cancelAnimationFrame", () => {});
});

afterEach(() => {
  voiceService.isTTSPlaying = false;
  voiceService.ttsAnalyzer = null;
  vi.unstubAllGlobals();
});

const bars = (container) =>
  [...container.querySelectorAll("div")]
    .map((el) => getComputedStyle(el))
    .filter((css) => css.width === "3px")
    .map((css) => css.height);

describe("VoiceChatPopup", () => {
  it("draws the loudness of the reply being played", () => {
    const { container } = show();
    play(204);
    nextFrame();
    expect(screen.getByText("AI Speaking")).toBeInTheDocument();
    expect(bars(container)).toEqual(new Array(40).fill("80%"));

    bands.fill(51);
    nextFrame();
    expect(bars(container)).toEqual(new Array(40).fill("20%"));
  });

  it("does not say the AI speaks while a recording is only being transcribed", () => {
    show({ processingQueue: 2 });
    nextFrame();
    expect(screen.queryByText("AI Speaking")).not.toBeInTheDocument();
  });

  it("goes back to the microphone when the reply ends", () => {
    show();
    play(204);
    nextFrame();
    voiceService.isTTSPlaying = false;
    nextFrame();
    expect(screen.queryByText("AI Speaking")).not.toBeInTheDocument();
  });
});
