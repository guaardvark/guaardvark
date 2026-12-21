import React from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import ClipRow from "./ClipRow";

const take = (states = ["ready", "out_of_date", "making", "not_made", "not_made"], extra = {}) => ({
  id: "ls_000000000001",
  settings: { width: 1280, height: 736 },
  plan: {
    keyframes: states.map((_, index) => ({ index, id: `k${index}`, frame: `picture ${index + 1}`, status: "done", url: `/k${index}.png` })),
    segments: states.map((state, index) => ({
      index, id: `s${index}`, motion: index === 1 ? "she turns" : "", state,
      url: ["ready", "out_of_date"].includes(state) ? `/clip${index}.mp4` : null,
      versions: index === 0 ? [{ id: "v1", url: "/old0.mp4", seed: 4 }] : [],
    })),
  },
  ...extra,
});

const handlers = () => ({
  onSelect: vi.fn(), onNote: vi.fn(), onAddPicture: vi.fn(), onReplacePicture: vi.fn(), onDelete: vi.fn(),
  onMove: vi.fn(), onRedo: vi.fn(), onPick: vi.fn(), onDeleteVersion: vi.fn(), onBetween: vi.fn(),
});

const show = (props = {}) => {
  const h = handlers();
  render(<ClipRow take={take()} locked={false} selected={null} {...h} {...props} />);
  return h;
};

describe("ClipRow", () => {
  it("shows one clip for every picture, each with its state in plain words", () => {
    show();
    expect(screen.getAllByTestId("clip-state").map((el) => el.textContent)).toEqual(
      ["Ready", "Needs remaking", "Making…", "Not made", "Not made"]);
  });

  it("has a note between each pair of pictures and an ending note after the last", () => {
    show();
    const notes = screen.getAllByRole("textbox");
    expect(notes).toHaveLength(5);
    expect(screen.getByRole("textbox", { name: "Ending" })).toBe(notes[4]);
    expect(notes[1].value).toBe("she turns");
  });

  it("saves a note when the person leaves the box, and only if it changed", () => {
    const h = show();
    const note = screen.getAllByRole("textbox")[0];
    fireEvent.blur(note);
    expect(h.onNote).not.toHaveBeenCalled();
    fireEvent.change(note, { target: { value: "he waves" } });
    fireEvent.blur(note);
    expect(h.onNote).toHaveBeenCalledWith(0, "he waves");
  });

  it("offers Redo on a clip that exists and remakes only that one", () => {
    const h = show();
    const redo = screen.getAllByRole("button", { name: "Redo" });
    expect(redo).toHaveLength(2);
    fireEvent.click(redo[1]);
    expect(h.onRedo).toHaveBeenCalledWith(1);
  });

  it("keeps an out-of-date clip playable", () => {
    const h = show();
    fireEvent.click(screen.getAllByRole("button", { name: "Play" })[1]);
    expect(h.onSelect).toHaveBeenCalledWith(1);
  });

  it("lets an earlier version be brought back or deleted", () => {
    const h = show();
    fireEvent.click(screen.getByRole("button", { name: "1 earlier version" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Use earlier version 1" }));
    expect(h.onPick).toHaveBeenCalledWith(0, "v1");
    fireEvent.click(screen.getByRole("button", { name: "1 earlier version" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete earlier version 1" }));
    expect(h.onDeleteVersion).toHaveBeenCalledWith(0, "v1");
  });

  it("while clips are being made a picture can still be added, and nothing else changed", () => {
    show({ locked: true });
    expect(screen.getByRole("button", { name: "Add picture" })).toBeEnabled();
    screen.getAllByRole("button", { name: "Delete" }).forEach((button) => expect(button).toBeDisabled());
    screen.getAllByRole("textbox").forEach((box) => expect(box).toBeDisabled());
  });

  it("adds a picture from the library or from a description", () => {
    const h = show();
    fireEvent.click(screen.getByRole("button", { name: "Add picture" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Choose or upload a picture" }));
    expect(h.onAddPicture).toHaveBeenCalledWith("library");
    fireEvent.click(screen.getByRole("button", { name: "Add picture" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Describe a picture to draw" }));
    expect(h.onAddPicture).toHaveBeenCalledWith("describe");
  });

  it("moves a picture one place and deletes one", () => {
    const h = show();
    const second = screen.getAllByTestId("clip-card")[1];
    fireEvent.click(within(second).getByRole("button", { name: "Move earlier" }));
    expect(h.onMove).toHaveBeenCalledWith([1, 0, 2, 3, 4]);
    fireEvent.click(within(second).getByRole("button", { name: "Delete" }));
    expect(h.onDelete).toHaveBeenCalledWith(1, expect.anything());
  });

  it("says when a picture is still to be drawn", () => {
    const t = take(["waiting_picture"]);
    t.plan.keyframes[0] = { index: 0, id: "k0", frame: "a red barn at dusk", status: "pending", url: null };
    render(<ClipRow take={t} locked={false} selected={null} {...handlers()} />);
    expect(screen.getByTestId("clip-state").textContent).toBe("Picture not made");
    expect(screen.getByText("a red barn at dusk")).toBeInTheDocument();
  });

  it("warns about two pictures that show different places and offers to paint one between", () => {
    const t = take(["ready", "ready", "ready"]);
    t.plan.segments[1].shares_little = true;
    t.plan.segments[2].shares_little = true; // the ending has no second picture: never shown
    const h = handlers();
    render(<ClipRow take={t} locked={false} selected={null} {...h} />);
    expect(screen.getAllByText(/show different places/)).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Paint a picture between" }));
    expect(h.onBetween).toHaveBeenCalledWith(1);
  });

  it("shows a painted picture after the one it follows, to use or discard", () => {
    const t = take(["ready", "ready"]);
    t.plan.proposals = [{ id: "p1", url: "/between.png", after_index: 0, direction: "right" }];
    const h = { ...handlers(), onSettleBetween: vi.fn() };
    render(<ClipRow take={t} locked={false} selected={null} {...h} />);
    expect(screen.getByText("Painted between picture 1 and picture 2. Adds 5 seconds.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Use this picture" }));
    expect(h.onSettleBetween).toHaveBeenCalledWith("p1", true);
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    expect(h.onSettleBetween).toHaveBeenCalledWith("p1", false);
  });

  it("uses none of the engine's words", () => {
    const { container } = render(<ClipRow take={take()} locked={false} selected={null} {...handlers()} />);
    expect(container.textContent).not.toMatch(/stale|engine|stretch|keyframe|segment|single pass/i);
  });
});
