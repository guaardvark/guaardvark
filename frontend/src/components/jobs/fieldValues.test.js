import { describe, expect, it } from "vitest";
import { changedNames, formOf, hintOf, labelOf, problemWith, writeFields } from "./fieldValues";

const t = (key, values) => `${key}:${values.field}`;
const FIELDS = [
  { name: "data_description", type: "text", required: true, value: "Tea", is_set: true },
  { name: "row_count", type: "int", default: 10, value: 10, is_set: false, min: 1 },
  { name: "include_headers", type: "bool", default: true, value: true, is_set: false },
  { name: "subject_ids", type: "list", default: null, value: null, is_set: false },
  { name: "settings", type: "json", default: {}, value: {}, is_set: false },
];

describe("job fields", () => {
  it("writes only what was changed, so a default stays a default", () => {
    const form = formOf(FIELDS);
    const base = { data_description: "Tea", kept: 1 };
    expect(changedNames(FIELDS, form)).toEqual([]);
    expect(writeFields(base, FIELDS, form)).toEqual(base);
    expect(writeFields(base, FIELDS, { ...form, row_count: "100", subject_ids: "3\n4" }))
      .toEqual({ ...base, row_count: 100, subject_ids: [3, 4] });
  });

  it("takes out a value that was emptied", () => {
    const fields = [{ name: "seed", type: "int", value: 7, is_set: true }];
    expect(writeFields({ seed: 7 }, fields, { seed: "" })).toEqual({});
  });

  it("says what is wrong with a field", () => {
    const form = formOf(FIELDS);
    expect(problemWith(FIELDS, form, t)).toBeNull();
    expect(problemWith(FIELDS, { ...form, data_description: " " }, t)).toBe("jobs.fields.needed:Data description");
    expect(problemWith(FIELDS, { ...form, row_count: "ten" }, t)).toBe("jobs.fields.notNumber:Row count");
    expect(problemWith(FIELDS, { ...form, row_count: "0" }, t)).toBe("jobs.fields.atLeast:Row count");
    expect(problemWith(FIELDS, { ...form, settings: "{" }, t)).toBe("jobs.fields.notJson:Settings");
  });

  it("names and explains a field in words", () => {
    expect(labelOf("row_count")).toBe("Row count");
    expect(labelOf("subject_ids")).toBe("Subject IDs");
    expect(hintOf("Name for the file, e.g. 'tea.csv'. Checked first.")).toBe("Name for the file, e.g. 'tea.csv'");
  });
});
