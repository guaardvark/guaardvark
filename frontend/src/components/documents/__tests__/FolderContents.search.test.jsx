import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import axios from "axios";

vi.mock("react-virtuoso", async () => {
  const React = await import("react");
  const Stub = React.forwardRef(function Stub({ data = [] }, ref) {
    React.useImperativeHandle(ref, () => ({ scrollToIndex: () => {} }));
    return <div data-testid="virtuoso">{data.map((item) => item.filename || item.name).join(",")}</div>;
  });
  return { TableVirtuoso: Stub, VirtuosoGrid: Stub };
});
vi.mock("axios", () => ({
  default: {
    get: vi.fn(async (url) => {
      const params = new URLSearchParams(url.split("?")[1]);
      const documents = params.get("q")
        ? [{ id: 9, filename: "deep-match.txt", path: "Root/a/b/deep-match.txt" }]
        : [{ id: 1, filename: "top.txt", path: "Root/top.txt" }];
      return { data: { data: { folders: [], documents, has_more: false, total_folders: 0, total_documents: documents.length } } };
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

const folder = { id: 1, name: "Root", path: "/Root" };
const browseCalls = () => axios.get.mock.calls.map(([url]) => new URLSearchParams(url.split("?")[1]));

describe("FolderContents search", () => {
  beforeEach(() => {
    axios.get.mockClear();
  });

  it("searches the folder and the folders inside it, and clearing brings the listing back", async () => {
    render(<FolderContents folder={folder} currentPath="/Root" viewMode="list" />);
    await waitFor(() => expect(screen.getByTestId("virtuoso")).toHaveTextContent("top.txt"));

    const box = screen.getByRole("textbox", { name: "Search this folder and the folders inside it" });
    fireEvent.change(box, { target: { value: "match" } });
    await waitFor(() => expect(screen.getByTestId("virtuoso")).toHaveTextContent("deep-match.txt"));
    const searched = browseCalls().find((params) => params.get("q") === "match");
    expect(searched.get("path")).toBe("/Root");
    expect(searched.get("recursive")).toBe("1");
    // The box stays put (and keeps what was typed) while results load and show.
    expect(screen.getByRole("textbox", { name: "Search this folder and the folders inside it" })).toHaveValue("match");

    fireEvent.change(box, { target: { value: "" } });
    await waitFor(() => expect(screen.getByTestId("virtuoso")).toHaveTextContent("top.txt"));
  });

  it("forgets the search when the window moves to another folder and back", async () => {
    const { rerender } = render(<FolderContents folder={folder} currentPath="/Root" viewMode="list" />);
    const box = await screen.findByRole("textbox", { name: "Search this folder and the folders inside it" });
    fireEvent.change(box, { target: { value: "match" } });
    rerender(<FolderContents folder={folder} currentPath="/Root/a" viewMode="list" />);
    rerender(<FolderContents folder={folder} currentPath="/Root" viewMode="list" />);
    await waitFor(() => expect(screen.getByTestId("virtuoso")).toHaveTextContent("top.txt"));
    expect(screen.getByRole("textbox", { name: "Search this folder and the folders inside it" })).toHaveValue("");
  });

  it("offers no search in the live repository mount, whose listing ignores it", async () => {
    const repo = { id: "repo:.", name: "Code", path: "/__repo__", source_type: "live_repo" };
    render(<FolderContents folder={repo} currentPath="/__repo__/backend" viewMode="list" />);
    await waitFor(() => expect(screen.getByTestId("virtuoso")).toBeInTheDocument());
    expect(screen.queryByRole("textbox", { name: "Search this folder and the folders inside it" })).toBeNull();
  });

  it("Escape in the box clears the search", async () => {
    render(<FolderContents folder={folder} currentPath="/Root" viewMode="list" />);
    const box = await screen.findByRole("textbox", { name: "Search this folder and the folders inside it" });
    fireEvent.change(box, { target: { value: "match" } });
    fireEvent.keyDown(box, { key: "Escape" });
    expect(box).toHaveValue("");
  });
});
