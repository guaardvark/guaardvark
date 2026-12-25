import { describe, it, expect } from "vitest";
import { capStepsForHighRes, lipSyncSpeed, stepsFromProfile, stepsTileNote } from "./videoSteps";

const turbo = { label: "Turbo (8 steps)", steps: 8, min_steps: 8 };
const standard = { label: "Standard (20 steps)", steps: 20, min_steps: 20 };

describe("stepsFromProfile", () => {
  it("fixes the count when the active profile declares its steps", () => {
    expect(stepsFromProfile({ profileSpec: turbo })).toEqual({ fixed: true, steps: 8, label: "Turbo (8 steps)" });
    expect(stepsFromProfile({ profileSpec: standard }).steps).toBe(20);
  });

  it("adds the count to a label that does not carry it", () => {
    expect(stepsFromProfile({ profileSpec: { label: "Lightning", steps: 4 } }).label).toBe("Lightning (4 steps)");
    expect(stepsFromProfile({ profileSpec: { steps: 4 } }).label).toBe("speed profile (4 steps)");
  });

  it("leaves the chips live on a model without profiles", () => {
    expect(stepsFromProfile({ profileSpec: null }).fixed).toBe(false);
    expect(stepsFromProfile({}).fixed).toBe(false);
    expect(stepsFromProfile({ profileSpec: { label: "x" } }).fixed).toBe(false);
  });

  it("yields to a step count typed in Advanced", () => {
    expect(stepsFromProfile({ profileSpec: turbo, stepsTyped: true }).fixed).toBe(false);
  });
});

describe("capStepsForHighRes", () => {
  it("holds a preset to 30 when the model's floor is lower or undeclared", () => {
    expect(capStepsForHighRes({ steps: 50, minSteps: 20 })).toBe(30);
    expect(capStepsForHighRes({ steps: 50 })).toBe(30);
    expect(capStepsForHighRes({ steps: 25, minSteps: 20 })).toBe(25);
  });

  it("never goes below the model's declared floor", () => {
    expect(capStepsForHighRes({ steps: 50, minSteps: 50 })).toBe(50);
    expect(capStepsForHighRes({ steps: 60, minSteps: 50 })).toBe(50);
  });

  it("keeps a typed count", () => {
    expect(capStepsForHighRes({ steps: 80, minSteps: 50, stepsTyped: true })).toBe(80);
    expect(capStepsForHighRes({ steps: 12, minSteps: 50, stepsTyped: true })).toBe(12);
  });
});

describe("stepsTileNote", () => {
  const fixed = stepsFromProfile({ profileSpec: turbo });
  const free = stepsFromProfile({ profileSpec: null });

  it("names the profile when it sets the steps", () => {
    expect(stepsTileNote({ lowVramClamp: false, profile: fixed, presetLabel: "Fast" })).toBe("set by Turbo (8 steps)");
  });

  it("names the quality chip otherwise", () => {
    expect(stepsTileNote({ lowVramClamp: false, profile: free, presetLabel: "Fast" })).toBe("Fast");
    expect(stepsTileNote({ lowVramClamp: false, profile: free })).toBe("preset");
  });

  it("says Low VRAM clamp only when the clamp applies", () => {
    expect(stepsTileNote({ lowVramClamp: true, profile: free, presetLabel: "Fast" })).toBe("Low VRAM clamp");
    expect(stepsTileNote({ lowVramClamp: false, profile: free, presetLabel: "Fast" })).not.toBe("Low VRAM clamp");
  });
});

describe("lipSyncSpeed", () => {
  const rows = (installed) => [
    { id: "talker", capabilities: { default_steps: 20, speed_profiles: {
      fast: { label: "Lightning (4 steps, a LoRA)", steps: 4, lora: "fast-lora" }, standard } } },
    { id: "fast-lora", is_ready: installed },
  ];

  it("is Lightning until something else is picked, or its LoRA is missing", () => {
    expect(lipSyncSpeed({ rows: rows(true), modelId: "talker" })).toMatchObject({ speed: "fast", steps: 4, typed: false });
    expect(lipSyncSpeed({ rows: rows(false), modelId: "talker", speed: "fast" })).toMatchObject({ speed: "standard", steps: 20 });
  });

  it("takes typed steps for the standard profile only", () => {
    const at = (speed) => lipSyncSpeed({ rows: rows(true), modelId: "talker", speed, steps: "25" });
    expect(at("standard")).toMatchObject({ steps: 25, typed: true, label: "Standard (25 steps)" });
    expect(at("fast")).toMatchObject({ steps: 4, typed: false });
  });

  it("stands empty until the models are listed", () => {
    expect(lipSyncSpeed({ modelId: "talker" })).toMatchObject({ options: [], speed: "", steps: null });
  });
});
