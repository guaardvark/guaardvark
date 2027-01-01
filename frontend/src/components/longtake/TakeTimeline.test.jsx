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
  it("is named, and marks where something dragged in would land", () => {
    show({ dropAt: 1 });
    expect(screen.getByTestId("timeline-title").textContent).toBeTruthy();
    // Before the second clip, which starts 2 of 27 seconds in.
    expect(parseFloat(screen.getByTestId("timeline-drop-line").style.left)).toBeCloseTo((2 / 27) * 100, 3);
  });

  it("marks the end of the row for a drop after the last clip, and nothing when nothing is dragged in", () => {
    show({ dropAt: 3 });
    expect(screen.getByTestId("timeline-drop-line").style.left).toBe("100%");
    show();
    expect(screen.getAllByTestId("timeline-drop-line")).toHaveLength(1);
  });

  it("lays each clip out by where it starts and how long it shows", () => {
    expect(clipTimes(take())).toEqual([{ start: 0, length: 2 }, { start: 2, length: 20 }, { start: 22, length: 5 }]);
    // An even take gives no times: every clip is one clip length.
    expect(clipTimes({ layout: { segment_s: 5 }, plan: { segments: [{}, {}] } })).toEqual([{ start: 0, length: 5 }, { start: 5, length: 5 }]);
  });

  it("marks the clips the next render makes and leaves the kept ones unmarked", () => {
    const now = take({ song: null });
    now.plan.segments = [
      { index: 0, id: "s0", state: "ready", url: "/0.mp4", length_s: 5 },
      { index: 1, id: "s1", state: "out_of_date", url: "/1.mp4", length_s: 3.5, next: { seed: 7, length_s: 3.5, by: "render" } },
      { index: 2, id: "s2", state: "not_made", length_s: 5, next: { seed: 8, length_s: 5, by: "render" } },
    ];
    show({ take: now });
    const clips = screen.getAllByTestId("timeline-clip");
    expect(clips.map((c) => c.getAttribute("data-state"))).toEqual(["ready", "out_of_date", "not_made"]);
    expect(clips.map((c) => Boolean(c.querySelector("[data-testid=timeline-state]")))).toEqual([false, true, true]);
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

  const directedTake = (rows = {}) => {
    const base = plainTake();
    return {
      ...base,
      directions: { headings: ["toward", "away", "left", "right"], bridges: ["continue", "character_turn", "camera_turn", "come_to_rest", "start_moving"] },
      plan: { ...base.plan, segments: base.plan.segments.map((seg, i) => ({ ...seg, ...(rows[i] || {}) })) },
    };
  };
  const directed = (rows, props = {}) => {
    const handlers = { onHeading: vi.fn(), onBridge: vi.fn() };
    render(<TakeTimeline take={directedTake(rows)} locked={false} onMove={vi.fn()} onSpan={vi.fn()} {...handlers} {...props} />);
    return handlers;
  };
  const data = () => ({ setData: vi.fn(), effectAllowed: "" });

  it("gives a clip the heading dropped on it", () => {
    const { onHeading, onBridge } = directed();
    const clips = screen.getAllByTestId("timeline-clip");
    fireEvent.dragStart(screen.getByTestId("direction-heading-toward"), { dataTransfer: data() });
    fireEvent.dragOver(clips[1], { dataTransfer: data(), clientX: 10 });
    fireEvent.drop(screen.getByRole("list"), { dataTransfer: data() });
    expect(onHeading).toHaveBeenCalledWith(1, "toward");
    expect(onBridge).not.toHaveBeenCalled();
  });

  it("puts a bridge point on the join nearest the pointer, never before the first clip", () => {
    const { onBridge } = directed();
    const clips = screen.getAllByTestId("timeline-clip");
    // jsdom boxes have no size, so the pointer counts as right of the middle: the join after the clip.
    fireEvent.dragStart(screen.getByTestId("direction-bridge-come_to_rest"), { dataTransfer: data() });
    fireEvent.dragOver(clips[0], { dataTransfer: data(), clientX: 10 });
    fireEvent.drop(screen.getByRole("list"), { dataTransfer: data() });
    expect(onBridge).toHaveBeenLastCalledWith(1, "come_to_rest");
    // Past the last clip there is no join; it lands on the one where that clip begins.
    fireEvent.dragStart(screen.getByTestId("direction-bridge-continue"), { dataTransfer: data() });
    fireEvent.dragOver(clips[2], { dataTransfer: data(), clientX: 10 });
    fireEvent.drop(screen.getByRole("list"), { dataTransfer: data() });
    expect(onBridge).toHaveBeenLastCalledWith(2, "continue");
  });

  it("shows what is placed, says when the clip did not do it, and takes it off on a click", () => {
    const { onHeading, onBridge } = directed({
      1: { state: "ready", heading: "toward", heading_kept: false, heading_read: "away", bridge_point: "come_to_rest", bridge_kept: true },
      2: { heading: "left" },
    });
    const headings = screen.getAllByTestId("timeline-heading");
    expect(headings).toHaveLength(2);
    expect(headings[0]).toHaveAttribute("data-kept", "false");
    expect(headings[0]).toHaveAttribute("title", expect.stringContaining("no frame read shows"));
    expect(headings[1]).not.toHaveAttribute("data-kept");
    const bridge = screen.getByTestId("timeline-bridge");
    expect(bridge).toHaveAttribute("data-kept", "true");
    expect(bridge).toHaveAccessibleName(/From clip 1 into clip 2: Comes to rest/);
    fireEvent.click(bridge);
    expect(onBridge).toHaveBeenCalledWith(1, null);
    fireEvent.click(headings[1]);
    expect(onHeading).toHaveBeenCalledWith(2, null);
  });

  it("offers no directions on a locked take or one whose view lists none", () => {
    directed({}, { locked: true });
    expect(screen.queryByTestId("timeline-directions")).toBeNull();
    render(<TakeTimeline take={plainTake()} locked={false} onMove={vi.fn()} onSpan={vi.fn()} onHeading={vi.fn()} onBridge={vi.fn()} />);
    expect(screen.queryByTestId("timeline-directions")).toBeNull();
  });

  it("offers no dragging while the take is locked", () => {
    show({ locked: true });
    expect(screen.queryByTestId("timeline-edge")).toBeNull();
    expect(screen.getAllByTestId("timeline-clip")[0]).toHaveAttribute("draggable", "false");
  });
  it("moves the player when the ruler is pressed or dragged, and shows where it is", () => {
    const player = { timeOf: vi.fn(() => 2.5), seek: vi.fn() };
    render(<TakeTimeline take={take()} onMove={() => {}} onSpan={() => {}} player={player} />);
    const ruler = screen.getByTestId("timeline-ruler");
    const row = ruler.parentElement;
    row.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 60, right: 1000, bottom: 60 });
    const head = screen.getByTestId("timeline-playhead");
    expect(head.dataset.at).toBe("2.5");
    fireEvent.pointerDown(ruler, { button: 0, clientX: 500 });
    expect(player.seek).toHaveBeenLastCalledWith(13.5);
    fireEvent.pointerMove(window, { clientX: 250 });
    expect(player.seek).toHaveBeenLastCalledWith(6.75);
    fireEvent.pointerUp(window, { clientX: 250 });
    fireEvent.pointerMove(window, { clientX: 900 });
    expect(player.seek).toHaveBeenCalledTimes(2);
  });

  it("makes the clips taller when the strip under them is dragged, and keeps the height", () => {
    window.localStorage.removeItem("guaardvark.longTake.timelineHeight");
    const { unmount } = render(<TakeTimeline take={take()} onMove={() => {}} onSpan={() => {}} />);
    const track = screen.getByRole("list");
    expect(track.dataset.height).toBe("46");
    fireEvent.pointerDown(screen.getByTestId("timeline-height"), { button: 0, clientY: 100 });
    fireEvent.pointerMove(window, { clientY: 160 });
    expect(track.dataset.height).toBe("106");
    fireEvent.pointerUp(window, { clientY: 160 });
    unmount();
    render(<TakeTimeline take={take()} onMove={() => {}} onSpan={() => {}} />);
    expect(screen.getByRole("list").dataset.height).toBe("106");
    window.localStorage.removeItem("guaardvark.longTake.timelineHeight");
  });
});
