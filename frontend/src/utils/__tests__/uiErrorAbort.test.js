import { describe, it, expect } from "vitest";
import { formatUiError } from "../uiError";

describe("a request that was given up on", () => {
  it("is said as a timeout, not in the browser's own words", () => {
    const words = formatUiError(new DOMException("signal is aborted without reason", "AbortError"));
    expect(words).toMatch(/timed out/i);
  });
});
