import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";

vi.mock("../../api/longTakeService", () => ({ longTakeFileUrl: (url) => url }));

import TakeTimeline, { clipTimes, tickStep, zoomAfterWheel } from "./TakeTimeline";

const take = (extra = {}) => ({
  id: "ls_1",
  duration_s: 32,
  layout: { segment_s: 5 },
  song: { name: "carol.wav", duration_s: 60, offset_s: 0, span: [1, 24.75] },
  plan: {
    keyframes: [{ index: 0, url: "/a.png" }, { index: 1, url: "/b.png" }, { index: 2, url: "/c.png" }],
    segments: [
      { index: 0, id: "s0", own: { name: "intro.mp4" }, start_s: 0, length_s: 2 },
      { index: 1, id: "s1", sing: true, voice: [2, 22], start_s: 2, length_s: 20 },
      { index: 2, id: "s2", sing: false, voice: [22, 27], start_s: 22, length_s: 5 },
    ],
  },
  ...extra,
});

const show = (props = {}) => {
  const handlers = { onMove: vi.fn(), onSpan: vi.fn(), onSelect: vi.fn() };
  render(<TakeTimeline take={take()} locked={false} {...handlers} {...props} />);
  return handlers;
};

describe("TakeTimeline", () => {
  it("lays each clip out by where it starts and how long it shows", () => {
    expect(clipTimes(take())).toEqual([{ start: 0, length: 2 }, { start: 2, length: 20 }, { start: 22, length: 5 }]);
    // An even take gives no times: every clip is one clip length.
    expect(clipTimes({ layout: { segment_s: 5 }, plan: { segments: [{}, {}] } })).toEqual([{ start: 0, length: 5 }, { start: 5, length: 5 }]);
  });

  it("shows a clip per row, naming the video brought in and the clip that sings", () => {
    show();
    const clips = screen.getAllByTestId("timeline-clip");
    expect(clips.map((c) => c.getAttribute("data-kind"))).toEqual(["own", "sings", "plain"]);
    expect(clips[0]).toHaveAccessibleName(/intro\.mp4/);
    // Only the clip that sings has an edge to drag.
    expect(screen.getAllByTestId("timeline-edge")).toHaveLength(1);
  });

  const plainTake = () => ({
    id: "ls_2",
    layout: { segment_s: 5 },
    clip_length: { min_s: 2.5, max_s: 5, step_s: 0.25 },
    plan: {
      keyframes: [{ index: 0, url: "/a.png" }, { index: 1, url: "/b.png" }, { index: 2, url: "/c.png" }],
      segments: [{ index: 0, id: "s0" }, { index: 1, id: "s1" }, { index: 2, id: "s2" }],
    },
  });

  it("shows a take with no song too, every clip with an edge to drag", () => {
    render(<TakeTimeline take={plainTake()} locked={false} onMove={vi.fn()} onSpan={vi.fn()} />);
    expect(screen.getAllByTestId("timeline-clip").map((c) => c.getAttribute("data-kind"))).toEqual(["plain", "plain", "plain"]);
    expect(screen.getAllByTestId("timeline-edge")).toHaveLength(3);
    expect(screen.getAllByTestId("timeline-edge")[0]).toHaveAttribute("title", expect.stringContaining("2.5 to 5 seconds"));
  });

  it("gives a clip no edge when the model renders one length only", () => {
    const fixed = { ...plainTake(), clip_length: { min_s: 5, max_s: 5, step_s: 0.25 } };
    render(<TakeTimeline take={fixed} locked={false} onMove={vi.fn()} onSpan={vi.fn()} />);
    expect(screen.queryByTestId("timeline-edge")).toBeNull();
  });

  it("sets a clip's length from where its edge is let go, within what the model renders", () => {
    const onSpan = vi.fn();
    render(<TakeTimeline take={plainTake()} locked={false} onMove={vi.fn()} onSpan={onSpan} />);
    const inner = screen.getByRole("list").parentElement;
    inner.getBoundingClientRect = () => ({ width: 1500, left: 0, top: 0, right: 1500, bottom: 60, height: 60 });
    // 15 s across 1500 px: 100 px a second.
    fireEvent.pointerDown(screen.getAllByTestId("timeline-edge")[1], { clientX: 1000 });
    fireEvent.pointerUp(window, { clientX: 880 });
    expect(onSpan).toHaveBeenLastCalledWith(1, 3.75);
    fireEvent.pointerDown(screen.getAllByTestId("timeline-edge")[1], { clientX: 1000 });
    fireEvent.pointerUp(window, { clientX: 100 });
    expect(onSpan).toHaveBeenLastCalledWith(1, 2.5);
  });

  it("opens the clip's menu on a right-click", () => {
    const onMenu = vi.fn();
    render(<TakeTimeline take={plainTake()} locked={false} onMove={vi.fn()} onSpan={vi.fn()} onMenu={onMenu} />);
    fireEvent.contextMenu(screen.getAllByTestId("timeline-clip")[2]);
    expect(onMenu).toHaveBeenCalledWith(expect.anything(), 2);
  });

  it("moves a clip dropped on another place in the row", () => {
    const { onMove } = show();
    const clips = screen.getAllByTestId("timeline-clip");
    const data = { setData: vi.fn(), effectAllowed: "" };
    fireEvent.dragStart(clips[0], { dataTransfer: data });
    // jsdom gives every box no size, so the pointer is never left of the middle: the drop goes after the clip.
    fireEvent.dragOver(clips[2], { dataTransfer: data, clientX: 10 });
    fireEvent.drop(screen.getByRole("list"), { dataTransfer: data });
    expect(onMove).toHaveBeenCalledWith([1, 2, 0]);
  });

  it("zooms in on Ctrl and the wheel, and leaves a plain wheel turn to the page", () => {
    show();
    const timeline = screen.getByTestId("take-timeline");
    fireEvent.wheel(timeline, { deltaY: -100 });
    expect(timeline).toHaveAttribute("data-zoom", "1");
    expect(screen.queryByTestId("timeline-zoom-reset")).toBeNull();
    fireEvent.wheel(timeline, { deltaY: -100, ctrlKey: true });
    fireEvent.wheel(timeline, { deltaY: -100, ctrlKey: true });
    expect(Number(timeline.getAttribute("data-zoom"))).toBeCloseTo(Math.exp(0.5), 1);
    // Out again never goes past the whole take.
    for (let n = 0; n < 6; n += 1) fireEvent.wheel(timeline, { deltaY: 100, ctrlKey: true });
    expect(timeline).toHaveAttribute("data-zoom", "1");
  });

  it("goes back to the whole take from the zoom button", () => {
    show();
    const timeline = screen.getByTestId("take-timeline");
    fireEvent.wheel(timeline, { deltaY: -300, ctrlKey: true });
    fireEvent.click(screen.getByTestId("timeline-zoom-reset"));
    expect(timeline).toHaveAttribute("data-zoom", "1");
  });

  it("keeps the zoom within its limits and the ruler readable", () => {
    expect(zoomAfterWheel(1, 100)).toBe(1);
    expect(zoomAfterWheel(23, -400, 24)).toBe(24);
    expect(zoomAfterWheel(2, -100, 1.5)).toBe(1.5);
    // A pinch sends small turns; each counts for more.
    expect(zoomAfterWheel(1, -10)).toBeGreaterThan(zoomAfterWheel(1, -60) / 1.1);
    expect(tickStep(8)).toBe(10);
    expect(tickStep(100)).toBe(1);
    expect(tickStep(400)).toBe(0.25);
  });

  it("offers no dragging while the take is locked", () => {
    show({ locked: true });
    expect(screen.queryByTestId("timeline-edge")).toBeNull();
    expect(screen.getAllByTestId("timeline-clip")[0]).toHaveAttribute("draggable", "false");
  });
});
