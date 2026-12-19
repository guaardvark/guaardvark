import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, waitFor } from "@testing-library/react";

const scrollToIndex = vi.hoisted(() => vi.fn());
const mounts = vi.hoisted(() => []);

// The list library is replaced by a stub that exposes scrollToIndex and
// records the starting position each list was mounted with.
vi.mock("react-virtuoso", async () => {
  const React = await import("react");
  const Stub = React.forwardRef(function Stub(props, ref) {
    React.useImperativeHandle(ref, () => ({ scrollToIndex }));
    React.useEffect(() => {
      mounts.push(props.initialTopMostItemIndex);
    }, []);
    return <div data-testid="virtuoso" />;
  });
  return { TableVirtuoso: Stub, VirtuosoGrid: Stub };
});

// 450 subfolders, served 200 at a time like /api/files/browse. Folders under
// /Images come back without a leading slash, as the real API sends them.
const TOTAL = 450;
const foldersUnder = (root) => Array.from({ length: TOTAL }, (_, i) => ({
  id: i + 1,
  name: `f${String(i + 1).padStart(3, "0")}`,
  path: `${root}/f${String(i + 1).padStart(3, "0")}`,
}));
vi.mock("axios", () => ({
  default: {
    get: vi.fn(async (url) => {
      const params = new URLSearchParams(url.split("?")[1]);
      const offset = Number(params.get("offset"));
      const limit = Number(params.get("limit"));
      const listed = params.get("path").replace(/^\/+/, "") === "Images" ? "Images" : "/Root";
      const allFolders = foldersUnder(listed);
      return {
        data: {
          data: {
            folders: allFolders.slice(offset, offset + limit),
            documents: [],
            has_more: offset + limit < TOTAL,
            total_folders: TOTAL,
            total_documents: 0,
          },
        },
      };
    }),
  },
}));
// One snackbar for the whole run, as the real provider's showMessage is stable;
// a new one each render would refetch the listing on every render.
vi.mock("../../common/SnackbarProvider", () => {
  const snackbar = { showMessage: () => {} };
  return { useSnackbar: () => snackbar };
});
vi.mock("../DesktopCards", () => ({
  ThumbFileBody: () => null,
  ThumbFolderBody: () => null,
  useFileMetaLine: () => () => "",
}));

import FolderContents from "../FolderContents";
import { childToward, samePath } from "../fileUtils.jsx";

const folder = { id: 1, name: "Root", path: "/Root" };

describe("FolderContents revealPath", () => {
  beforeEach(() => {
    scrollToIndex.mockClear();
    mounts.length = 0;
  });

  it.each(["list", "grid"])("scrolls revealed folder into view (%s)", async (viewMode) => {
    render(<FolderContents folder={folder} currentPath="/Root" revealPath="/Root/f099" viewMode={viewMode} />);
    await waitFor(() => expect(scrollToIndex).toHaveBeenCalledWith({ index: 98, align: "center" }));
  });

  it.each(["list", "grid"])("mounts the list already at the revealed folder (%s)", async (viewMode) => {
    render(<FolderContents folder={folder} currentPath="/Root" revealPath="/Root/f099" viewMode={viewMode} />);
    await waitFor(() => expect(mounts).toContainEqual({ index: 98, align: "center" }));
  });

  it("matches API paths that have no leading slash", async () => {
    const images = { id: 2, name: "Images", path: "Images" };
    render(<FolderContents folder={images} currentPath="/Images" revealPath="/Images/f030" viewMode="list" />);
    await waitFor(() => expect(scrollToIndex).toHaveBeenCalledWith({ index: 29, align: "center" }));
    expect(mounts).toContainEqual({ index: 29, align: "center" });
  });

  it("reveals folder beyond first page", async () => {
    render(<FolderContents folder={folder} currentPath="/Root" revealPath="/Root/f350" viewMode="list" />);
    await waitFor(() => expect(scrollToIndex).toHaveBeenCalledWith({ index: 349, align: "center" }));
  });

  it("gives up quietly when the folder is not within three extra pages", async () => {
    const { container } = render(
      <FolderContents folder={folder} currentPath="/Root" revealPath="/Root/missing" viewMode="list" />,
    );
    await waitFor(() => expect(container.querySelector("[data-testid=virtuoso]")).not.toBeNull());
    await new Promise((r) => setTimeout(r, 50));
    expect(scrollToIndex).not.toHaveBeenCalled();
  });
});

describe("folder path helpers", () => {
  it("finds the child we came out of whether or not paths start with a slash", () => {
    expect(childToward("/Images", "Images/ImageBatch_030")).toBe("/Images/ImageBatch_030");
    expect(childToward("/Images", "/Images/ImageBatch_030/sub")).toBe("/Images/ImageBatch_030");
    expect(childToward("Images", "/Images/ImageBatch_030")).toBe("Images/ImageBatch_030");
    expect(childToward("/", "Images/ImageBatch_030")).toBe("/Images");
    expect(childToward("/Images", "Videos/clip")).toBeNull();
    expect(childToward("/Images", "/Images")).toBeNull();
  });

  it("compares folder paths without their slashes", () => {
    expect(samePath("Images/a", "/Images/a")).toBe(true);
    expect(samePath("/Images/a/", "Images/a")).toBe(true);
    expect(samePath("Images/a", "Images/ab")).toBe(false);
  });
});
