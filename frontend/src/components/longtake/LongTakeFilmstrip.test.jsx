import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, it, expect, vi } from "vitest";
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

// The square between keyframes n and n+1 (counted from 1 as shown), which opens its stretch.
const square = (n) => screen.getByRole("button", { name: new RegExp(`^Stretch ${n},`) });
const openStretch = (n) => fireEvent.click(square(n));
const noteBox = () => screen.getByRole("textbox", { name: /what moves in this stretch/i });

beforeEach(() => localStorage.removeItem("longTake.stripZoom"));

const renderStrip = (props) =>
  render(
    <LongTakeFilmstrip
      keyframes={KEYFRAMES}
      segments={SEGMENTS}
      segmentSeconds={5}
      onReorder={vi.fn()}
      onMenu={vi.fn()}
      onSaveMotion={vi.fn()}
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
    // Only the stretch whose two keyframes are still neighbours keeps its note:
    // crane over the docks to rooftops, now the third stretch.
    openStretch(3);
    expect(noteBox()).toHaveValue("stretch 1");
    fireEvent.keyDown(noteBox(), { key: "Escape" });
    openStretch(1);
    expect(noteBox()).toHaveValue("");
    fireEvent.keyDown(noteBox(), { key: "Escape" });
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
      <LongTakeFilmstrip keyframes={answered} segments={SEGMENTS} segmentSeconds={5} onReorder={onReorder} onMenu={vi.fn()} onSaveMotion={vi.fn()} cardRef={() => {}} />,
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
      <LongTakeFilmstrip keyframes={KEYFRAMES} segments={SEGMENTS} segmentSeconds={5} disabled onReorder={onReorder} onMenu={vi.fn()} onSaveMotion={vi.fn()} cardRef={() => {}} />,
    );
    dropAfter("the city at noon", "harbor at dawn");
    await act(async () => {});
    expect(onReorder).not.toHaveBeenCalled();
  });
});

