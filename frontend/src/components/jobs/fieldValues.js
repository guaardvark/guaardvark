// frontend/src/components/jobs/fieldValues.js
//
// A job's settings as form fields: what a field shows, what the person's text
// means, and the request that results. The fields come from the backend
// (backend/services/job_fields.py); JobFields.jsx draws them.

const WORDS = { url: "URL", id: "ID", ids: "IDs", fps: "FPS", bpm: "BPM", csv: "CSV", lora: "LoRA" };

// Names that do not read as words once their underscores are gone.
const NAMES = {
  duration_s: "Length in seconds", seconds: "Length in seconds", duration_frames: "Length in frames",
  keyscale: "Key", timesignature: "Time signature", num_inference_steps: "Steps", voice_id: "Voice",
  cfg_weight: "Reference weight",
};

/** "row_count" as "Row count". */
export const labelOf = (name) => {
  if (NAMES[name]) return NAMES[name];
  const text = String(name).split("_").filter(Boolean).map((w) => WORDS[w] || w).join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};

const HINT_LENGTH = 110;

/** The first sentence of a description, short enough to sit under a field. */
export const hintOf = (description) => {
  const text = String(description || "").replace(/\s+/g, " ").trim();
  // A sentence ends where the next one starts; "e.g." does not end one.
  const end = text.search(/[.;:](\s+[A-Z(]|\s*$)/);
  const first = end > 0 ? text.slice(0, end) : text;
  return first.length > HINT_LENGTH ? `${first.slice(0, HINT_LENGTH).replace(/\s+\S*$/, "")}…` : first;
};

const empty = (value) => value === null || value === undefined || value === "";

/** A field's value as its control holds it: a boolean, or text. */
export const toForm = (field, value = field.value === undefined ? field.default : field.value) => {
  if (field.type === "bool") return Boolean(value);
  if (empty(value)) return "";
  if (field.type === "list") return (Array.isArray(value) ? value : [value]).join("\n");
  if (field.type === "json") {
    return typeof value === "object" && Object.keys(value).length === 0 ? "" : JSON.stringify(value, null, 2);
  }
  return String(value);
};

/** The form for a list of fields: {name: control value}. */
export const formOf = (fields) => Object.fromEntries(fields.map((field) => [field.name, toForm(field)]));

const numbersOnly = (field) => {
  const known = Array.isArray(field.value) && field.value.length ? field.value : field.default;
  return Array.isArray(known) && known.length
    ? known.every((item) => typeof item === "number")
    : /_ids$/.test(field.name);
};

/** What a control's value means; undefined when it is empty, and a thrown Error when it cannot be read. */
export const fromForm = (field, held) => {
  if (field.type === "bool") return Boolean(held);
  const text = String(held ?? "");
  if (!text.trim()) return undefined;
  if (field.type === "int" || field.type === "float") {
    const n = Number(text);
    if (!Number.isFinite(n) || (field.type === "int" && !Number.isInteger(n))) throw new Error("number");
    return n;
  }
  if (field.type === "list") {
    const items = text.split("\n").map((item) => item.trim()).filter(Boolean);
    if (!numbersOnly(field)) return items;
    const numbers = items.map(Number);
    if (numbers.some((n) => !Number.isFinite(n))) throw new Error("number");
    return numbers;
  }
  if (field.type === "json") {
    try {
      return JSON.parse(text);
    } catch {
      throw new Error("json");
    }
  }
  return text;
};

/** The names of the fields whose control differs from what it opened with. */
export const changedNames = (fields, form) =>
  fields.filter((field) => form[field.name] !== toForm(field)).map((field) => field.name);

/**
 * `base` with the changed fields written in. A field left as it was is not
 * touched, so what the job left to its defaults stays that way; an emptied one
 * is taken out.
 */
export const writeFields = (base, fields, form) => {
  const out = { ...base };
  const changed = new Set(changedNames(fields, form));
  fields.forEach((field) => {
    if (!changed.has(field.name)) return;
    const value = fromForm(field, form[field.name]);
    if (value === undefined) delete out[field.name];
    else out[field.name] = value;
  });
  return out;
};

/** Why the form cannot be saved, as words, or null. */
export const problemWith = (fields, form, t) => {
  for (const field of fields) {
    const label = labelOf(field.name);
    let value;
    try {
      value = fromForm(field, form[field.name]);
    } catch (e) {
      return t(e.message === "json" ? "jobs.fields.notJson" : "jobs.fields.notNumber", { field: label });
    }
    if (field.required && field.type !== "bool" && value === undefined) return t("jobs.fields.needed", { field: label });
    if (typeof value === "number") {
      if (field.min != null && value < field.min) return t("jobs.fields.atLeast", { field: label, min: field.min });
      if (field.max != null && value > field.max) return t("jobs.fields.atMost", { field: label, max: field.max });
    }
  }
  return null;
};
