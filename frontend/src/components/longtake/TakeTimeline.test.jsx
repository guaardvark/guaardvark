import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";

vi.mock("../../api/longTakeService", () => ({ longTakeFileUrl: (url) => url }));

import TakeTimeline, { clipTimes } from "./TakeTimeline";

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

  it("is not shown for a take with no song and no video brought in", () => {
    const even = take({ song: null });
    even.plan.segments = even.plan.segments.map(({ own: _own, ...seg }) => seg);
    const { container } = render(<TakeTimeline take={even} locked={false} onMove={vi.fn()} onSpan={vi.fn()} />);
    expect(container).toBeEmptyDOMElement();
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

  it("offers no dragging while the take is locked", () => {
    show({ locked: true });
    expect(screen.queryByTestId("timeline-edge")).toBeNull();
    expect(screen.getAllByTestId("timeline-clip")[0]).toHaveAttribute("draggable", "false");
  });
});
