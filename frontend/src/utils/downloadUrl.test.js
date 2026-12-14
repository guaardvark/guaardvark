import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { downloadUrl, DownloadError } from "./downloadUrl";

describe("downloadUrl", () => {
  let click;

  beforeEach(() => {
    click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    click.mockRestore();
  });

  it("checks the file with HEAD, then saves it through a download link", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await downloadUrl("/api/files/document/7/download");
    expect(fetchMock).toHaveBeenCalledWith("/api/files/document/7/download", { method: "HEAD" });
    expect(click).toHaveBeenCalledTimes(1);
    expect(document.querySelector("a[download]")).toBeNull();
  });

  it("rejects with the status and saves nothing when the file is gone", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 404 })));
    const failure = await downloadUrl("/api/files/document/7/download").catch((err) => err);
    expect(failure).toBeInstanceOf(DownloadError);
    expect(failure.status).toBe(404);
    expect(click).not.toHaveBeenCalled();
  });

  it("rejects with status 0 when the server cannot be reached", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    const failure = await downloadUrl("/api/files/document/7/download").catch((err) => err);
    expect(failure).toBeInstanceOf(DownloadError);
    expect(failure.status).toBe(0);
    expect(click).not.toHaveBeenCalled();
  });
});
