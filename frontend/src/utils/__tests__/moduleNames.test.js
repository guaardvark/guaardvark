import { expect, it } from "vitest";

// macOS and Windows file systems ignore case, and an import without an
// extension tries .js before .jsx: "./JobFields" finds jobFields.js there.
it("no two modules differ only in case or between .js and .jsx", () => {
  const paths = Object.keys(import.meta.glob("/src/**/*.{js,jsx}"));
  const byName = new Map();
  paths.forEach((path) => {
    const name = path.replace(/\.jsx?$/, "").toLowerCase();
    byName.set(name, [...(byName.get(name) || []), path]);
  });
  expect(paths.length).toBeGreaterThan(100);
  expect([...byName.values()].filter((same) => same.length > 1)).toEqual([]);
});
