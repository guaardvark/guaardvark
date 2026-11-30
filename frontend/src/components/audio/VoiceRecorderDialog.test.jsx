import { describe, expect, it } from "vitest";
import en from "../../locales/en/audio.json";
import { CLIPPED_PEAK, MIN_S, QUIET_PEAK, takeProblem } from "./VoiceRecorderDialog";

describe("takeProblem", () => {
  it("accepts a take that is long and loud enough", () => {
    expect(takeProblem({ durationS: MIN_S, peak: 0.4 })).toBeNull();
    expect(takeProblem(null)).toBeNull();
  });

  it("names the one thing wrong with a take", () => {
    expect(takeProblem({ durationS: MIN_S - 0.1, peak: 0.4 })).toBe("short");
    expect(takeProblem({ durationS: 10, peak: QUIET_PEAK / 2 })).toBe("quiet");
    expect(takeProblem({ durationS: 10, peak: CLIPPED_PEAK })).toBe("clipped");
  });

  it("has a message for every problem and microphone error", () => {
    expect(Object.keys(en.recorder.problem).sort()).toEqual(["clipped", "quiet", "short"]);
    expect(Object.keys(en.recorder.error).sort()).toEqual(["denied", "failed", "no-microphone", "unsupported"]);
  });
});
