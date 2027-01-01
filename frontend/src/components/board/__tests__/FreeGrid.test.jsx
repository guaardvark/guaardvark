// @vitest-environment jsdom
import React from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render } from "@testing-library/react";
import FreeGrid from "../FreeGrid";
import CardBoard from "../CardBoard";

const layout = [
  { i: "a", x: 0, y: 0, w: 4, h: 4 },
  { i: "b", x: 2, y: 2, w: 4, h: 4 },
];

// jsdom has no layout, so an element has no offsetParent and the grid refuses to drag it.
beforeAll(() => {
  Object.defineProperty(HTMLElement.prototype, "offsetParent", { configurable: true, get() { return this.parentElement; } });
});
afterEach(cleanup);

const grid = (props) =>
  render(
    <FreeGrid layout={layout} width={1200} cols={12} rowHeight={10} margin={[0, 0]} containerPadding={[0, 0]} dragHandle=".bar" {...props}>
      {layout.map((item) => (
        <div key={item.i} data-testid={item.i}><div className="bar">{item.i}</div><p draggable>row</p></div>
      ))}
    </FreeGrid>,
  );
const nativeDragAllowed = (el) => fireEvent(el, new Event("dragstart", { bubbles: true, cancelable: true }));

describe("FreeGrid", () => {
  it("leaves overlapping items where the layout puts them", () => {
    const { getByTestId } = grid();
    expect([getByTestId("b").style.left, getByTestId("b").style.top]).toEqual(["200px", "20px"]);
  });

  it("starts a drag on the press and draws eight handles out of the tab order", () => {
    const onDragStart = vi.fn();
    const { container, getByTestId } = grid({ onDragStart });
    fireEvent.mouseDown(getByTestId("a").querySelector(".bar"), { button: 0 });
    expect(onDragStart).toHaveBeenCalledTimes(1);
    expect(getByTestId("a").querySelectorAll(".react-resizable-handle")).toHaveLength(8);
    expect(container.querySelectorAll("[tabindex]")).toHaveLength(0);
  });

  it("leaves a press that does not move as a click when a threshold is set", () => {
    const onDragStart = vi.fn();
    const { container, getByTestId } = grid({ onDragStart, dragThreshold: 5 });
    const bar = getByTestId("a").querySelector(".bar");
    fireEvent.mouseDown(bar, { button: 0, clientX: 10, clientY: 10 });
    expect(onDragStart).not.toHaveBeenCalled();
    expect(container.querySelector(".react-grid-placeholder")).toBeNull();
    fireEvent.mouseMove(document, { clientX: 30, clientY: 10 });
    expect(onDragStart).toHaveBeenCalledTimes(1);
    fireEvent.mouseUp(document);
  });

  it.each([["a resize", ".react-resizable-handle-w"], ["a drag", ".bar"]])("keeps the browser from dragging a row during %s, and only then", (_name, press) => {
    const onRowDrag = vi.fn();
    const { getByTestId } = grid();
    const row = getByTestId("a").querySelector("p");
    row.addEventListener("dragstart", onRowDrag);
    fireEvent.mouseDown(getByTestId("a").querySelector(press), { button: 0 });
    expect(nativeDragAllowed(row)).toBe(false);
    expect(onRowDrag).not.toHaveBeenCalled();
    fireEvent.mouseUp(document);
    expect(nativeDragAllowed(row)).toBe(true);
    expect(onRowDrag).toHaveBeenCalledTimes(1);
  });

  it("lets the browser drag what was pressed itself", () => {
    const { getByTestId } = grid({ dragHandle: "p" });
    const row = getByTestId("a").querySelector("p");
    fireEvent.mouseDown(row, { button: 0 });
    expect(nativeDragAllowed(row)).toBe(true);
    fireEvent.mouseUp(document);
  });
});

describe("CardBoard", () => {
  it("is not a sideways scroller while a press picks its scrollers, and is again by the next frame", async () => {
    const { container } = render(
      <CardBoard
        layout={layout} minimized={{}} width={1200} containerRef={() => {}}
        grid={{ COLS_COUNT: 12, ROW_HEIGHT_PX: 10, CARD_MARGIN_PX: 0, CONTAINER_PADDING_PX: 0 }}
        stacking={{ raise() {}, reapply() {}, lift() {} }}
        dragHandle=".bar" renderCard={(item) => <div className="bar">{item.i}</div>}
      />,
    );
    const board = container.firstChild;
    fireEvent.mouseDown(board.querySelector(".bar"), { button: 0 });
    expect(board.style.overflowX).toBe("hidden");
    await new Promise((done) => requestAnimationFrame(() => done()));
    expect(board.style.overflowX).toBe("");
  });
});
