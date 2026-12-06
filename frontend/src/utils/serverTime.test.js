import { describe, it, expect } from "vitest";

import { parseServerTime } from "./serverTime";

describe("parseServerTime", () => {
  it("reads an offset the backend sends", () => {
    expect(parseServerTime("2026-07-01T06:00:00-04:00").toISOString()).toBe("2026-07-01T10:00:00.000Z");
    expect(parseServerTime("2026-07-01T10:00:00.000Z").toISOString()).toBe("2026-07-01T10:00:00.000Z");
    expect(parseServerTime("2026-07-01T12:00:00.123456+02:00").toISOString()).toBe("2026-07-01T10:00:00.123Z");
  });

  it("never appends a second zone to a value that has one", () => {
    expect(parseServerTime("2026-07-01T06:00:00-04:00", "utc").toISOString()).toBe("2026-07-01T10:00:00.000Z");
    expect(parseServerTime("2026-07-01 06:00:00-04:00", "utc").toISOString()).toBe("2026-07-01T10:00:00.000Z");
  });

  it("reads a value without an offset in the convention named", () => {
    expect(parseServerTime("2026-07-01T10:00:00", "utc").toISOString()).toBe("2026-07-01T10:00:00.000Z");
    expect(parseServerTime("2026-07-01T10:00:00").getTime()).toBe(new Date(2026, 6, 1, 10, 0, 0).getTime());
  });

  it("gives null for a missing or unreadable value", () => {
    expect(parseServerTime(null)).toBeNull();
    expect(parseServerTime("")).toBeNull();
    expect(parseServerTime("soon")).toBeNull();
  });
});
