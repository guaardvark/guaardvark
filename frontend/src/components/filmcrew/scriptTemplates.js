// frontend/src/components/filmcrew/scriptTemplates.js
// Starting scripts for a new production. A template is a script with named
// blanks; the dialog shows one field per blank and writes what is typed into
// the script. A blank left empty stays in the script as its bracketed
// placeholder ("[your hero]"), and the dialog will not start a production
// while one remains: the crew would film the placeholder.
//
// The text lives in locales (filmCrew.templates.<id>): `script` holds the
// structure with {{field}} blanks, `fields.<name>` the labels and
// `placeholders.<name>` the bracketed stand-ins. Templates name no existing
// film, character or studio; the subject is whatever the person types.

export const SCRIPT_TEMPLATES = [
  {
    id: "trailer",
    // In the order the fields are shown.
    fields: ["title", "hero", "world", "threat", "tagline", "release"],
  },
];

const K = "filmCrew.templates";

export const getTemplate = (id) => SCRIPT_TEMPLATES.find((tpl) => tpl.id === id) || null;

export const placeholderFor = (t, id, field) => t(`${K}.${id}.placeholders.${field}`);

/** The template's script with each blank filled from `values`, or left as its placeholder. */
export const renderTemplate = (t, id, values = {}) => {
  const template = getTemplate(id);
  if (!template) return "";
  const filled = {};
  template.fields.forEach((field) => {
    const typed = String(values[field] ?? "").trim();
    filled[field] = typed || placeholderFor(t, id, field);
  });
  return t(`${K}.${id}.script`, filled);
};

/** The placeholders still standing in `script`, in field order. */
export const unfilledPlaceholders = (t, id, script) => {
  const template = getTemplate(id);
  if (!template || !script) return [];
  return template.fields
    .map((field) => placeholderFor(t, id, field))
    .filter((placeholder) => script.includes(placeholder));
};

/** A production name for a template once its title is typed; "" before that. */
export const suggestedName = (t, id, values = {}) => {
  const title = String(values.title ?? "").trim();
  return title && getTemplate(id) ? t(`${K}.${id}.productionName`, { title }) : "";
};
