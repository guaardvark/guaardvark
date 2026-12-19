import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { ThemeProvider, createTheme } from "@mui/material/styles";
import axios from "axios";
import GlobalSearchDialog from "../GlobalSearchDialog";
import { openGlobalSearch, useGlobalSearchStore } from "../searchSources";

vi.mock("../../../config/brand", async (importOriginal) => {
  const actual = await importOriginal();
  const { CORE_NAV_CATALOG, WORKSPACES } = await import("../../../config/navCatalog");
  const brand = { ...actual.default, navCatalog: CORE_NAV_CATALOG, workspaces: WORKSPACES };
  return { ...actual, brand, default: brand };
});
vi.mock("../../../extensions", async (importOriginal) => ({
  ...(await importOriginal()),
  extensionNavGroups: () => [],
}));
vi.mock("axios", () => ({ default: { get: vi.fn() } }));

function Where() {
  const location = useLocation();
  return <div data-testid="where">{`${location.pathname}${location.search}${location.hash}`}</div>;
}

function renderDialog() {
  return render(
    <ThemeProvider theme={createTheme()}>
      <MemoryRouter initialEntries={["/chat"]}>
        <GlobalSearchDialog />
        <Where />
      </MemoryRouter>
    </ThemeProvider>,
  );
}

const field = () => screen.getByRole("combobox", { name: /search pages, settings/i });
const type = (text) => fireEvent.change(field(), { target: { value: text } });
const deferred = () => {
  let resolve;
  const promise = new Promise((r) => { resolve = r; });
  return { promise, resolve };
};
const browseReply = (documents) => ({ data: { data: { documents } } });

describe("GlobalSearchDialog", () => {
  beforeEach(() => {
    axios.get.mockReset();
    act(() => useGlobalSearchStore.setState({ open: true }));
  });

  it("shows page hits when files request fails", async () => {
    axios.get.mockImplementation((url) =>
      url === "/api/files/browse" ? Promise.reject(new Error("offline")) : Promise.resolve({ data: { memories: [] } }),
    );
    renderDialog();
    type("video");
    // Pages answer as you type, before any request is made.
    expect(screen.getByRole("option", { name: /Video Gen/ })).toBeInTheDocument();
    expect(await screen.findByText("Files unavailable")).toBeInTheDocument();
    expect(screen.getByRole("listbox")).not.toHaveTextContent("Files unavailable");
    expect(screen.getByRole("option", { name: /Video Gen/ })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Pages" })).toBeInTheDocument();
  });

  it("does not wait for a slow files request to show pages and settings", async () => {
    axios.get.mockImplementation(() => new Promise(() => {}));
    renderDialog();
    type("api key");
    expect(screen.getByRole("option", { name: /API key and access/ })).toBeInTheDocument();
    await waitFor(() => expect(axios.get).toHaveBeenCalled());
    expect(screen.getByText("Searching files…")).toBeInTheDocument();
    // State lines are not rows in the result list.
    expect(screen.getByRole("listbox")).not.toHaveTextContent("Searching");
  });

  it("opens the highlighted hit with Enter and closes", async () => {
    axios.get.mockResolvedValue(browseReply([]));
    renderDialog();
    type("upscale");
    fireEvent.keyDown(field(), { key: "Enter" });
    expect(screen.getByTestId("where")).toHaveTextContent("/upscaling");
    expect(useGlobalSearchStore.getState().open).toBe(false);
  });

  it("starts empty after closing with a query typed", () => {
    axios.get.mockReturnValue(new Promise(() => {}));
    renderDialog();
    type("video");
    fireEvent.keyDown(field(), { key: "Escape" });
    expect(useGlobalSearchStore.getState().open).toBe(false);
    act(() => useGlobalSearchStore.setState({ open: true }));
    expect(field()).toHaveValue("");
  });

  it("puts the cursor in the field once the dialog has opened", async () => {
    axios.get.mockReturnValue(new Promise(() => {}));
    act(() => useGlobalSearchStore.setState({ open: false }));
    renderDialog();
    act(() => openGlobalSearch());
    await waitFor(() => expect(document.activeElement).toBe(field()));
  });

  it("does not select what was typed while the dialog was opening", async () => {
    axios.get.mockReturnValue(new Promise(() => {}));
    act(() => useGlobalSearchStore.setState({ open: false }));
    renderDialog();
    act(() => openGlobalSearch());
    await waitFor(() => expect(document.activeElement).toBe(field()));
    type("ups");
    field().setSelectionRange(3, 3);
    // Outlast the open transition, whose end focuses the field again.
    await act(() => new Promise((resolve) => setTimeout(resolve, 400)));
    expect(document.activeElement).toBe(field());
    expect(field().selectionStart).toBe(3);
    expect(field().selectionEnd).toBe(3);
  });

  it("takes the cursor back and selects the query when asked to open while open", async () => {
    axios.get.mockReturnValue(new Promise(() => {}));
    renderDialog();
    type("video");
    field().blur();
    expect(document.activeElement).not.toBe(field());
    act(() => openGlobalSearch());
    expect(document.activeElement).toBe(field());
    expect(field().selectionStart).toBe(0);
    expect(field().selectionEnd).toBe("video".length);
  });

  it("moves through hits with the arrow keys", () => {
    axios.get.mockReturnValue(new Promise(() => {}));
    renderDialog();
    type("video");
    const options = screen.getAllByRole("option");
    expect(options[0]).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(field(), { key: "ArrowDown" });
    expect(screen.getAllByRole("option")[1]).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(field(), { key: "ArrowUp" });
    fireEvent.keyDown(field(), { key: "ArrowUp" });
    const last = screen.getAllByRole("option").length - 1;
    expect(screen.getAllByRole("option")[last]).toHaveAttribute("aria-selected", "true");
  });

  it("opens a file hit at its folder window", async () => {
    axios.get.mockImplementation((url, { params }) => {
      if (url === "/api/memory") return Promise.resolve({ data: { memories: [] } });
      if (params.media_only) return Promise.resolve(browseReply([]));
      return Promise.resolve(browseReply([{ id: 4, filename: "invoice-0420.pdf", path: "Clients/Invoices/invoice-0420.pdf" }]));
    });
    renderDialog();
    type("invoice-0420");
    fireEvent.click(await screen.findByRole("option", { name: /invoice-0420\.pdf/ }));
    expect(screen.getByTestId("where")).toHaveTextContent("/documents?open=%2FClients%2FInvoices");
  });

  it("drops an answer for an older query", async () => {
    const old = deferred();
    axios.get.mockImplementation((url, { params }) => {
      if (url !== "/api/files/browse" || params.media_only) return Promise.resolve(url === "/api/memory" ? { data: { memories: [] } } : browseReply([]));
      if (params.q === "ups") return old.promise;
      return Promise.resolve(browseReply([{ id: 2, filename: "upscale-notes.txt", path: "upscale-notes.txt" }]));
    });
    renderDialog();
    type("ups");
    await waitFor(() =>
      expect(axios.get).toHaveBeenCalledWith("/api/files/browse", expect.objectContaining({ params: expect.objectContaining({ q: "ups" }) })),
    );
    type("upscale");
    expect(await screen.findByText("upscale-notes.txt")).toBeInTheDocument();
    await act(async () => {
      old.resolve(browseReply([{ id: 1, filename: "ups-old.txt", path: "ups-old.txt" }]));
      await old.promise;
    });
    expect(screen.queryByText("ups-old.txt")).not.toBeInTheDocument();
    expect(screen.getByText("upscale-notes.txt")).toBeInTheDocument();
  });
});
