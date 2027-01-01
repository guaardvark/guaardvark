import React from "react";
import { createEvent, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LongTakePage from "./LongTakePage";
import { createLongTakeFromPictures, getLongTake, insertLongTakeKeyframe, listLongTakes, patchLongTakePlan, previewLongTakePlan, previewLongTakeRow } from "../api/longTakeService";
import { uploadDroppedMedia } from "../components/videoeditor/useExternalDrop";

vi.mock("../components/videoeditor/useExternalDrop", async (original) => ({ ...(await original()), uploadDroppedMedia: vi.fn() }));

vi.mock("../components/board", async (original) => ({
  ...(await original()),
  CardWorkspace: ({ cards }) => <div>{(cards || []).map((card) => <div key={card.id}>{card.body}</div>)}</div>,
}));

vi.mock("../api/longTakeService", async (original) => {
  const real = await original();
  return Object.fromEntries(Object.entries(real).map(([name, value]) => [
    name, typeof value === "function" && !/Url$/.test(name) ? vi.fn(() => Promise.resolve({})) : value,
  ]));
});

const take = {
  id: "ls_000000000001", title: "Pier", method: "clips", status: "keyframes_ready", brief: "", keyframe_chain_effective: "draw",
  settings: { engine: "clips", width: 1280, height: 736, subject_ids: [], hold_face: true },
  layout: { segment_s: 5, segments: 2, keyframes: 2 }, clips: { ready: 0, total: 2 }, duration_s: 10,
  plan: {
    move: "other", look: "", camera: "", who: "the woman in a green cloak",
    keyframes: [0, 1].map((index) => ({ index, id: `k${index}`, frame: `picture ${index}`, source: index ? "render" : "file", status: "done", url: "/k.png" })),
    segments: [0, 1].map((index) => ({ index, id: `s${index}`, motion: "", state: "not_made", versions: [] })),
  },
};

const settingsOf = async (installed) => {
  listLongTakes.mockResolvedValue({ takes: [take], limits: { segment_s: 5, min_s: 5, max_s: 60, lengths: [] },
    edit: { moves: ["follow", "static", "other"], installed, editors: [] } });
  getLongTake.mockResolvedValue(take);
  patchLongTakePlan.mockResolvedValue(take);
  previewLongTakePlan.mockResolvedValue({ takes: [] });
  render(<MemoryRouter initialEntries={["/video-editor?take=ls_000000000001"]}><LongTakePage /></MemoryRouter>);
  fireEvent.click((await screen.findAllByRole("button", { name: "Take settings" }))[0]);
  return within(await screen.findByRole("dialog"));
};

describe("Take settings of a clip-by-clip take", () => {
  beforeEach(() => vi.clearAllMocks());

  it("chooses whether pictures are drawn or made from the one before", async () => {
    const dialog = await settingsOf(true);
    expect(dialog.queryByText(/needs MOSS-Image Edit/)).toBeNull();
    fireEvent.click(dialog.getByRole("button", { name: "Edit from the one before" }));
    await waitFor(() => expect(patchLongTakePlan).toHaveBeenCalledWith(take.id, { settings: { keyframe_chain: "edit" } }));
  });

  it("turns smoothing on when its switch is turned on", async () => {
    const dialog = await settingsOf(true);
    fireEvent.click(dialog.getByLabelText("Smooth joined video to 32 fps (RIFE)"));
    await waitFor(() => expect(patchLongTakePlan).toHaveBeenCalledWith(take.id, { settings: { post_rife: true } }));
  });

  it("says when the editor that keeps the character is not installed", async () => {
    const dialog = await settingsOf(false);
    expect(dialog.getByText(/needs MOSS-Image Edit/)).toBeInTheDocument();
  });
});

describe("The joined video of a take with a song", () => {
  beforeEach(() => vi.clearAllMocks());

  const open = async (mouth) => {
    const joined = { ...take, final_url: "/api/long-shot/ls_000000000001/file/final.mp4",
      finish: { status: "done", clips: 2, of: 2, mouth } };
    listLongTakes.mockResolvedValue({ takes: [joined], limits: { segment_s: 5, min_s: 5, max_s: 60, lengths: [] },
      edit: { moves: ["follow", "static", "other"], installed: true, editors: [] } });
    getLongTake.mockResolvedValue(joined);
    render(<MemoryRouter initialEntries={["/video-editor?take=ls_000000000001"]}><LongTakePage /></MemoryRouter>);
    await screen.findAllByText("All 2 clips are joined.");
  };

  it("says when the mouths were left as they were, and why", async () => {
    await open({ setting: "auto", ran: false, kept: false, waits_on: "faces", reason: "The face reader is not installed." });
    expect(screen.getAllByText("The mouths in this video were not changed to sing. The face reader is not installed.").length).toBeGreaterThan(0);
  });

  it("says nothing about mouths that were painted, or a pass the take does not need", async () => {
    await open({ setting: "auto", ran: true, kept: true, waits_on: null, reason: null });
    expect(screen.queryByText(/were not changed to sing/)).toBeNull();
  });
});

describe("Files dropped on the page", () => {
  beforeEach(() => vi.clearAllMocks());

  const fileDrag = (names) => {
    const files = names.map((name) => new File(["x"], name));
    return { dataTransfer: { types: ["Files"], files } };
  };
  const open = async () => {
    listLongTakes.mockResolvedValue({ takes: [take], limits: { segment_s: 5, min_s: 5, max_s: 60, lengths: [] },
      edit: { moves: ["follow", "static", "other"], installed: true, editors: [] } });
    getLongTake.mockResolvedValue(take);
    insertLongTakeKeyframe.mockResolvedValue(take);
    previewLongTakeRow.mockResolvedValue({ clips_to_remake: [], pictures_to_remake: [] });
    uploadDroppedMedia.mockImplementation(async (files) => files.map((file, n) => ({ id: 30 + n, filename: file.name, kind: "image" })));
    render(<MemoryRouter initialEntries={["/video-editor?take=ls_000000000001"]}><LongTakePage /></MemoryRouter>);
    return screen.findAllByTestId("clip-card");
  };

  it("adds dropped pictures at the end of the row, in order, and says what it left out", async () => {
    const cards = await open();
    fireEvent.drop(cards[0].parentElement, fileDrag(["one.png", "two.jpg", "notes.pdf"]));
    await waitFor(() => expect(insertLongTakeKeyframe).toHaveBeenCalledTimes(2));
    expect(uploadDroppedMedia.mock.calls[0][0].map((f) => f.name)).toEqual(["one.png", "two.jpg"]);
    // Render inputs stay out of the index.
    expect(uploadDroppedMedia.mock.calls[0][1]).toMatchObject({ autoIndex: false });
    expect(insertLongTakeKeyframe).toHaveBeenNthCalledWith(1, take.id, { at: 2, image: "30" });
    expect(insertLongTakeKeyframe).toHaveBeenNthCalledWith(2, take.id, { at: 3, image: "31" });
    expect(await screen.findByText(/notes\.pdf/)).toBeInTheDocument();
  });

  it("puts a picture dropped on a card before that card, after the row's dry run", async () => {
    const cards = await open();
    cards[1].getBoundingClientRect = () => ({ left: 100, width: 80 });
    // jsdom's drop event carries no pointer position of its own.
    const drop = createEvent.drop(cards[1], fileDrag(["between.png"]));
    Object.defineProperty(drop, "clientX", { value: 110 });
    fireEvent(cards[1], drop);
    await waitFor(() => expect(insertLongTakeKeyframe).toHaveBeenCalledWith(take.id, { at: 1, image: "30" }));
    expect(previewLongTakeRow).toHaveBeenCalledWith(take.id, { insert: { at: 1, image: "30" } });
  });

  const stored = async (files) => files.map((file, n) => ({ id: 30 + n, filename: file.name, kind: /\.(mp4|mov)$/.test(file.name) ? "video" : "image" }));

  it("lands several dropped videos and a picture as clips, in order from the end of the row", async () => {
    const cards = await open();
    uploadDroppedMedia.mockImplementation(stored);
    fireEvent.drop(cards[0].parentElement, fileDrag(["pier.mp4", "gull.png", "tide.mov"]));
    await waitFor(() => expect(insertLongTakeKeyframe).toHaveBeenCalledTimes(3));
    expect(insertLongTakeKeyframe).toHaveBeenNthCalledWith(1, take.id, { at: 2, video: "30" });
    expect(insertLongTakeKeyframe).toHaveBeenNthCalledWith(2, take.id, { at: 3, image: "31" });
    expect(insertLongTakeKeyframe).toHaveBeenNthCalledWith(3, take.id, { at: 4, video: "32" });
    expect(screen.queryByText(/one at a time/)).toBeNull();
  });

  it("puts a library video or a made cut dragged onto a card in as a clip at that place", async () => {
    const cards = await open();
    cards[1].getBoundingClientRect = () => ({ left: 100, width: 80 });
    const item = JSON.stringify({ id: 7, kind: "video", filename: "harbor cut.mp4" });
    const type = "application/x-guaardvark-library";
    const drop = createEvent.drop(cards[1], { dataTransfer: { types: [type], files: [], getData: (asked) => (asked === type ? item : "") } });
    Object.defineProperty(drop, "clientX", { value: 110 });
    fireEvent(cards[1], drop);
    await waitFor(() => expect(insertLongTakeKeyframe).toHaveBeenCalledWith(take.id, { at: 1, video: "7" }));
    expect(previewLongTakeRow).toHaveBeenCalledWith(take.id, { insert: { at: 1, video: "7" } });
    expect(uploadDroppedMedia).not.toHaveBeenCalled();
  });

  const openEmpty = async () => {
    listLongTakes.mockResolvedValue({ takes: [], limits: { segment_s: 5, min_s: 5, max_s: 60, lengths: [] },
      edit: { moves: ["follow", "static", "other"], installed: true, editors: [] } });
    uploadDroppedMedia.mockImplementation(stored);
    render(<MemoryRouter initialEntries={["/video-editor"]}><LongTakePage /></MemoryRouter>);
    return screen.findByText("Start with your pictures");
  };

  it("puts dropped videos on the timeline with no take open, and starts no take", async () => {
    const form = await openEmpty();
    fireEvent.dragEnter(form, fileDrag([]));
    expect(await screen.findByText("Drop videos to put them on the timeline, or pictures to make a take from")).toBeInTheDocument();
    fireEvent.drop(form, fileDrag(["Harbor walk.mp4", "pier.mov"]));
    await waitFor(() => expect(screen.getAllByTestId("cut-timeline-clip")).toHaveLength(2));
    expect(screen.getAllByTestId("cut-timeline-clip").map((clip) => clip.getAttribute("aria-label"))).toEqual([
      expect.stringContaining("Harbor walk.mp4"), expect.stringContaining("pier.mov")]);
    expect(createLongTakeFromPictures).not.toHaveBeenCalled();
  });

  it("picks dropped pictures for the new take and waits for Start the take", async () => {
    fireEvent.drop(await openEmpty(), fileDrag(["pier at dusk.jpg", "gull.png"]));
    await waitFor(() => expect(uploadDroppedMedia).toHaveBeenCalledTimes(1));
    const start = screen.getByRole("button", { name: "Start the take" });
    await waitFor(() => expect(start).toBeEnabled());
    expect(createLongTakeFromPictures).not.toHaveBeenCalled();
    expect(screen.queryAllByTestId("cut-timeline-clip")).toHaveLength(0);
  });

  it("sends a video dropped beside the open take's row to the timeline, not into the take", async () => {
    await open();
    uploadDroppedMedia.mockImplementation(stored);
    fireEvent.drop(screen.getByTestId("cut-card"), fileDrag([]));
    fireEvent.drop(document.querySelector("[data-library-card]"), fileDrag(["pier.mp4"]));
    await waitFor(() => expect(screen.getAllByTestId("cut-timeline-clip")).toHaveLength(1));
    expect(insertLongTakeKeyframe).not.toHaveBeenCalled();
  });
});
