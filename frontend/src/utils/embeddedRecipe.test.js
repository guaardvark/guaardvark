import { describe, expect, it } from "vitest";
import { matchModelId, nearestAspect, nearestDuration, nearestSize, recipeLabel, splitLoras } from "./embeddedRecipe";

const ASPECTS = { "16:9": { ratio: 16 / 9 }, "9:16": { ratio: 9 / 16 }, "1:1": { ratio: 1 } };
const SIZES = { small: { baseSize: 512 }, large: { baseSize: 720 }, hd: { baseSize: 1280 } };
const DURATIONS = { short: { duration_frames: 49 }, long: { duration_frames: 97 } };

describe("embedded recipe form mapping", () => {
  it("matches a size to the nearest aspect, either orientation", () => {
    expect(nearestAspect(1280, 720, ASPECTS)).toBe("16:9");
    expect(nearestAspect(480, 832, ASPECTS)).toBe("9:16");
    expect(nearestAspect(1024, 1024, ASPECTS)).toBe("1:1");
    expect(nearestAspect(0, 720, ASPECTS)).toBeNull();
  });

  it("matches the long side to a size preset", () => {
    expect(nearestSize(1280, 720, SIZES)).toBe("hd");
    expect(nearestSize(480, 832, SIZES)).toBe("large");
    expect(nearestSize(undefined, 720, SIZES)).toBeNull();
  });

  it("matches a frame count to the nearest length", () => {
    expect(nearestDuration(81, DURATIONS)).toBe("long");
    expect(nearestDuration(49, DURATIONS)).toBe("short");
    expect(nearestDuration(null, DURATIONS)).toBeNull();
  });

  it("separates the LoRAs this install has from the ones it lacks", () => {
    const recipe = { loras: [{ name: "user-a", strength: 0.8 }, { name: "user-gone" }] };
    const { found, missing } = splitLoras(recipe, [{ id: "user-a" }, { id: "user-b" }]);
    expect(found).toEqual([{ name: "user-a", strength: 0.8 }]);
    expect(missing).toEqual([{ name: "user-gone" }]);
    expect(splitLoras({}, [])).toEqual({ found: [], missing: [] });
  });

  it("finds a model by id or by its repository path", () => {
    const rows = [{ id: "zimage-turbo", path: "Tongyi-MAI/Z-Image-Turbo" }, { id: "moss-image" }];
    expect(matchModelId("moss-image", rows)).toBe("moss-image");
    expect(matchModelId("Tongyi-MAI/Z-Image-Turbo", rows)).toBe("zimage-turbo");
    expect(matchModelId("not-here", rows)).toBeNull();
    expect(matchModelId(undefined, rows)).toBeNull();
  });

  it("labels a recipe by its prompt, shortened", () => {
    expect(recipeLabel({ prompt: "a  short\nprompt" })).toBe("a short prompt");
    expect(recipeLabel({ prompt: "x".repeat(80) }, 10)).toBe(`${"x".repeat(10)}…`);
    expect(recipeLabel({ model: "zimage" })).toBe("zimage");
  });
});
