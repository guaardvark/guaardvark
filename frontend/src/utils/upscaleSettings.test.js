import { describe, expect, it } from "vitest";
import { upscaledSize } from "./upscaleSettings";

const photo = { width: 400, height: 300 };
const size = (settings, own, max) => upscaledSize(photo, { scale: "", twoPass: false, ...settings }, own, max);

describe("the size an upscale ends at", () => {
  it("is the model's own, squared by a second pass", () => {
    expect(size({}, 4).size).toEqual({ width: 1600, height: 1200 });
    expect(size({}, 2).size).toEqual({ width: 800, height: 600 });
    expect(size({ twoPass: true }, 4).size).toEqual({ width: 6400, height: 4800 });
  });
  it("is the size asked for, whatever the model makes on the way", () => {
    expect(size({ scale: "3" }, 4).size).toEqual({ width: 1200, height: 900 });
    expect(size({ scale: "3", twoPass: true }, 4).size).toEqual({ width: 1200, height: 900 });
  });
  it("is not named for a model that does not say its own", () => {
    expect(size({}, null).size).toBeNull();
    expect(size({ scale: "2" }, null).size).toEqual({ width: 800, height: 600 });
  });
  it("is too large by what the model makes, not by what is asked for", () => {
    const max = 400 * 300 * 16;
    expect(size({ scale: "2" }, 4, max).tooLarge).toBe(false);
    expect(size({ scale: "2", twoPass: true }, 4, max).tooLarge).toBe(true);
  });
});
