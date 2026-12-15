import { describe, it, expect } from "vitest";
import { JOIN_KEYS, joinDraft, joinValue, joinsChanged } from "./joinSettings";

const RANGES = {
  pin_strength: { min: 0.05, max: 1, off: 1, whole: false },
  pin_strength_low: { min: 0, max: 1, off: null, whole: false },
  pin_lead_frames: { min: 0, max: 3, off: 0, whole: true },
  detail_sigma: { min: 0, max: 48, off: 0, whole: false },
};

describe("joinValue", () => {
  it("reads a number inside the range", () => {
    expect(joinValue("0.6", RANGES.pin_strength)).toBe(0.6);
    expect(joinValue(" 2 ", RANGES.pin_lead_frames)).toBe(2);
    expect(joinValue("0", RANGES.pin_strength_low)).toBe(0);
  });

  it("answers null for an empty field", () => {
    expect(joinValue("", RANGES.pin_strength_low)).toBeNull();
    expect(joinValue("   ", RANGES.pin_strength)).toBeNull();
    expect(joinValue(undefined, RANGES.pin_strength)).toBeNull();
  });

  it("answers undefined for text it cannot use", () => {
    expect(joinValue("soft", RANGES.pin_strength)).toBeUndefined();
    expect(joinValue("0", RANGES.pin_strength)).toBeUndefined();
    expect(joinValue("1.5", RANGES.pin_strength)).toBeUndefined();
    expect(joinValue("1.5", RANGES.pin_lead_frames)).toBeUndefined();
  });
});

describe("joinDraft", () => {
  it("shows an unset value as empty", () => {
    expect(joinDraft(null)).toBe("");
    expect(joinDraft(undefined)).toBe("");
    expect(joinDraft(0)).toBe("0");
    expect(joinDraft(0.6)).toBe("0.6");
  });
});

describe("joinsChanged", () => {
  it("counts nothing on a take that carries no join settings", () => {
    expect(joinsChanged({}, RANGES)).toBe(0);
    expect(joinsChanged(undefined, RANGES)).toBe(0);
    expect(joinsChanged({ pin_strength: 1, pin_strength_low: null, pin_lead_frames: 0, detail_sigma: 0 }, RANGES)).toBe(0);
  });

  it("counts each setting away from off, among those the backend offers", () => {
    expect(joinsChanged({ pin_strength: 0.6, pin_strength_low: 0, detail_sigma: 12 }, RANGES)).toBe(3);
    expect(joinsChanged({ join_repair_frames: 2 }, RANGES)).toBe(0);
  });

  it("knows every key the backend may offer", () => {
    expect(Object.keys(RANGES).every((key) => JOIN_KEYS.includes(key))).toBe(true);
  });
});
