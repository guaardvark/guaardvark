// frontend/src/api/extensionsService.js
// Extensions that live in their own repository (Mr. McBeak), installed in one
// step: backend/api/extensions_api.py.

import { BASE_URL as API_BASE_URL, handleResponse } from "./apiClient";

const BASE_URL = `${API_BASE_URL}/extensions`;

/** Every catalogued extension: {id, name, description, state, step, detail, warnings, ...}. */
export const getExtensionsCatalog = async () => {
  const response = await fetch(`${BASE_URL}/catalog`, { method: "GET" });
  return handleResponse(response);
};

/** One extension's state, with the running install step. */
export const getExtensionStatus = async (extId) => {
  const response = await fetch(`${BASE_URL}/${extId}/status`, { method: "GET" });
  return handleResponse(response);
};

/** Start installing it in the background; follow getExtensionStatus. */
export const installExtension = async (extId) => {
  const response = await fetch(`${BASE_URL}/${extId}/install`, { method: "POST" });
  return handleResponse(response);
};
