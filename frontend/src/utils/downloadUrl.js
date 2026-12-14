// Saves a file the server serves inline (audio, video, images), which a plain
// link would only play in a tab. The file is asked about first with HEAD: a
// file that is gone, or a server that refuses, is an error the page can show,
// instead of a browser download that fails quietly or saves the error page.
// The saved name comes from the server's Content-Disposition.

export class DownloadError extends Error {
  constructor(message, status) {
    super(message);
    this.name = "DownloadError";
    this.status = status;
  }
}

export async function downloadUrl(url) {
  let response;
  try {
    response = await fetch(url, { method: "HEAD" });
  } catch (err) {
    throw new DownloadError(err?.message || "Network error", 0);
  }
  if (!response.ok) throw new DownloadError(`HTTP ${response.status}`, response.status);
  const link = document.createElement("a");
  link.href = url;
  link.download = "";
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
  }
}
