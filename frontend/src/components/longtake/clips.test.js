import { describe, it, expect } from "vitest";
import { clipLabelKey, lengthText, makeCount, needsConfirm, sizeText } from "./clips";

describe("clip-by-clip take helpers", () => {
  it("counts the clips Make clips would make", () => {
    expect(makeCount({ clips: { total: 5, ready: 2, to_make: 2, out_of_date: 1, failed: 0 } })).toBe(3);
    expect(makeCount({ clips: { total: 5, ready: 3, to_make: 0, out_of_date: 1, failed: 1 } })).toBe(2);
    expect(makeCount({})).toBe(0);
  });

  it("writes a take's length as minutes and seconds", () => {
    expect(lengthText({ duration_s: 125 })).toBe("2:05");
    expect(lengthText({ duration_s: 25 })).toBe("0:25");
    expect(lengthText({ duration_s: 1200 })).toBe("20:00");
  });

  it("names each clip state with a label a person reads", () => {
    expect(clipLabelKey("ready")).toBe("longTake.clips.state.ready");
    expect(clipLabelKey("out_of_date")).toBe("longTake.clips.state.needsRemaking");
    expect(clipLabelKey("not_made")).toBe("longTake.clips.state.notMade");
    expect(clipLabelKey("making")).toBe("longTake.clips.state.making");
    expect(clipLabelKey("failed")).toBe("longTake.clips.state.failed");
    expect(clipLabelKey("waiting_picture")).toBe("longTake.clips.state.pictureNotMade");
    expect(clipLabelKey("something new")).toBe("longTake.clips.state.notMade");
  });

  it("asks before a change that would remake clips, and only then", () => {
    expect(needsConfirm({ clips_to_remake: [0, 1], pictures_to_remake: [] })).toBe(true);
    expect(needsConfirm({ clips_to_remake: [], pictures_to_remake: [2] })).toBe(true);
    expect(needsConfirm({ clips_to_remake: [], pictures_to_remake: [] })).toBe(false);
    expect(needsConfirm(null)).toBe(false);
  });

  it("writes disk use in megabytes or gigabytes", () => {
    expect(sizeText(52 * 1024 * 1024)).toBe("52 MB");
    expect(sizeText(1.5 * 1024 ** 3)).toBe("1.5 GB");
    expect(sizeText(0)).toBe("0 MB");
  });
});
