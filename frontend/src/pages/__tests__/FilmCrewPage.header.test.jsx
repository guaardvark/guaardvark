import React from "react";
import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";

// The header's primary slot is rendered inline so the test can count its buttons.
vi.mock("../../components/layout/PageLayout", () => ({
  default: ({ children }) => <div>{children}</div>,
}));
vi.mock("../../components/layout/PageStatus", () => ({
  PagePrimaryAction: ({ children }) => <div data-testid="primary">{children}</div>,
}));
vi.mock("../../components/board", () => ({
  CardWorkspace: ({ cards }) => <div data-testid="board">{cards.map((c) => c.id).join(",")}</div>,
}));
vi.mock("../../components/common/GpuGateBanner", () => ({ default: () => null }));
vi.mock("../../components/filmcrew/ProductionList", () => ({ default: () => null }));
vi.mock("../../components/filmcrew/ProductionDetail", () => ({ default: () => null }));
vi.mock("../../components/filmcrew/CreateProductionDialog", () => ({ default: () => null }));
vi.mock("../../components/filmcrew/CastLibraryView", () => ({
  default: ({ asCards }) => (
    <div data-testid="cast-view" data-as-cards={String(!!asCards)}>
      <div data-testid="primary">
        <button type="button">New subject</button>
      </div>
    </div>
  ),
}));
vi.mock("../../api/productionService", () => ({
  listProductions: vi.fn().mockResolvedValue({ data: [] }),
  getProduction: vi.fn(),
  createProduction: vi.fn(),
  approveStoryboard: vi.fn(),
  regenerateShot: vi.fn(),
  deleteProduction: vi.fn(),
  retryProduction: vi.fn(),
  reviseProduction: vi.fn(),
}));
vi.mock("../../api/taskQueue", () => ({ dispatchWarning: vi.fn() }));
vi.mock("../../i18n", () => ({ useUiTranslation: () => ({ t: (k) => k }) }));

import FilmCrewPage from "../FilmCrewPage";

describe("FilmCrewPage header", () => {
  it("shows New Production on Productions and New subject on Cast Library, one each", () => {
    render(<FilmCrewPage />);
    expect(screen.getByText("filmCrew.page.newProduction")).toBeTruthy();
    expect(screen.queryByText("New subject")).toBeNull();
    expect(screen.getByTestId("board")).toBeTruthy();

    fireEvent.click(screen.getByText("filmCrew.page.castLibraryTab"));
    expect(screen.queryByText("filmCrew.page.newProduction")).toBeNull();
    expect(screen.getAllByText("New subject")).toHaveLength(1);
    // The card board is what carries the Layout button on this tab.
    expect(screen.getByTestId("cast-view").getAttribute("data-as-cards")).toBe("true");

    fireEvent.click(screen.getByText("filmCrew.page.productionsTab"));
    expect(screen.getByText("filmCrew.page.newProduction")).toBeTruthy();
    expect(screen.getByTestId("board")).toBeTruthy();
  });
});
