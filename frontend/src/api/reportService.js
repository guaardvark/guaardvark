// Settings → About → Report a problem (backend/api/diagnostics_api.py,
// backend/services/problem_report.py). The backend builds the zip and returns
// it to this browser, which saves it as a download. Nothing is uploaded.
import { BASE_URL } from "./apiClient";

const filenameOf = (response) => {
  const header = response.headers.get("content-disposition") || "";
  const match = /filename="?([^";]+)"?/i.exec(header);
  return match ? match[1] : "guaardvark-report.zip";
};

/** Build the report and hand it to the browser's download. Returns the file name. */
export const downloadProblemReport = async () => {
  const response = await fetch(`${BASE_URL}/meta/diagnostics/report`, { method: "POST" });
  if (!response.ok) {
    let message = `HTTP ${response.status}`;
    try {
      message = (await response.json()).error || message;
    } catch {
      // Not JSON: the status says enough.
    }
    throw new Error(message);
  }
  const filename = filenameOf(response);
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return filename;
};

/**
 * Where a bug is reported: the repository's new-issue form. The link is fixed
 * text; it carries nothing about this machine or the report.
 */
export const issueUrl = (repoUrl) =>
  repoUrl ? `${String(repoUrl).replace(/\/$/, "")}/issues/new?template=bug_report.yml` : null;
