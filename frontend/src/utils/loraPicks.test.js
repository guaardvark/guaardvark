import { describe, it, expect } from "vitest";
import { readStrength, togglePick, uniquePicks } from "./loraPicks";

describe("uniquePicks", () => {
  it("keeps the first pick of each LoRA and drops rows without an id", () => {
    expect(uniquePicks([{ id: "a", strength: 0.5 }, { id: "b" }, { id: "a", strength: 1.5 }, {}, null])).toEqual([
      { id: "a", strength: 0.5 },
      { id: "b" },
    ]);
    expect(uniquePicks(undefined)).toEqual([]);
  });
});

describe("togglePick", () => {
  it("adds a LoRA once, however often it is turned on", () => {
    const once = togglePick([], "a", true);
    expect(togglePick(once, "a", true)).toEqual([{ id: "a" }]);
  });

  it("keeps the strength of a LoRA already on", () => {
    expect(togglePick([{ id: "a", strength: 1.2 }], "a", true)).toEqual([{ id: "a", strength: 1.2 }]);
  });

  it("removes every pick of a LoRA turned off", () => {
    expect(togglePick([{ id: "a" }, { id: "b" }, { id: "a" }], "a", false)).toEqual([{ id: "b" }]);
  });
});

describe("readStrength", () => {
  it("reads empty as the LoRA's own strength", () => {
    expect(readStrength("  ", 2)).toEqual({ valid: true, value: null });
  });

  it("holds a strength above the maximum at the maximum", () => {
    expect(readStrength("3", 2)).toEqual({ valid: true, value: 2 });
    expect(readStrength("0.8", 2)).toEqual({ valid: true, value: 0.8 });
  });

  it("refuses zero, a negative and text", () => {
    expect(readStrength("0", 2).valid).toBe(false);
    expect(readStrength("-1", 2).valid).toBe(false);
    expect(readStrength("strong", 2).valid).toBe(false);
  });
});
