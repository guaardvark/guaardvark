// Renders the real PageLayout, PagePrimaryAction, CardWorkspace and CastLibraryView.
// Mocked: the API clients, the layout-width context, the GPU banner, and the
// production list, detail and create dialog (heavy, and not part of the header).
// Not covered here: the Productions cards' contents and the create dialog.
import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../contexts/LayoutContext", () => {
  const layout = {
    gridSettings: {
      CONTAINER_PADDING_PX: 4,
      CARD_MARGIN_PX: 8,
      COLS_COUNT: 175,
      ROW_HEIGHT_PX: 10,
      cardGridW: 35,
      cardGridH: 49,
      cardMinGridW: 30,
    },
  };
  return { useDashboardWidth: () => 1750, useLayout: () => layout };
});
vi.mock("../../api/productionService", () => ({
  listProductions: vi.fn().mockResolvedValue([]),
  getProduction: vi.fn(),
  createProduction: vi.fn(),
  approveStoryboard: vi.fn(),
  regenerateShot: vi.fn(),
  deleteProduction: vi.fn(),
  retryProduction: vi.fn(),
  reviseProduction: vi.fn(),
  listCastLibrary: vi.fn().mockResolvedValue({ subjects: [] }),
  createCastSubject: vi.fn(),
  deleteCastSubject: vi.fn(),
}));
vi.mock("../../api/taskQueue", () => ({ dispatchWarning: vi.fn() }));
vi.mock("../../components/common/GpuGateBanner", () => ({ default: () => null }));
vi.mock("../../components/filmcrew/ProductionList", () => ({ default: () => null }));
vi.mock("../../components/filmcrew/ProductionDetail", () => ({ default: () => null }));
vi.mock("../../components/filmcrew/CreateProductionDialog", () => ({ default: () => null }));

import FilmCrewPage from "../FilmCrewPage";

// The header's actions slot is the parent of the Layout button's badge wrapper;
// the primary slot is the element just before it.
const headerSlots = (layoutButton) => {
  const actions = layoutButton.closest(".MuiBadge-root").parentElement;
  return { actions, primary: actions.previousElementSibling };
};

const expectHeader = async (primaryName) => {
  const layoutButtons = await screen.findAllByRole("button", { name: /^Layout/ });
  expect(layoutButtons).toHaveLength(1);
  const { actions, primary } = headerSlots(layoutButtons[0]);
  expect(actions.contains(layoutButtons[0])).toBe(true);

  // Exactly one primary button, after the tabs, in the same slot.
  const tablist = within(primary).getByRole("tablist");
  const buttons = within(primary).getAllByRole("button");
  expect(buttons).toHaveLength(1);
  expect(buttons[0]).toHaveTextContent(primaryName);
  expect(tablist.compareDocumentPosition(buttons[0]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(within(primary).getAllByRole("tab")).toHaveLength(2);
};

describe("FilmCrewPage header", () => {
  beforeEach(() => {
    global.ResizeObserver = class {
      observe() {}
      disconnect() {}
    };
    global.fetch = vi.fn(async () => ({ ok: false, status: 404, statusText: "NOT FOUND", json: async () => ({}) }));
  });
  afterEach(() => {
    delete global.ResizeObserver;
  });

  it("keeps the tabs, one primary button and the Layout button in place on both tabs", async () => {
    render(
      <MemoryRouter>
        <FilmCrewPage />
      </MemoryRouter>,
    );
    await expectHeader(/new production/i);

    fireEvent.click(screen.getByRole("tab", { name: /Cast Library/i }));
    await waitFor(() => expect(screen.queryByRole("button", { name: /New production/i })).not.toBeInTheDocument());
    await expectHeader(/new subject/i);
    // The tab's own title is not repeated in the page body.
    expect(screen.queryByRole("heading", { name: /Cast Library/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Productions/i }));
    await expectHeader(/new production/i);
  });
});
