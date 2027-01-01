import React from "react";
import { describe, it, expect, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { schedule, issues, pose, comparePixels, stripMarks } from "./timeline";
import ForkTake from "./ForkTake";
import CameraPreview from "./CameraPreview";
import RenderReview from "./RenderReview";

const layout = { frames_per_segment: 81, fps: 16 };
const segments = [{ index: 0, frames: 60 }, { index: 1, turn: { start_s: 1, length_s: 1 } }];
const take = { layout, id: "test", settings: { width: 640, height: 352 },
  plan: { move: "push_in", segments, keyframes: [0, 1, 2].map((index) => ({ index, source: "nest" })) },
  seams: { frames: 280, flag_ratio: 2, hardest_jumps: [{ frame: 160, ratio: 3 }],
    extended: { rows: [{ frame: 160, flags: ["direction", "speed"] }] } } };

describe("The strip under the player", () => {
  const seams = { frames: 243, flag_ratio: 1.5, cuts: [81], rows: [{ seam: 1, frame: 162, ratio: 6.2, flagged: true }],
    hardest_jumps: [{ frame: 90, ratio: 2.1, flagged: true }, { frame: 1, ratio: 1.9, flagged: false }] };
  const shown = (result) => result.marks.map((mark) => [mark.kind, mark.frame, mark.hot]);

  it("marks the movement inside a Long Take", () => {
    const strip = stripMarks(seams);
    expect(shown(strip)).toEqual([["join", 162, true], ["jump", 90, true], ["jump", 1, false], ["cut", 81, false]]);
    expect(strip.standOut).toBe(1);
  });

  it("leaves it out on a described video, and keeps a join that broke", () => {
    const strip = stripMarks(seams, true);
    expect(shown(strip)).toEqual([["join", 162, true], ["cut", 81, false]]);
    expect(strip.standOut).toBe(1);
    expect(stripMarks({ ...seams, rows: [] }, true).standOut).toBe(0);
  });
});

describe("Long Take camera", () => {
  it("places quick turns after shortened stretches", () => {
    const legs = schedule(segments, layout);
    expect(legs[1].start).toBe(3.75);
    expect(legs[1].end).toBe(8.75);
    const opacity = (t) => pose(legs[1], t, "other", {}, {}, 2)[1].opacity;
    expect([opacity(4), opacity(5.25), opacity(6)]).toEqual([0, 0.5, 1]);
    expect(issues(take, 8.75)).toEqual([{ at: 5, planned: true, flags: ["jump", "direction", "speed"] }]);
  });
  it("eases the pan and clamps the zoom origin to the scene", () => {
    const leg = { start: 0, end: 4, ease: "in" };
    expect(pose(leg, 2, "pan_right", { shift_step: 0.5 })[0].transform).toBe("translate(-12.5%, 0%)");
    expect(pose(leg, 4, "push_in", { nest_anchor: [0, 1] }, {}, 2)[0].transformOrigin).toBe("0% 100%");
  });
  it("distinguishes brightness from changed composition", () => {
    const a = [0,0,0,255,255,255,255,255];
    expect(comparePixels(a, a)).toBeNull();
    expect(comparePixels(a, [...a.slice(4), ...a.slice(0,4)])).toBe("composition");
    expect(comparePixels(a, Array(8).fill(255))).toBe("lighting");
  });
  it("only submits changed stretches", () => {
    const save = vi.fn();
    render(<CameraPreview take={take} locked={false} save={save} nest={{ moves: ["push_in"], default_zoom: 1.63 }} shift={{}} />);
    fireEvent.change(screen.getByRole("slider", { name: "Stretch 1 duration" }), { target: { value: 56 } });
    fireEvent.click(screen.getByText("Apply camera changes"));
    expect(save.mock.calls[0][0].segments).toEqual([{ index: 0, frames: 56, direction: "push_in", ease: "linear" }]);
  });
  it("copies only the chosen range and keeps the new continuation separate", () => {
    const create = vi.fn();
    const plan = { ...take.plan, keyframes: take.plan.keyframes.map((k) => ({
      ...k, t: k.index * 5, status: "done", url: "/still.png",
    })) };
    render(<ForkTake take={{ ...take, plan, final_url: "/video.mp4" }} limits={{
      min_s: 4, segment_s: 5, lengths: [{ duration_s: 5 }],
    }} create={create} />);
    fireEvent.click(screen.getByText("Copy range"));
    expect(create).toHaveBeenCalledWith({ mode: "range", start: 0, end: 2 });
    fireEvent.change(screen.getByLabelText("What happens next?"), { target: { value: "A garden" } });
    fireEvent.click(screen.getByText("Create continuation draft"));
    expect(create).toHaveBeenCalledWith({ mode: "continue", brief: "A garden", duration_s: 5 });
  });
  it("shows the original framing at both ends of a pull-back", () => {
    const leg = { start: 0, end: 5 };
    const frame = (at) => pose(leg, at, "pull_back", {}, {}, 2);
    expect(frame(0)[0]).toMatchObject({ transform: "scale(1)", opacity: 1 });
    expect(frame(5)[0].opacity).toBe(0);
    expect(frame(5)[1].transform).toBe("scale(1)");
  });
  it("requires explicit confirmation to delete an older render", () => {
    const history = vi.fn();
    const versions = [{ id: "a", url: "/api/old.mp4", current: false }];
    render(<MemoryRouter><RenderReview take={{ ...take, versions, final_url: "/api/new.mp4" }} history={history} /></MemoryRouter>);
    fireEvent.click(screen.getByText("Delete version"));
    expect(history).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("Delete video files permanently"));
    expect(history).toHaveBeenCalledWith("delete", "a");
  });
  it("says why a render could not be sent to the Cut card", async () => {
    const real = globalThis.fetch;
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: false, status: 404, statusText: "Not Found" });
    try {
      render(<MemoryRouter><RenderReview take={{ ...take, final_url: "/api/new.mp4" }} history={vi.fn()} /></MemoryRouter>);
      fireEvent.click(screen.getByText("Add the video to the timeline"));
      expect(await screen.findByText(/Could not copy the render into the local media library\. Not Found/)).toBeTruthy();
    } finally {
      globalThis.fetch = real;
    }
  });
});
