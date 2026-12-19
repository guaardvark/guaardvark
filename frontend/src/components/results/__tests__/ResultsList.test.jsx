import React, { useState } from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { render, screen, act, fireEvent } from "@testing-library/react";
import ResultsList, { RESULTS_KEY_ATTR, aboveListBodySx, aboveListSectionSx } from "../ResultsList";
import { QueueStrip, queueStripSx } from "../../videogen/cards/VideoLibraryCard";

const ROW_HEIGHT = 50;

// jsdom does no layout: rows stack ROW_HEIGHT apart in DOM order, and the list
// scrolls by its own scrollTop.
function fakeLayout() {
  return vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function rect() {
    const key = this.getAttribute?.(RESULTS_KEY_ATTR);
    if (key == null) return { top: 0, bottom: 300, left: 0, right: 300, width: 300, height: 300 };
    const list = this.closest("[data-testid='results-list']");
    const index = Array.from(list.querySelectorAll(`[${RESULTS_KEY_ATTR}]`)).indexOf(this);
    const top = index * ROW_HEIGHT - list.scrollTop;
    return { top, bottom: top + ROW_HEIGHT, left: 0, right: 300, width: 300, height: ROW_HEIGHT };
  });
}

const Rows = ({ ids, ...props }) => (
  <ResultsList {...props}>
    {ids.map((id) => (
      <div key={id} {...{ [RESULTS_KEY_ATTR]: id }}>{id}</div>
    ))}
  </ResultsList>
);

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("ResultsList", () => {
  it("keeps scroll position across auto refresh", () => {
    fakeLayout();
    const ids = ["A", "B", "C", "D", "E", "F", "G", "H"];
    const { rerender } = render(<Rows ids={ids} />);
    const list = screen.getByTestId("results-list");
    const rowC = screen.getByText("C");

    // Scrolled down so C is the top row in view, partly above the edge.
    list.scrollTop = 120;
    fireEvent.scroll(list);
    const before = rowC.getBoundingClientRect().top;

    // A refresh brings two new batches in on top; C's element is the same one.
    rerender(<Rows ids={["Y", "Z", ...ids]} />);
    expect(screen.getByText("C")).toBe(rowC);
    expect(list.scrollTop).toBe(120 + 2 * ROW_HEIGHT);
    expect(rowC.getBoundingClientRect().top).toBe(before);

    // A refresh that changes nothing above leaves the scroll alone.
    rerender(<Rows ids={["Y", "Z", ...ids]} />);
    expect(list.scrollTop).toBe(220);
  });

  it("shows new rows at the top when the list is scrolled to the top", () => {
    fakeLayout();
    const { rerender } = render(<Rows ids={["A", "B", "C"]} />);
    const list = screen.getByTestId("results-list");
    expect(list.scrollTop).toBe(0);
    rerender(<Rows ids={["Z", "A", "B", "C"]} />);
    expect(list.scrollTop).toBe(0);
  });

  it("loads more at end", () => {
    const observers = [];
    vi.stubGlobal("IntersectionObserver", class {
      constructor(callback, options) {
        this.callback = callback;
        this.options = options;
        this.disconnected = false;
        observers.push(this);
      }
      observe(target) { this.target = target; }
      disconnect() { this.disconnected = true; }
    });
    const Paged = () => {
      const all = Array.from({ length: 30 }, (_, i) => `row ${i}`);
      const [shown, setShown] = useState(10);
      return (
        <Rows
          ids={all.slice(0, shown)}
          hasMore={shown < all.length}
          itemCount={shown}
          onLoadMore={() => setShown((n) => n + 10)}
          moreLabel="Show more"
        />
      );
    };
    render(<Paged />);
    const list = screen.getByTestId("results-list");
    expect(screen.getAllByText(/^row/)).toHaveLength(10);
    // The end is watched inside the list's own scroll area, not with a button.
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
    expect(observers[0].options.root).toBe(list);

    act(() => observers.at(-1).callback([{ isIntersecting: true }]));
    expect(screen.getAllByText(/^row/)).toHaveLength(20);
    expect(observers[0].disconnected).toBe(true);

    act(() => observers.at(-1).callback([{ isIntersecting: false }]));
    expect(screen.getAllByText(/^row/)).toHaveLength(20);

    act(() => observers.at(-1).callback([{ isIntersecting: true }]));
    expect(screen.getAllByText(/^row/)).toHaveLength(30);
    // Everything is drawn: nothing left to watch.
    expect(observers.every((o) => o.disconnected)).toBe(true);
  });

  it("falls back to a Show more button where the end cannot be watched", () => {
    vi.stubGlobal("IntersectionObserver", undefined);
    const onLoadMore = vi.fn();
    render(<Rows ids={["A"]} hasMore onLoadMore={onLoadMore} itemCount={1} moreLabel="Show more" />);
    fireEvent.click(screen.getByRole("button", { name: "Show more" }));
    expect(onLoadMore).toHaveBeenCalledTimes(1);
  });

  it("draws an empty list without a load-more control", () => {
    render(<Rows ids={[]} />);
    expect(screen.getByTestId("results-list")).toBeEmptyDOMElement();
  });

  it("keeps open batches to half the card, scrolling under their heading", () => {
    expect(aboveListSectionSx).toMatchObject({ flex: "0 1 auto", minHeight: 0, maxHeight: "50%" });
    expect(aboveListBodySx).toMatchObject({ minHeight: 0, overflowY: "auto" });
  });
});

describe("Video Gen queue strip", () => {
  it("queue strip is capped", () => {
    const queue = Array.from({ length: 12 }, (_, i) => ({
      batch_id: `VideoBatch_${i}`,
      display_name: `Batch ${i}`,
      status: i === 0 ? "running" : i < 6 ? "queued" : "completed",
      is_running: i === 0,
      total_videos: 3,
      completed_videos: i < 6 ? 0 : 3,
      failed_videos: 0,
    }));
    render(
      <QueueStrip
        queue={queue}
        confirmCancelBatch={vi.fn()}
        handleClearCompletedQueue={vi.fn()}
        handlePauseBatch={vi.fn()}
        handleResumeBatch={vi.fn()}
      />,
    );
    const strip = screen.getByTestId("video-queue-strip");
    // Every row is kept, finished ones too; the strip scrolls past 172 px instead of growing.
    expect(strip.children).toHaveLength(12);
    expect(queueStripSx).toMatchObject({ maxHeight: 172, overflowY: "auto" });
    expect(strip).toHaveStyle({ maxHeight: "172px", overflowY: "auto" });
  });
});
