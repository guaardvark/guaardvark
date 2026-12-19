import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, waitFor } from "@testing-library/react";

const scrollToIndex = vi.hoisted(() => vi.fn());

// The list library is replaced by a stub that exposes scrollToIndex, so the
// test can see which row the window asked to bring into view.
vi.mock("react-virtuoso", async () => {
  const React = await import("react");
  const Stub = React.forwardRef(function Stub(_props, ref) {
    React.useImperativeHandle(ref, () => ({ scrollToIndex }));
    return <div data-testid="virtuoso" />;
  });
  return { TableVirtuoso: Stub, VirtuosoGrid: Stub };
});

// 450 subfolders, served 200 at a time like /api/files/browse.
const TOTAL = 450;
const allFolders = Array.from({ length: TOTAL }, (_, i) => ({
  id: i + 1,
  name: `f${String(i + 1).padStart(3, "0")}`,
  path: `/Root/f${String(i + 1).padStart(3, "0")}`,
}));
vi.mock("axios", () => ({
  default: {
    get: vi.fn(async (url) => {
      const params = new URLSearchParams(url.split("?")[1]);
      const offset = Number(params.get("offset"));
      const limit = Number(params.get("limit"));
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
vi.mock("../../common/SnackbarProvider", () => ({ useSnackbar: () => ({ showMessage: () => {} }) }));
vi.mock("../DesktopCards", () => ({
  ThumbFileBody: () => null,
  ThumbFolderBody: () => null,
  useFileMetaLine: () => () => "",
}));

import FolderContents from "../FolderContents";

const folder = { id: 1, name: "Root", path: "/Root" };

describe("FolderContents revealPath", () => {
  beforeEach(() => scrollToIndex.mockClear());

  it.each(["list", "grid"])("scrolls revealed folder into view (%s)", async (viewMode) => {
    render(<FolderContents folder={folder} currentPath="/Root" revealPath="/Root/f099" viewMode={viewMode} />);
    await waitFor(() => expect(scrollToIndex).toHaveBeenCalledWith({ index: 98, align: "center" }));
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
