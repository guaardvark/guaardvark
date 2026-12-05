import React from "react";
import { render } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";

vi.mock("./UnifiedWaveform", () => ({ default: () => null }));

import WaveformPlayer from "./WaveformPlayer";

describe("WaveformPlayer", () => {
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
});
