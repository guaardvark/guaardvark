// Settings → Updates (backend/api/update_api.py). The POST routes send no
// body: the backend decides what the newest release is and verifies it.
import { BASE_URL, handleResponse } from "./apiClient";

const call = async (path, method = "GET") => {
  try {
    const response = await fetch(`${BASE_URL}/update/${path}`, { method });
    // 409 is a refusal with a reason to show, not a failure to report.
    if (response.status === 409) return await response.json();
    return await handleResponse(response, { quiet: true });
  } catch (err) {
    return { error: err.message };
  }
};

export const getUpdateStatus = () => call("status");
export const checkForUpdates = () => call("check", "POST");
export const applyUpdate = () => call("apply", "POST");
// The installed version's CHANGELOG.md section, read from the file on disk.
export const getWhatsNew = () => call("whats-new");
