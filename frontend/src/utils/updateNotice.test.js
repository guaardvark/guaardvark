import { describe, it, expect } from "vitest";
import { SEEN_VERSION_KEY, isNewer, markVersionSeen, versionToAnnounce } from "./updateNotice";

const storage = (initial = {}) => {
  const data = { ...initial };
  return {
    getItem: (key) => (key in data ? data[key] : null),
    setItem: (key, value) => {
      data[key] = String(value);
    },
    data,
  };
};

describe("update notice", () => {
  it("compares versions by number, not by text", () => {
    expect(isNewer("3.10.0", "3.9.0")).toBe(true);
    expect(isNewer("3.9.0", "3.9.0")).toBe(false);
    expect(isNewer("3.8.9", "3.9.0")).toBe(false);
    expect(isNewer("unknown", "3.9.0")).toBe(false);
  });

  it("says nothing in a browser that has seen no version, and remembers this one", () => {
    const store = storage();
    expect(versionToAnnounce("3.9.0", "3.8.0", store)).toBeNull();
    expect(store.data[SEEN_VERSION_KEY]).toBe("3.9.0");
  });

  it("announces a newer version until it is marked seen", () => {
    const store = storage({ [SEEN_VERSION_KEY]: "3.8.0" });
    expect(versionToAnnounce("3.9.0", "3.8.0", store)).toBe("3.9.0");
    expect(versionToAnnounce("3.9.0", "3.8.0", store)).toBe("3.9.0");
    markVersionSeen("3.9.0", store);
    expect(versionToAnnounce("3.9.0", "3.8.0", store)).toBeNull();
  });

  it("says nothing on a first install, even where an older browser record survived", () => {
    const store = storage({ [SEEN_VERSION_KEY]: "3.9.0" });
    expect(versionToAnnounce("3.10.0", null, store)).toBeNull();
    expect(store.data[SEEN_VERSION_KEY]).toBe("3.10.0");
  });

  it("follows a rollback down without a notice, so the next update is announced", () => {
    const store = storage({ [SEEN_VERSION_KEY]: "3.9.0" });
    expect(versionToAnnounce("3.8.0", "3.9.0", store)).toBeNull();
    expect(versionToAnnounce("3.9.0", "3.8.0", store)).toBe("3.9.0");
  });

  it("ignores a version it cannot read and survives blocked storage", () => {
    expect(versionToAnnounce(undefined, "3.8.0", storage())).toBeNull();
    const blocked = { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } };
    expect(versionToAnnounce("3.9.0", "3.8.0", blocked)).toBeNull();
  });
});
