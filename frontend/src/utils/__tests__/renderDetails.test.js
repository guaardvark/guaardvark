import { describe, it, expect } from "vitest";
import i18n from "../../i18n";
import { renderDetailsParts } from "../renderDetails";

const t = (key, opts) => i18n.t(key, opts);
const NAMES = { "flux3-klein": "FLUX 3 Image Klein" };
const modelName = (id) => NAMES[id] || id;

describe("renderDetailsParts (#691)", () => {
  it("builds the line from a FLUX 3 Klein result", () => {
    const meta = { model_used: "flux3-klein", dimensions: "1024x1024", steps: 15, guidance: 1.0, seed_used: 4117345930 };
    expect(renderDetailsParts(meta, 51.29, { modelName, t }).join(" · ")).toBe(
      "FLUX 3 Image Klein · 1024×1024 · 15 steps · guidance 1 · seed 4117345930 · 51 s",
    );
  });

  it("leaves out what an older result does not have", () => {
    expect(renderDetailsParts({ model_used: "zimage-turbo", seed_used: 7 }, undefined, { modelName, t })).toEqual([
      "zimage-turbo",
      "seed 7",
    ]);
    expect(renderDetailsParts(undefined, 0, { modelName, t })).toEqual([]);
  });

  it("says one step and keeps a tenth under ten seconds", () => {
    expect(renderDetailsParts({ steps: 1 }, 4.26, { modelName, t })).toEqual(["1 step", "4.3 s"]);
  });

  it("keeps a guidance of 0 and a seed of 0", () => {
    expect(renderDetailsParts({ guidance: 0, seed_used: 0 }, null, { modelName, t })).toEqual(["guidance 0", "seed 0"]);
  });
});
