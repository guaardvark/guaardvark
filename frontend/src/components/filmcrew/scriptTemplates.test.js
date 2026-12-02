import { describe, it, expect } from "vitest";
import en from "../../locales/en/filmCrew.json";
import { SCRIPT_TEMPLATES, renderTemplate, suggestedName, unfilledPlaceholders } from "./scriptTemplates";

// A stand-in for i18next over the English file: dotted lookup and {{name}} blanks.
const t = (key, values = {}) => {
  const text = key
    .split(".")
    .slice(1)
    .reduce((node, part) => (node == null ? node : node[part]), en);
  if (typeof text !== "string") return key;
  return text.replace(/\{\{(\w+)\}\}/g, (_m, name) => (name in values ? values[name] : `{{${name}}}`));
};

describe("script templates", () => {
  it("has English text for every field of every template", () => {
    SCRIPT_TEMPLATES.forEach(({ id, fields }) => {
      const strings = en.templates[id];
      expect(strings.label && strings.help && strings.script).toBeTruthy();
      fields.forEach((field) => {
        expect(strings.fields[field]).toBeTruthy();
        expect(strings.placeholders[field]).toMatch(/^\[.+\]$/);
        expect(strings.script).toContain(`{{${field}}}`);
      });
    });
  });

  it("leaves a bracketed placeholder for every blank not typed", () => {
    const script = renderTemplate(t, "trailer", {});
    expect(script).not.toMatch(/\{\{/);
    expect(unfilledPlaceholders(t, "trailer", script)).toHaveLength(6);
    expect(script).toContain("[your hero]");
  });

  it("writes what the person typed into every place the blank appears", () => {
    const values = {
      title: "IRON TIDE",
      hero: "a harbour pilot",
      world: "a flooded port city",
      threat: "a storm wall",
      tagline: "THE SEA KEEPS COUNT",
      release: "NEXT SUMMER",
    };
    const script = renderTemplate(t, "trailer", values);
    expect(unfilledPlaceholders(t, "trailer", script)).toEqual([]);
    expect(script.split("a harbour pilot").length - 1).toBeGreaterThan(3);
    expect(script).toContain('"IRON TIDE"');
    expect(suggestedName(t, "trailer", values)).toBe("IRON TIDE trailer");
  });

  it("names only the blanks still standing", () => {
    const script = renderTemplate(t, "trailer", { hero: "a harbour pilot" });
    expect(unfilledPlaceholders(t, "trailer", script)).not.toContain("[your hero]");
    expect(unfilledPlaceholders(t, "trailer", script)).toContain("[the world]");
  });

  it("is a trailer: six scenes, a title card, a beat drop, a reveal and a release card, with a mood for each", () => {
    const script = renderTemplate(t, "trailer", {});
    expect(script.match(/^SCENE \d+\./gm)).toHaveLength(6);
    expect(script.match(/^MOOD: /gm)).toHaveLength(6);
    ["COLD OPEN", "TITLE CARD", "BEAT DROP", "TITLE REVEAL", "RELEASE CARD"].forEach((beat) =>
      expect(script).toContain(beat),
    );
    // Trailer pacing: no shot is asked to run longer than four seconds.
    const seconds = [...script.matchAll(/\((\d+) seconds?\)/g)].map((m) => Number(m[1]));
    expect(seconds.length).toBeGreaterThanOrEqual(12);
    expect(Math.max(...seconds)).toBeLessThanOrEqual(4);
  });

  it("gives an unknown template nothing", () => {
    expect(renderTemplate(t, "nope", {})).toBe("");
    expect(unfilledPlaceholders(t, "nope", "x")).toEqual([]);
    expect(suggestedName(t, "trailer", {})).toBe("");
  });
});
