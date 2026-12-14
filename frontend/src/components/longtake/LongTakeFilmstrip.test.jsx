import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import LongTakeFilmstrip from "./LongTakeFilmstrip";

const KEYFRAMES = ["harbor at dawn", "crane over the docks", "rooftops", "the city at noon"].map((frame, index) => ({
  index, frame, status: "pending", source: "render",
}));
const SEGMENTS = [0, 1, 2].map((index) => ({ index, motion: `stretch ${index}` }));

const frames = () => screen.getAllByTitle(/./).filter((el) => el.tagName === "SPAN").map((el) => el.textContent)
  .filter((text) => KEYFRAMES.some((k) => k.frame === text));

const cardOf = (frame) => screen.getByTitle(frame).closest("[draggable]");

// Drags the card with `fromFrame` and drops it just after the card with `toFrame`
// (the right half of a card is the slot after it).
const dropAfter = (fromFrame, toFrame) => {
  const source = cardOf(fromFrame);
  const target = cardOf(toFrame);
  target.getBoundingClientRect = () => ({ left: 0, width: 100, top: 0, height: 100, right: 100, bottom: 100 });
  const dataTransfer = { setData: () => {}, effectAllowed: "" };
  fireEvent.dragStart(source, { dataTransfer });
  fireEvent.dragOver(target, { clientX: 90, dataTransfer });
  fireEvent.drop(target, { dataTransfer });
};

const renderStrip = (props) =>
  render(
    <LongTakeFilmstrip
      keyframes={KEYFRAMES}
      segments={SEGMENTS}
      segmentSeconds={5}
      onReorder={vi.fn()}
      onMenu={vi.fn()}
      cardRef={() => {}}
      {...props}
    />,
  );

describe("LongTakeFilmstrip reorder", () => {
  it("sends the new order and shows it while the reorder is on its way", async () => {
    let settle;
    const onReorder = vi.fn(() => new Promise((resolve) => { settle = resolve; }));
    renderStrip({ onReorder });
    dropAfter("the city at noon", "harbor at dawn");
    await act(async () => {});
    expect(onReorder).toHaveBeenCalledWith([0, 3, 1, 2]);
    expect(frames()).toEqual(["harbor at dawn", "the city at noon", "crane over the docks", "rooftops"]);
    // Only the stretch whose two keyframes are still neighbours keeps its note.
    expect(screen.getByText("stretch 1")).toBeInTheDocument();
    expect(screen.queryByText("stretch 0")).not.toBeInTheDocument();
    expect(cardOf("rooftops")).toHaveAttribute("draggable", "false");
    await act(async () => settle(null));
  });

  it("goes back to the take's order when the reorder fails", async () => {
    let fail;
    const onReorder = vi.fn(() => new Promise((_, reject) => { fail = reject; }));
    renderStrip({ onReorder });
    dropAfter("harbor at dawn", "rooftops");
    await act(async () => {});
    expect(onReorder).toHaveBeenCalledWith([1, 2, 0, 3]);
    expect(frames()[0]).toBe("crane over the docks");
    await act(async () => fail(new Error("the keyframes stage is running")));
    expect(frames()).toEqual(KEYFRAMES.map((k) => k.frame));
    expect(cardOf("harbor at dawn")).toHaveAttribute("draggable", "true");
  });

  it("shows the take the reorder answered with", async () => {
    let settle;
    const onReorder = vi.fn(() => new Promise((resolve) => { settle = resolve; }));
    const { rerender } = renderStrip({ onReorder });
    dropAfter("the city at noon", "harbor at dawn");
    await act(async () => {});
    const answered = [KEYFRAMES[2], KEYFRAMES[0], KEYFRAMES[1], KEYFRAMES[3]].map((k, index) => ({ ...k, index }));
    rerender(
      <LongTakeFilmstrip keyframes={answered} segments={SEGMENTS} segmentSeconds={5} onReorder={onReorder} onMenu={vi.fn()} cardRef={() => {}} />,
    );
    expect(frames()).toEqual(answered.map((k) => k.frame));
    await act(async () => settle({}));
    expect(frames()).toEqual(answered.map((k) => k.frame));
  });

  it("sends nothing for a drop that changes nothing, or while the take is locked", async () => {
    const onReorder = vi.fn();
    const { rerender } = renderStrip({ onReorder });
    dropAfter("crane over the docks", "crane over the docks");
    await act(async () => {});
    rerender(
      <LongTakeFilmstrip keyframes={KEYFRAMES} segments={SEGMENTS} segmentSeconds={5} disabled onReorder={onReorder} onMenu={vi.fn()} cardRef={() => {}} />,
    );
    dropAfter("the city at noon", "harbor at dawn");
    await act(async () => {});
    expect(onReorder).not.toHaveBeenCalled();
  });
});
