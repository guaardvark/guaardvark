import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import CutTimeline, { gapAt } from "../CutTimeline";
import { placesOf } from "../cutClips";

const facts = { 1: { seconds: 6, width: 1920, height: 1080, fps: 30 }, 2: { seconds: 3, width: 1280, height: 720, fps: 24 } };
const clips = [{ uid: "a", id: 1, filename: "harbor.mp4" }, { uid: "b", id: 2, filename: "pier.mp4" }];
const player = (now = 0) => ({ toggle: vi.fn(), seek: vi.fn(), subscribe: () => () => {}, watch: () => () => {}, time: { current: now },
  state: { current: { playing: false, shown: { slot: 0, key: null }, broken: null } }, total: 9 });

const show = (props = {}) => {
  const calls = Object.fromEntries(["onBackToTimeline", "onMake", "onCloseNote", "onDropFiles", "onDropItems", "onDropTakeClip", "onWatch", "onShowInLibrary", "onMove", "onTrim", "onSplit", "onRemove",
    "onRemoveSong", "onSongVolume", "onClipVolume", "onUndo"].map((name) => [name, vi.fn()]));
  const shown = props.clips || clips;
  render(<CutTimeline clips={shown} facts={facts} places={placesOf(shown, facts)} song={null} clipVolume={1} player={player()} plays sizeText="" mode={null}
    engine="there" work={null} uploading={null} note={null} canUndo {...calls} {...props} />);
  return calls;
};
const LIBRARY = "application/x-guaardvark-library";
const libraryDrag = (items) => ({ dataTransfer: {
  types: [LIBRARY, `${LIBRARY}-all`, `${LIBRARY}-${items[0].kind}`], files: [],
  getData: (type) => (type === `${LIBRARY}-all` ? JSON.stringify(items) : type === LIBRARY ? JSON.stringify(items[0]) : ""),
} });
// jsdom's drag and pointer events carry no position of their own.
const at = (target, type, x, init = {}) => {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.assign(event, { clientX: x, clientY: 50, button: 0, ...init });
  fireEvent(target, event);
};

describe("the timeline", () => {
  it("is there and takes drops before anything is on it", () => {
    const calls = show({ clips: [] });
    expect(screen.getByText(/Drag videos here/)).toBeInTheDocument();
    expect(screen.getByTestId("cut-timeline-make")).toBeDisabled();
    const item = { id: 7, kind: "video", filename: "quay.mp4" };
    at(screen.getByTestId("cut-timeline"), "drop", 0, libraryDrag([item]));
    expect(calls.onDropItems).toHaveBeenCalledWith([item], 0);
  });

  it("finds the gap a moment is nearest to", () => {
    const places = placesOf(clips, facts);
    expect([0, 2.9, 3.1, 7, 8, 30].map((t) => gapAt(places, t))).toEqual([0, 0, 1, 1, 2, 2]);
  });

  it("shows where a dragged video lands, and puts all of them there", () => {
    const calls = show();
    const items = [{ id: 7, kind: "video", filename: "x.mp4" }, { id: 8, kind: "video", filename: "y.mp4" }];
    const root = screen.getByTestId("cut-timeline");
    // Nothing is laid out in jsdom, so a second is as wide as the least the row is drawn at.
    at(root, "dragover", 20, libraryDrag(items));
    expect(screen.getByTestId("cut-timeline-line")).toHaveAttribute("data-gap", "1");
    at(root, "drop", 20, libraryDrag(items));
    expect(calls.onDropItems).toHaveBeenCalledWith(items, 1);
    expect(screen.queryByTestId("cut-timeline-line")).toBeNull();
  });

  it("takes a ready clip dragged from a take's row", () => {
    const calls = show();
    const type = "application/x-guaardvark-take-clip";
    const clip = { take: "ls_000000000001", clip: "s0" };
    at(screen.getByTestId("cut-timeline"), "drop", 0, { dataTransfer: { types: [type], files: [], getData: (asked) => (asked === type ? JSON.stringify(clip) : "") } });
    expect(calls.onDropTakeClip).toHaveBeenCalledWith(clip, 0);
  });

  it("shows a song's place under the clips instead of a line", () => {
    show();
    at(screen.getByTestId("cut-timeline"), "dragover", 20, libraryDrag([{ id: 9, kind: "audio", filename: "s.mp3" }]));
    expect(screen.queryByTestId("cut-timeline-line")).toBeNull();
    expect(screen.getByTestId("cut-timeline-song")).toBeInTheDocument();
  });

  it("moves a clip, and leaves it where it was on Escape", () => {
    const calls = show();
    const clip = screen.getAllByTestId("cut-timeline-clip")[0];
    at(clip, "pointerdown", 5); at(window, "pointermove", 34); at(window, "pointerup", 34);
    expect(calls.onMove).toHaveBeenCalledWith("a", 2);
    at(clip, "pointerdown", 5); at(window, "pointermove", 34); fireEvent.keyDown(window, { key: "Escape" }); at(window, "pointerup", 34);
    expect(calls.onMove).toHaveBeenCalledTimes(1);
  });

  it("trims by an edge, and a click on one changes nothing", () => {
    const calls = show();
    const end = screen.getAllByTestId("cut-timeline-end")[0];
    at(end, "pointerdown", 24); at(window, "pointerup", 24);
    expect(calls.onTrim).not.toHaveBeenCalled();
    at(end, "pointerdown", 24); at(window, "pointermove", 16); at(window, "pointerup", 16);
    expect(calls.onTrim).toHaveBeenCalledWith("a", [0, 4]);
  });

  it("removes with the X and with Delete, and Delete goes on to the next clip", () => {
    const calls = show();
    at(screen.getAllByTestId("cut-timeline-clip")[0], "pointerdown", 5); at(window, "pointerup", 5);
    fireEvent.keyDown(window, { key: "Delete" });
    fireEvent.keyDown(window, { key: "Delete" });
    expect(calls.onRemove.mock.calls).toEqual([["a"], ["b"]]);
  });

  it("splits at the playhead only where that leaves two pieces", () => {
    const calls = show({ player: player(4) });
    fireEvent.click(screen.getByRole("button", { name: /Split the clip/ }));
    expect(calls.onSplit).toHaveBeenCalledWith(4);
  });

  it("does not offer a split at the very start", () => {
    show();
    expect(screen.getByRole("button", { name: /Split the clip/ })).toBeDisabled();
  });

  it("says when the video is not made from the timeline as it lies, with the way back", () => {
    const calls = show({ mode: "bars" });
    expect(screen.getByTestId("cut-timeline-mode")).toHaveTextContent(/song's bars/);
    fireEvent.click(screen.getByRole("button", { name: "Use the timeline as it is" }));
    expect(calls.onBackToTimeline).toHaveBeenCalled();
  });

  it("makes the video, and offers it when it is done", () => {
    const calls = show({ work: { ready: true, busy: false, part: null, failed: null, done: { url: "/x.mp4", name: "Cut.mp4" } } });
    fireEvent.click(screen.getByTestId("cut-timeline-make"));
    expect(calls.onMake).toHaveBeenCalled();
    expect(screen.getByRole("link", { name: "Download" })).toHaveAttribute("href", "/x.mp4");
    fireEvent.click(screen.getByRole("button", { name: "Watch the finished video" }));
    expect(calls.onWatch).toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Show in the Library" }));
    expect(calls.onShowInLibrary).toHaveBeenCalled();
  });
});