describe("LongTakeFilmstrip stretch notes", () => {
  it("opens a stretch from its square: Enter saves what was typed", () => {
    const onSaveMotion = vi.fn();
    renderStrip({ onSaveMotion });
    expect(screen.queryByText("stretch 1")).not.toBeInTheDocument();
    openStretch(2);
    expect(screen.getByRole("dialog")).toHaveTextContent("Stretch 2: keyframe 2 to 3, 5 s");
    expect(noteBox()).toHaveValue("stretch 1");
    fireEvent.change(noteBox(), { target: { value: "  the camera glides down the empty slope  " } });
    fireEvent.keyDown(noteBox(), { key: "Enter" });
    expect(onSaveMotion).toHaveBeenCalledWith(1, "the camera glides down the empty slope");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("closes on Escape or Cancel without saving, and sends nothing for an unchanged or empty note", () => {
    const onSaveMotion = vi.fn();
    renderStrip({ onSaveMotion });
    openStretch(1);
    fireEvent.change(noteBox(), { target: { value: "something else" } });
    fireEvent.keyDown(noteBox(), { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    openStretch(1);
    expect(noteBox()).toHaveValue("stretch 0");
    fireEvent.change(noteBox(), { target: { value: "another thing" } });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    openStretch(3);
    fireEvent.keyDown(noteBox(), { key: "Enter" });
    openStretch(3);
    fireEvent.change(noteBox(), { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(onSaveMotion).not.toHaveBeenCalled();
  });

  it("keeps Shift+Enter as a new line instead of saving", () => {
    const onSaveMotion = vi.fn();
    renderStrip({ onSaveMotion });
    openStretch(2);
    fireEvent.keyDown(noteBox(), { key: "Enter", shiftKey: true });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(onSaveMotion).not.toHaveBeenCalled();
  });

  it("lets a busy take's note be read but not changed", () => {
    const onSaveMotion = vi.fn();
    renderStrip({ onSaveMotion, disabled: true });
    openStretch(2);
    expect(noteBox()).toHaveValue("stretch 1");
    expect(noteBox()).toHaveAttribute("readonly");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.keyDown(noteBox(), { key: "Enter" });
    expect(onSaveMotion).not.toHaveBeenCalled();
  });

  it("offers the camera turn in the stretch, and marks a stretch that has one", () => {
    const onEditTurn = vi.fn();
    const segments = SEGMENTS.map((s) => (s.index === 2 ? { ...s, turn: { start_s: 1, length_s: 1.5 } } : s));
    renderStrip({ onEditTurn, segments });
    openStretch(3);
    expect(screen.getByText("Turn 1–2.5 s")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /turn/i }));
    expect(onEditTurn).toHaveBeenCalledWith(2);
  });

  it("has no turn button when the owner offers none", () => {
    renderStrip();
    openStretch(1);
    expect(screen.queryByRole("button", { name: /turn/i })).not.toBeInTheDocument();
  });
});

describe("LongTakeFilmstrip wand suggestions", () => {
  it("opens a suggested note in its stretch, Enter keeps it, and the same suggestion never opens again", () => {
    const onSaveMotion = vi.fn();
    const { rerender } = renderStrip({ onSaveMotion, suggestions: {} });
    const again = (suggestions) => rerender(
      <LongTakeFilmstrip keyframes={KEYFRAMES} segments={SEGMENTS} segmentSeconds={5} onReorder={vi.fn()} onMenu={vi.fn()} onSaveMotion={onSaveMotion} cardRef={() => {}} suggestions={suggestions} />,
    );
    again({ 2: { text: "The camera glides into the camp.", at: 1 } });
    expect(screen.getByRole("dialog")).toHaveTextContent("Stretch 3: keyframe 3 to 4");
    expect(noteBox()).toHaveValue("The camera glides into the camp.");
    fireEvent.keyDown(noteBox(), { key: "Enter" });
    expect(onSaveMotion).toHaveBeenCalledWith(2, "The camera glides into the camp.");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    again({ 2: { text: "The camera glides into the camp.", at: 1 } });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    again({ 2: { text: "The camera rises over the camp.", at: 2 } });
    expect(noteBox()).toHaveValue("The camera rises over the camp.");
  });

  it("does not reopen a suggestion that was there before the strip was shown again", () => {
    const suggestions = { 2: { text: "The camera glides into the camp.", at: 1 } };
    const { unmount } = renderStrip({ suggestions: {} });
    unmount();
    renderStrip({ suggestions });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("holds a suggestion for another stretch while the open one has unsaved typing", () => {
    const strip = (suggestions) => (
      <LongTakeFilmstrip keyframes={KEYFRAMES} segments={SEGMENTS} segmentSeconds={5} onReorder={vi.fn()} onMenu={vi.fn()} onSaveMotion={vi.fn()} cardRef={() => {}} suggestions={suggestions} />
    );
    const { rerender } = render(strip({}));
    openStretch(1);
    fireEvent.change(noteBox(), { target: { value: "my own words" } });
    rerender(strip({ 2: { text: "The camera rises over the camp.", at: 3 } }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Stretch 1: keyframe 1 to 2");
    expect(noteBox()).toHaveValue("my own words");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Stretch 3: keyframe 3 to 4");
    expect(noteBox()).toHaveValue("The camera rises over the camp.");
  });

  it("moves to a suggestion for another stretch when the open one is unchanged", () => {
    const strip = (suggestions) => (
      <LongTakeFilmstrip keyframes={KEYFRAMES} segments={SEGMENTS} segmentSeconds={5} onReorder={vi.fn()} onMenu={vi.fn()} onSaveMotion={vi.fn()} cardRef={() => {}} suggestions={suggestions} />
    );
    const { rerender } = render(strip({}));
    openStretch(1);
    rerender(strip({ 2: { text: "The camera rises over the camp.", at: 3 } }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Stretch 3: keyframe 3 to 4");
  });

  it("puts a suggestion for the open stretch in place of the draft", () => {
    const { rerender } = renderStrip();
    openStretch(2);
    fireEvent.change(noteBox(), { target: { value: "half a thought" } });
    rerender(
      <LongTakeFilmstrip keyframes={KEYFRAMES} segments={SEGMENTS} segmentSeconds={5} onReorder={vi.fn()} onMenu={vi.fn()} onSaveMotion={vi.fn()} cardRef={() => {}} suggestions={{ 1: { text: "The crane swings over the docks.", at: 5 } }} />,
    );
    expect(noteBox()).toHaveValue("The crane swings over the docks.");
  });

  it("gives the stretch's own tools the text typed so far", () => {
    const stretchTools = vi.fn((index) => <button type="button">wand {index}</button>);
    renderStrip({ stretchTools });
    openStretch(2);
    expect(screen.getByRole("button", { name: "wand 1" })).toBeInTheDocument();
    fireEvent.change(noteBox(), { target: { value: "a slow drift" } });
    expect(stretchTools).toHaveBeenLastCalledWith(1, "a slow drift");
  });
});

describe("LongTakeFilmstrip zoom", () => {
  const width = () => parseFloat(cardOf("rooftops").style.width);

  it("makes the keyframes bigger or smaller on a wheel turn, and remembers it", () => {
    renderStrip();
    const root = cardOf("rooftops").parentElement;
    const start = width();
    // fireEvent answers false when the handler prevented the page from also scrolling.
    expect(fireEvent.wheel(root, { deltaY: -200 })).toBe(false);
    const bigger = width();
    expect(bigger).toBeGreaterThan(start);
    expect(Number(localStorage.getItem("longTake.stripZoom"))).toBeGreaterThan(1);
    fireEvent.wheel(root, { deltaY: 400 });
    expect(width()).toBeLessThan(bigger);
    for (let i = 0; i < 40; i += 1) fireEvent.wheel(root, { deltaY: -500 });
    expect(width()).toBeLessThanOrEqual(start * 3 + 1);
  });

  it("leaves Shift+wheel to scroll the strip sideways", () => {
    renderStrip();
    const root = cardOf("rooftops").parentElement;
    const start = width();
    expect(fireEvent.wheel(root, { deltaY: -200, shiftKey: true })).toBe(true);
    expect(width()).toBe(start);
  });

  it("leaves a wheel turn the zoom cannot follow to the browser", () => {
    localStorage.setItem("longTake.stripZoom", "3");
    renderStrip();
    const root = cardOf("rooftops").parentElement;
    const start = width();
    expect(fireEvent.wheel(root, { deltaY: -200 })).toBe(true);
    expect(width()).toBe(start);
    // A pinch at the largest size still never zooms the browser page.
    expect(fireEvent.wheel(root, { deltaY: -200, ctrlKey: true })).toBe(false);
    expect(width()).toBe(start);
  });

  it("stops making the keyframes bigger once they fill the strip's height", () => {
    renderStrip();
    const root = cardOf("rooftops").parentElement;
    Object.defineProperty(root, "clientHeight", { configurable: true, value: 200 });
    Object.defineProperty(root, "scrollHeight", { configurable: true, value: 260 });
    const start = width();
    expect(fireEvent.wheel(root, { deltaY: -200 })).toBe(true);
    expect(width()).toBe(start);
    expect(fireEvent.wheel(root, { deltaY: 200 })).toBe(false);
    expect(width()).toBeLessThan(start);
  });

  it("gives each picture the shape it is drawn in", () => {
    renderStrip({ aspect: 832 / 480 });
    const picture = cardOf("rooftops").firstElementChild;
    expect(parseFloat(picture.style.aspectRatio)).toBeCloseTo(832 / 480, 4);
  });
});
