// Project templates: a Music Video, Long Take or Film Crew project saved as a
// file and read back (backend/services/video_project_registry.py). The file
// never leaves the browser and the backend it talks to.
import axios from "axios";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

// The template kind each page makes, and the API that serves it.
const KIND_ROUTES = {
  music_video: "music-video",
  long_take: "long-shot",
  film: "production",
};

export const TEMPLATE_FILE_ACCEPT = ".json,application/json";

/** The parsed JSON of a picked file; rejects when the file is not JSON. */
export const readTemplateFile = async (file) => JSON.parse(await file.text());

/**
 * Has the backend read a loaded template before anything is made from it.
 * Resolves `{ template, notices }`; rejects with the backend's sentence in
 * `error.response.data.error` when the file cannot be used.
 */
export const checkProjectTemplate = async (kind, data) =>
  (await axios.post(`${API_BASE}/${KIND_ROUTES[kind]}/template/check`, data)).data;

/** A project's template and the file name the backend gives it. */
export const fetchProjectTemplate = async (kind, id) => {
  const response = await axios.get(`${API_BASE}/${KIND_ROUTES[kind]}/${id}/template`);
  const named = /filename="([^"]+)"/.exec(response.headers?.["content-disposition"] || "");
  return { template: response.data, filename: named ? named[1] : "project.gvtemplate.json" };
};

/** Hands a template to the browser as a file download. */
export const saveTemplateFile = (template, filename) => {
  const url = URL.createObjectURL(new Blob([JSON.stringify(template, null, 2)], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
};
