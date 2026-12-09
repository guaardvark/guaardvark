import React from "react";
import { describe, it, expect, vi } from "vitest";
import { render, waitFor } from "@testing-library/react";

// One file is enough: the test is about the box the views sit in, not the items.
vi.mock("axios", () => ({
  default: {
    get: vi.fn(async () => ({
      data: { data: { folders: [], documents: [{ id: 1, filename: "song.wav", size: 10 }], has_more: false } },
    })),
  },
}));
vi.mock("../../common/SnackbarProvider", () => ({ useSnackbar: () => ({ showMessage: () => {} }) }));
vi.mock("../DesktopCards", () => ({
  ThumbFileBody: () => null,
  ThumbFolderBody: () => null,
  useFileMetaLine: () => () => "",
}));

import FolderContents from "../FolderContents";

const folder = { id: 3, name: "Audio", path: "/Audio" };

// A folder window can be shorter than 200 px inside. With a 200 px floor the
// grid stood out below the window's edge: its last row could not be scrolled
// into view. (The list view had the same floor; jsdom does not apply it there,
// so it was checked in a browser.)
describe("FolderContents in a short window", () => {
  it("the grid view has no height floor", async () => {
    const { container } = render(<FolderContents folder={folder} currentPath="/Audio" viewMode="grid" />);
    let scroller;
    await waitFor(() => {
      scroller = container.querySelector("[data-virtuoso-scroller], [data-test-id=virtuoso-scroller]");
      expect(scroller).not.toBeNull();
    });
    const floors = [];
    for (let el = scroller; el && el !== container; el = el.parentElement) {
      if (getComputedStyle(el).minHeight === "200px") floors.push(el);
    }
    expect(floors).toEqual([]);
  });
});
