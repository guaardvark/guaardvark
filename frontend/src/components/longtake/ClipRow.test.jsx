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
  onMenu: vi.fn(), onFromPrevious: vi.fn(), onDraw: vi.fn(),
});

const openPicture = (number) => fireEvent.click(screen.getByRole("button", { name: `Picture ${number}: open it and its clip` }));
const openNote = (name) => fireEvent.click(screen.getByRole("button", { name }));

const show = (props = {}) => {
  const h = handlers();
  render(<ClipRow take={take()} locked={false} selected={null} {...h} {...props} />);
  return h;
};

describe("ClipRow", () => {
  it("marks every picture with where its clip stands, in plain words", () => {
    show();
    expect(screen.getAllByTestId("clip-state").map((el) => el.getAttribute("aria-label"))).toEqual(
      ["Ready", "Needs remaking", "Making…", "Not made", "Not made"]);
  });

  it("lets a ready clip be dragged to the editor's timeline, and no other", () => {
    show();
    const pictures = screen.getAllByTestId("clip-card").map((card) => within(card).getByRole("button"));
    expect(pictures.map((el) => el.getAttribute("draggable"))).toEqual(["true", "false", "false", "false", "false"]);
    const carried = {};
    fireEvent.dragStart(pictures[0], { dataTransfer: { setData: (type, value) => { carried[type] = value; } } });
    expect(JSON.parse(carried["application/x-guaardvark-take-clip"])).toEqual({ take: "ls_000000000001", clip: "s0" });
  });

  it("shows nothing under a picture but the picture", () => {
    show();
    const card = screen.getAllByTestId("clip-card")[0];
    expect(within(card).getAllByRole("button")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Change picture" })).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("has a square for the note between each pair of pictures and one for the ending", () => {
    show();
    const squares = screen.getAllByTestId("note-square");
    expect(squares).toHaveLength(5);
    expect(squares[4]).toHaveAccessibleName("Ending");
    expect(squares.map((el) => el.dataset.filled)).toEqual(["no", "yes", "no", "no", "no"]);
    expect(squares.every((el) => el.textContent === "")).toBe(true);
    expect(squares.map((el) => el.dataset.purpose)).toEqual(["ready", "out_of_date", "making", "plain", "plain"]);
  });

  it("opens a note from its square and saves it only if it changed", () => {
    const h = show();
    openNote("What happens from picture 1 to picture 2");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(h.onNote).not.toHaveBeenCalled();
    openNote("What happens from picture 1 to picture 2");
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "he waves" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(h.onNote).toHaveBeenCalledWith(0, "he waves");
  });

  it("lets a note be emptied", () => {
    const h = show();
    openNote("What happens from picture 2 to picture 3");
    expect(screen.getByRole("textbox").value).toBe("she turns");
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(h.onNote).toHaveBeenCalledWith(1, "");
  });

  it("puts the owner's tools beside every note, the ending's too", () => {
    const noteTools = vi.fn((position, draft) => <button type="button">{`wand ${position} ${draft}`}</button>);
    show({ noteTools });
    openNote("What happens from picture 2 to picture 3");
    expect(screen.getByRole("button", { name: "wand 1 she turns" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    noteTools.mockClear();
    openNote("Ending");
    expect(noteTools).toHaveBeenCalledWith(4, expect.any(String));
  });

  it("puts a proposed text into the note that is open, and not into one opened later", () => {
    const h = handlers();
    const { rerender } = render(<ClipRow take={take()} locked={false} selected={null} {...h} suggestions={{}} />);
    openNote("What happens from picture 1 to picture 2");
    rerender(<ClipRow take={take()} locked={false} selected={null} {...h}
      suggestions={{ 0: { text: "the door opens", at: 1 }, 2: { text: "late", at: 1 } }} />);
    expect(screen.getByRole("textbox").value).toBe("the door opens");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    openNote("What happens from picture 3 to picture 4");
    expect(screen.getByRole("textbox").value).toBe("");
  });

  it("opens a picture with its clip: play, redo, change, move and delete", () => {
    const h = show();
    openPicture(2);
    fireEvent.click(screen.getByRole("button", { name: "Play clip" }));
    expect(h.onSelect).toHaveBeenCalledWith(1);
    openPicture(2);
    fireEvent.click(screen.getByRole("button", { name: "Make another version" }));
    expect(h.onRedo).toHaveBeenCalledWith(1);
    openPicture(2);
    fireEvent.click(screen.getByRole("button", { name: "Change picture" }));
    expect(h.onReplacePicture).toHaveBeenCalledWith(1);
    openPicture(2);
    fireEvent.click(screen.getByRole("button", { name: "Move earlier" }));
    expect(h.onMove).toHaveBeenCalledWith([1, 0, 2, 3, 4]);
    openPicture(2);
    fireEvent.click(screen.getByRole("button", { name: "Delete picture" }));
    expect(h.onDelete).toHaveBeenCalledWith(1, expect.anything());
  });

  it("offers Play and Make another version only for a clip that exists", () => {
    show();
    openPicture(4);
    expect(screen.queryByRole("button", { name: "Play clip" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Make another version" })).toBeNull();
  });

  it("makes one clip by itself when it is not ready", () => {
    const onMakeOne = vi.fn();
    show({ onMakeOne });
    openPicture(4);
    fireEvent.click(screen.getByRole("button", { name: "Make this clip" }));
    expect(onMakeOne).toHaveBeenCalledWith(3);
    openPicture(1);
    expect(screen.queryByRole("button", { name: "Make this clip" })).toBeNull();  // ready
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    openPicture(3);
    expect(screen.queryByRole("button", { name: "Make this clip" })).toBeNull();  // being made
  });

  it("sets a clip's length typed in its dialog, within what the model renders", () => {
    const onLength = vi.fn();
    const h = handlers();
    render(<ClipRow take={take(undefined, { layout: { segment_s: 5 }, clip_length: { min_s: 2.5, max_s: 5, step_s: 0.25 } })}
      locked={false} selected={null} {...h} onLength={onLength} />);
    openPicture(2);
    const field = screen.getByRole("spinbutton", { name: "Length in seconds" });
    expect(field).toHaveValue(5);
    expect(screen.getByRole("button", { name: "Set length" })).toBeDisabled();
    fireEvent.change(field, { target: { value: "1" } });
    expect(screen.getByRole("button", { name: "Set length" })).toBeDisabled();
    fireEvent.change(field, { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: "Set length" }));
    expect(onLength).toHaveBeenCalledWith(1, 3);
  });

  it("offers a clip's heading and bridge point in its dialog and says what the clip as made did", () => {
    const onHeading = vi.fn();
    const onBridge = vi.fn();
    const directions = { headings: ["toward", "away", "left", "right"], bridges: ["continue", "come_to_rest"] };
    const base = take(undefined, { layout: { segment_s: 5 }, directions });
    base.plan.segments[1] = { ...base.plan.segments[1], state: "ready", heading: "toward", heading_kept: false, heading_read: "away" };
    render(<ClipRow take={base} locked={false} selected={null} {...handlers()} onHeading={onHeading} onBridge={onBridge} />);
    openPicture(2);
    expect(screen.getByTestId("clip-directions-verdict")).toHaveTextContent("did not: no frame read shows");
    fireEvent.change(screen.getByTestId("clip-heading").querySelector("input"), { target: { value: "away" } });
    expect(onHeading).toHaveBeenCalledWith(1, "away");
    openPicture(2);
    fireEvent.change(screen.getByTestId("clip-bridge").querySelector("input"), { target: { value: "come_to_rest" } });
    expect(onBridge).toHaveBeenCalledWith(1, "come_to_rest");
    // The first clip begins at no join.
    openPicture(1);
    expect(screen.queryByTestId("clip-bridge")).toBeNull();
  });

  it("says how a ready clip joins the one before it, and marks a join that stands out", () => {
    const t = take(["ready", "ready", "ready"]);
    t.plan.segments[1].join = { ratio: 3.2, flagged: true, pace: { ratio: 1, flagged: false } };
    t.plan.segments[2].join = { ratio: 1.1, flagged: false, pace: { ratio: 1.6, flagged: true } };
    render(<ClipRow take={t} locked={false} selected={null} {...handlers()} />);
    expect(screen.getAllByTestId("join-stands-out")).toHaveLength(2);
    openPicture(2);
    expect(screen.getByTestId("clip-join")).toHaveTextContent("The join with clip 1 jumps: 3.2 times");
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    openPicture(3);
    expect(screen.getByTestId("clip-join")).toHaveTextContent("The join with clip 2 shows no jump. This clip opens at 1.6 times the speed clip 2 ends at.");
  });

  it("still shows a failed clip and a broken join on a described video", () => {
    const t = take(["ready", "ready", "failed"], { shots: true });
    t.plan.keyframes[2].cut = true;
    t.plan.segments[1].join = { ratio: 3.2, flagged: true };
    render(<ClipRow take={t} locked={false} selected={null} {...handlers()} />);
    expect(screen.getAllByTestId("clip-state").map((mark) => mark.dataset.state)).toEqual(["ready", "ready", "failed"]);
    expect(screen.getAllByTestId("join-stands-out")).toHaveLength(1);
  });

  it("lets an earlier version be brought back or deleted", () => {
    const h = show();
    openPicture(1);
    fireEvent.click(screen.getByRole("button", { name: "Use earlier version 1" }));
    expect(h.onPick).toHaveBeenCalledWith(0, "v1");
    openPicture(1);
    fireEvent.click(screen.getByRole("button", { name: "Delete earlier version 1" }));
    expect(h.onDeleteVersion).toHaveBeenCalledWith(0, "v1");
  });

  it("asks the owner for a menu on a right-click", () => {
    const h = show();
    fireEvent.contextMenu(screen.getByRole("button", { name: "Picture 3: open it and its clip" }));
    expect(h.onMenu).toHaveBeenCalledWith(expect.anything(), 2);
  });

  it("while clips are being made a picture can still be added, and nothing else changed", () => {
    show({ locked: true });
    expect(screen.getByRole("button", { name: "Add picture" })).toBeEnabled();
    openPicture(2);
    ["Change picture", "Move earlier", "Move later", "Make another version", "Delete picture"].forEach((name) =>
      expect(screen.getByRole("button", { name })).toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    openNote("What happens from picture 1 to picture 2");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("adds a picture from the library, from a description or continued from the last one, by click or right-click", () => {
    const h = show();
    fireEvent.click(screen.getByRole("button", { name: "Add picture" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Choose or upload a picture" }));
    expect(h.onAddPicture).toHaveBeenCalledWith("library");
    fireEvent.click(screen.getByRole("button", { name: "Add picture" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Describe a picture to draw" }));
    expect(h.onAddPicture).toHaveBeenCalledWith("describe");
    fireEvent.contextMenu(screen.getByRole("button", { name: "Add picture" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Continue from the last picture" }));
    expect(h.onAddPicture).toHaveBeenCalledWith("continue");
    fireEvent.click(screen.getByRole("button", { name: "Add picture" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Keep going: start where the last clip ends" }));
    expect(h.onAddPicture).toHaveBeenCalledWith("carry");
  });

  it("shows a picture still to be drawn by its description, and offers to make it from the one before", () => {
    const t = take(["ready", "waiting_picture"]);
    t.plan.keyframes[1] = { index: 1, id: "k1", frame: "a red barn at dusk", status: "pending", url: null };
    const h = handlers();
    render(<ClipRow take={t} locked={false} selected={null} {...h} />);
    expect(screen.getAllByTestId("clip-state")[1]).toHaveAccessibleName("Picture not made");
    expect(screen.getByText("a red barn at dusk")).toBeInTheDocument();
    openPicture(2);
    fireEvent.click(screen.getByRole("button", { name: "Make from the picture before" }));
    expect(h.onFromPrevious).toHaveBeenCalledWith(1);
    openPicture(2);
    fireEvent.click(screen.getByRole("button", { name: "Draw from its description" }));
    expect(h.onDraw).toHaveBeenCalledWith(1);
    openPicture(1);
    expect(screen.queryByRole("button", { name: "Make from the picture before" })).toBeNull();
  });

  it("warns in the note about two pictures that show different places and offers to paint one between", () => {
    const t = take(["ready", "ready", "ready"]);
    t.plan.segments[1].shares_little = true;
    t.plan.segments[2].shares_little = true; // the ending has no second picture: never shown
    const h = handlers();
    render(<ClipRow take={t} locked={false} selected={null} {...h} />);
    openNote("Ending");
    expect(screen.queryByText(/show different places/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    openNote("What happens from picture 2 to picture 3");
    expect(screen.getAllByText(/show different places/)).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Paint a picture between" }));
    expect(h.onBetween).toHaveBeenCalledWith(1);
  });

  it("marks a picture and a clip whose face is no longer the first picture's, and says so when opened", () => {
    const t = take(["ready", "ready", "ready", "out_of_date"]);
    t.plan.keyframes[1].face_held = false;
    t.plan.segments[2].face_held = false;
    t.plan.segments[3].face_held = false; // it is to be made again anyway
    show({ take: t });
    expect(screen.getAllByTestId("face-changed").map((el) => el.getAttribute("aria-label"))).toEqual([
      "The face in this picture differs from the first picture. Make it again, or change what it asks for.",
      "The face changes during this clip. Make it again for another try.",
    ]);
    openPicture(3);
    expect(within(screen.getByRole("dialog")).getByText(/face changes during this clip/)).toBeInTheDocument();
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
    openPicture(1);
    expect(document.body.textContent).not.toMatch(/stale|engine|stretch|keyframe|segment|single pass/i);
    expect(container.textContent).not.toMatch(/stale|engine|stretch|keyframe|segment|single pass/i);
  });

  describe("a take that sings a song", () => {
    const songTake = (sing = [true, false, true]) => {
      const t = take(["ready", "waiting_clip", "waiting_clip"], { song: { name: "carol.wav", duration_s: 60, cuts: [0, 20.25, 39.5, 60] } });
      t.plan.segments.forEach((seg, i) => { seg.voice = t.song.cuts.slice(i, i + 2); seg.sing = sing[i]; });
      return t;
    };

    it("shows each clip's stretch of the song and its wait for the clip before", () => {
      show({ take: songTake() });
      expect(screen.getAllByTestId("clip-song-time").map((el) => el.textContent)).toEqual(
        ["0:00 to 0:20", "0:20 to 0:40", "0:40 to 1:00"]);
      expect(screen.getAllByTestId("clip-state")[1].getAttribute("aria-label")).toBe("Waiting for the clip before");
    });

    it("marks the clips that sing, and only those", () => {
      show({ take: songTake() });
      const cards = screen.getAllByTestId("clip-card");
      expect(cards.map((card) => Boolean(within(card).queryByRole("img", { name: "Sings in this clip" })))).toEqual([true, false, true]);
    });

    it("reads a clip without a sing field as singing when it has a part of the song", () => {
      const t = songTake();
      t.plan.segments.forEach((seg) => { delete seg.sing; });
      delete t.plan.segments[2].voice;
      show({ take: t });
      expect(screen.getAllByTestId("clip-sings")).toHaveLength(2);
    });

    it("switches a clip's lip sync on and off from its picture, beside its part of the song", () => {
      const onSing = vi.fn();
      show({ take: songTake(), onSing });
      openPicture(1);
      const on = screen.getByRole("switch", { name: "Sings (lip sync)" });
      expect(on).toBeChecked();
      expect(screen.getByTestId("clip-detail-song-time")).toHaveTextContent("Song under this clip: 0:00 to 0:20");
      fireEvent.click(on);
      expect(onSing).toHaveBeenCalledWith(0, false);
      fireEvent.click(screen.getByRole("button", { name: "Close" }));
      openPicture(2);
      const off = screen.getByRole("switch", { name: "Sings (lip sync)" });
      expect(off).not.toBeChecked();
      fireEvent.click(off);
      expect(onSing).toHaveBeenCalledWith(1, true);
    });

    it("keeps the switch still while clips are being made", () => {
      show({ take: songTake(), onSing: vi.fn(), locked: true });
      openPicture(1);
      expect(screen.getByRole("switch", { name: "Sings (lip sync)" })).toBeDisabled();
    });

    it("lets pictures be added, moved and removed", () => {
      const h = show({ take: songTake() });
      expect(screen.getByRole("button", { name: "Add picture" })).toBeEnabled();
      openPicture(2);
      fireEvent.click(screen.getByRole("button", { name: "Move earlier" }));
      expect(h.onMove).toHaveBeenCalledWith([1, 0, 2]);
      openPicture(2);
      fireEvent.click(screen.getByRole("button", { name: "Delete picture" }));
      expect(h.onDelete).toHaveBeenCalledWith(1, expect.anything());
      openPicture(2);
      expect(screen.getByRole("button", { name: "Change picture" })).toBeEnabled();
    });
  });

  it("has no lip sync switch or singing mark on a take without a song", () => {
    show();
    expect(screen.queryByTestId("clip-sings")).toBeNull();
    openPicture(1);
    expect(screen.queryByRole("switch", { name: "Sings (lip sync)" })).toBeNull();
  });
});

it("separates vocal timing from mouth opening for the retained frames", () => {
  const song = take(["ready"], { song: { name: "song" } });
  Object.assign(song.plan.segments[0], { voice: [0, 5], sing: true,
    lip_sync: { scored_window: "kept", r: 0.76, open_share: 0.2, tries: 2 } });
  show({ take: song });
  openPicture(1);
  expect(screen.getByText(/Vocal timing correlation 0.76 · Mouth open in 20%.*Attempts 2/)).toBeInTheDocument();
});
