import { describe, it, expect, vi, afterEach } from "vitest";
import { createDirectory, createFile, deleteFile, listDirectory, readFile, renameFile, writeFile } from "../fileOperationsService";

const ok = () => ({ ok: true, status: 200, headers: new Headers({ "content-type": "application/json" }), json: async () => ({ success: true, data: {} }) });

describe("fileOperationsService URLs", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("calls /api/files/<action> once, without a doubled /api", async () => {
    const fetchMock = vi.fn(async () => ok());
    vi.stubGlobal("fetch", fetchMock);
    await readFile("a.js");
    await writeFile("a.js", "x");
    await createFile("b.js");
    await deleteFile("b.js");
    await listDirectory("src");
    await createDirectory("src/new");
    await renameFile("a.js", "c.js");
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(
      ["read", "write", "create", "delete", "list", "mkdir", "rename"].map((action) => `/api/files/${action}`),
    );
  });
});
