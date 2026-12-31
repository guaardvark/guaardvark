import { describe, it, expect } from "vitest";
import { capStepsForHighRes, lipSyncSpeed, speedProfileChoice, stepsFromProfile, stepsTileNote } from "./videoSteps";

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

describe("speedProfileChoice", () => {
  const h3 = { standard, "turbo-8": { ...turbo, lora: "h3-turbo" } };
  const wan = { standard, "lightx2v-4": { label: "Lightning", steps: 4, loras: { unet_high: "hi", unet_low: "lo" } } };
  const row = (id, is_ready) => ({ id, is_ready, install_size_gb: is_ready ? 0 : 1.14 });

  it("renders at standard while the wanted profile's LoRA is not installed", () => {
    const choice = speedProfileChoice({ profiles: h3, wanted: "turbo-8", rows: [row("h3-turbo", false)] });
    expect(choice.active).toBe("standard");
    expect(choice.blocked).toMatchObject({ key: "turbo-8", installed: false, missing: [{ id: "h3-turbo" }], sizeGb: 1.14 });
  });

  it("uses the wanted profile once its LoRA is installed", () => {
    const choice = speedProfileChoice({ profiles: h3, wanted: "turbo-8", rows: [row("h3-turbo", true)] });
    expect(choice).toMatchObject({ active: "turbo-8", blocked: null });
  });

  it("needs both LoRAs of a pair, and names only the missing one", () => {
    const choice = speedProfileChoice({ profiles: wan, wanted: "lightx2v-4", rows: [row("hi", true), row("lo", false)] });
    expect(choice.active).toBe("standard");
    expect(choice.blocked.missing.map((m) => m.id)).toEqual(["lo"]);
  });

  it("marks a missing profile without blocking when standard is picked", () => {
    const choice = speedProfileChoice({ profiles: h3, wanted: "standard", rows: [row("h3-turbo", false)] });
    expect(choice).toMatchObject({ active: "standard", blocked: null });
    expect(choice.options.map((o) => o.installed)).toEqual([true, false]);
  });

  it("keeps the wanted profile while the model list is unknown", () => {
    expect(speedProfileChoice({ profiles: h3, wanted: "turbo-8", rows: [] })).toMatchObject({ active: "turbo-8", blocked: null });
  });

  it("is empty on a model without profiles", () => {
    expect(speedProfileChoice({ profiles: null, wanted: "turbo-8" })).toEqual({ options: [], active: null, blocked: null });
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
  const rows = (installed, more = {}) => [
    { id: "talker", capabilities: { default_steps: 20, full_render: { steps: 25 }, redraw: { width: 1280, height: 720 },
      speed_profiles: { fast: { label: "Lightning (4 steps, a LoRA)", steps: 4, lora: "fast-lora" }, standard }, ...more } },
    { id: "fast-lora", is_ready: installed },
  ];

  it("is Quick until something else is picked, or its LoRA is missing", () => {
    expect(lipSyncSpeed({ rows: rows(true), modelId: "talker" }))
      .toMatchObject({ quality: "quick", profile: "fast", steps: 4, explicit: false, cinema: false, size: "832×480" });
    expect(lipSyncSpeed({ rows: rows(false), modelId: "talker", speed: "fast" }))
      .toMatchObject({ quality: "full", profile: "standard", steps: 25, explicit: true });
  });

  it("renders Full and Cinema at the full steps, or the ones typed", () => {
    const at = (speed, steps = "") => lipSyncSpeed({ rows: rows(true), modelId: "talker", speed, steps });
    expect(at("standard")).toMatchObject({ steps: 25, explicit: true, cinema: false, size: "832×480" });
    expect(at("cinema")).toMatchObject({ profile: "standard", steps: 25, explicit: true, cinema: true, size: "1280×720" });
    expect(at("cinema", "30")).toMatchObject({ steps: 30, explicit: true });
    expect(at("fast", "30")).toMatchObject({ steps: 4, explicit: false });
  });

  it("offers Cinema only on a model that can draw a take larger", () => {
    const shown = lipSyncSpeed({ rows: rows(true, { redraw: null }), modelId: "talker", speed: "cinema" });
    expect(shown.options.map((o) => o.quality)).toEqual(["quick", "full"]);
    expect(shown.cinema).toBe(false);
  });

  it("stands empty until the models are listed", () => {
    expect(lipSyncSpeed({ modelId: "talker" })).toMatchObject({ options: [], speed: "", steps: null });
  });
});
