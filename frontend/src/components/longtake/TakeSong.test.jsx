import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, it, expect, vi } from "vitest";

vi.mock("../../api/longTakeService", () => ({
  setLongTakeSong: vi.fn(async () => ({ id: "ls_1" })),
  removeLongTakeSong: vi.fn(async () => ({ id: "ls_1" })),
  longTakeFileUrl: (url) => url,
}));
vi.mock("../../api/videoOverlayService", () => ({
  listAudioDocuments: vi.fn(async () => [{ id: 7, filename: "carol.wav" }]),
  listImageDocuments: vi.fn(async () => []),
  listVideoDocuments: vi.fn(async () => []),
}));

import { removeLongTakeSong, setLongTakeSong } from "../../api/longTakeService";
import TakeSong, { SongStrip } from "./TakeSong";

const withSong = (extra = {}) => ({
  id: "ls_1",
  song: { name: "carol.wav", duration_s: 60, cuts: [0, 20.25, 39.5, 60], url: "/song.wav", vocals_ready: true, offset_s: 0, ...extra },
  plan: {
    keyframes: [{ index: 0 }, { index: 1 }, { index: 2 }],
    segments: [
      { index: 0, id: "s0", voice: [0, 20.25], sing: true },
      { index: 1, id: "s1", voice: [20.25, 39.5], sing: false },
      { index: 2, id: "s2", voice: [39.5, 60], sing: true },
    ],
  },
});
const without = () => ({ id: "ls_1", plan: { keyframes: [{ index: 0 }], segments: [{ index: 0 }] } });

// The page's apply: runs the call. The tests read what the call sent.
const run = vi.fn((call) => call());

const show = (take, props = {}) => render(<TakeSong take={take} locked={false} running={false} run={run} {...props} />);

const pickFromLibrary = async () => {
  const picker = await screen.findByRole("dialog");
  fireEvent.click(await within(picker).findByTitle("carol.wav"));
  fireEvent.click(within(picker).getByRole("button", { name: "Use" }));
};

describe("TakeSong", () => {
  beforeEach(() => vi.clearAllMocks());

  it("asks which clips sing when a song file is dropped on a take without one", async () => {
    const taken = vi.fn();
    show(without(), { dropped: { song: { id: 9, filename: "dropped.mp3" } }, onDroppedTaken: taken });
    const question = await screen.findByRole("dialog");
    expect(within(question).getByText(/dropped\.mp3/)).toBeInTheDocument();
    expect(taken).toHaveBeenCalled();
    fireEvent.click(within(question).getByRole("button", { name: "All clips sing" }));
    await waitFor(() => expect(setLongTakeSong).toHaveBeenCalledWith("ls_1", { song: "9", offsetS: 0, sing: "all" }));
  });

  it("opens the place question at the drop place for a dropped video", async () => {
    const addVideo = vi.fn();
    show(withSong(), { onAddVideo: addVideo, dropped: { video: { id: 4, filename: "intro.mp4" }, at: 2 } });
    const question = await screen.findByRole("dialog");
    expect(within(question).getByText(/intro\.mp4/)).toBeInTheDocument();
    fireEvent.click(within(question).getByRole("button", { name: "Bring in" }));
    expect(addVideo).toHaveBeenCalledWith({ at: 2, video: "4", thenLastFrame: true });
  });

  it("offers to add a song to a take that has none, asks which clips sing, and attaches the one picked", async () => {
    show(without());
    fireEvent.click(screen.getByRole("button", { name: "Add a song" }));
    await pickFromLibrary();
    const ask = await screen.findByRole("dialog");
    expect(ask).toHaveTextContent("Which clips should sing?");
    fireEvent.click(within(ask).getByRole("button", { name: "All clips sing" }));
    expect(setLongTakeSong).toHaveBeenCalledWith("ls_1", { song: "7", offsetS: 0, sing: "all" });
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("shows the song on one line: its name, its length, where it starts, Replace and Remove", () => {
    show(withSong({ offset_s: 12.5 }));
    const line = screen.getByTestId("take-song");
    expect(within(line).getByText("carol.wav")).toBeInTheDocument();
    expect(within(line).getByText("1:00")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Starts at" })).toHaveValue("0:12.5");
    expect(screen.getByRole("button", { name: "Replace" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Remove" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Add a song" })).toBeNull();
  });

  it("replaces the song with another from the library, from its start", async () => {
    show(withSong({ offset_s: 30 }));
    fireEvent.click(screen.getByRole("button", { name: "Replace" }));
    await pickFromLibrary();
    expect(setLongTakeSong).toHaveBeenCalledWith("ls_1", { song: "7", offsetS: 0 });
  });

  it("moves the start in the song from a time typed as m:ss or seconds", () => {
    show(withSong());
    const field = screen.getByRole("textbox", { name: "Starts at" });
    fireEvent.change(field, { target: { value: "0:45" } });
    fireEvent.keyDown(field, { key: "Enter" });
    expect(setLongTakeSong).toHaveBeenLastCalledWith("ls_1", { song: undefined, offsetS: 45 });
    fireEvent.change(field, { target: { value: "7.5" } });
    fireEvent.blur(field);
    expect(setLongTakeSong).toHaveBeenLastCalledWith("ls_1", { song: undefined, offsetS: 7.5 });
  });

  it("sends the song's library id back with a new start when the take carries it", () => {
    show(withSong({ document_id: 7 }));
    const field = screen.getByRole("textbox", { name: "Starts at" });
    fireEvent.change(field, { target: { value: "10" } });
    fireEvent.blur(field);
    expect(setLongTakeSong).toHaveBeenCalledWith("ls_1", { song: "7", offsetS: 10 });
  });

  it("refuses a start that is not a time or is past the song's end, and saves an unchanged one as nothing", () => {
    show(withSong());
    const field = screen.getByRole("textbox", { name: "Starts at" });
    fireEvent.change(field, { target: { value: "soon" } });
    fireEvent.blur(field);
    expect(screen.getByRole("alert")).toHaveTextContent("Type a time before 1:00, like 0:45 or 45.");
    fireEvent.change(field, { target: { value: "1:30" } });
    fireEvent.blur(field);
    expect(screen.getByRole("alert")).toBeInTheDocument();
    fireEvent.change(field, { target: { value: "0:00" } });
    fireEvent.blur(field);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(setLongTakeSong).not.toHaveBeenCalled();
  });

  it("asks before removing the song, saying the singing clips become ordinary clips", async () => {
    show(withSong());
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("The singing clips become ordinary clips (they will need remaking");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(removeLongTakeSong).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Remove song" }));
    expect(removeLongTakeSong).toHaveBeenCalledWith("ls_1");
  });

  it("changes nothing while the take is running", () => {
    show(withSong(), { locked: true, running: true });
    ["Replace", "Remove"].forEach((name) => expect(screen.getByRole("button", { name })).toBeDisabled());
    expect(screen.getByRole("textbox", { name: "Starts at" })).toBeDisabled();
  });

  it("offers no song to add while the take is running", () => {
    show(without(), { locked: true, running: true });
    expect(screen.getByRole("button", { name: "Add a song" })).toBeDisabled();
  });
});

describe("SongStrip", () => {
  it("draws one bar per clip over the part of the song under it, the singing ones marked", () => {
    render(<SongStrip take={withSong()} />);
    const bars = screen.getAllByTestId("song-bar");
    expect(bars.map((b) => b.getAttribute("aria-label"))).toEqual([
      "Clip 1: 0:00 to 0:20, sings", "Clip 2: 0:20 to 0:40, no lip sync", "Clip 3: 0:40 to 1:00, sings"]);
    expect(bars.map((b) => b.dataset.sings)).toEqual(["yes", "no", "yes"]);
    expect(window.getComputedStyle(bars[1]).left).toBe("33.75%");
  });

  it("draws nothing for a take without a song", () => {
    const { container } = render(<SongStrip take={without()} />);
    expect(container).toBeEmptyDOMElement();
  });
});

it("auditions a five second selection across a picture change without editing", async () => {
  const take = withSong();
  take.plan.keyframes.forEach((k) => { k.url = "/still" + k.index; });
  show(take);
  fireEvent.click(screen.getByRole("button", { name: "Preview timing" }));
  const dialog = screen.getByRole("dialog");
  const audio = dialog.querySelector("audio");
  audio.play = vi.fn(async () => {});
  audio.pause = vi.fn();
  fireEvent.change(screen.getByRole("slider"), { target: { value: "18" } });
  expect(screen.getByRole("img")).toHaveAttribute("src", "/still0");
  fireEvent.click(screen.getByRole("button", { name: "Play selection" }));
  await screen.findByRole("button", { name: "Stop preview" });
  expect(audio.currentTime).toBe(18);
  audio.currentTime = 20.25;
  await waitFor(() => expect(screen.getByRole("img")).toHaveAttribute("src", "/still1"));
  audio.currentTime = 23;
  await waitFor(() => expect(audio.pause).toHaveBeenCalled());
  expect(run).not.toHaveBeenCalled();
});

it("limits a short audition to the song end and respects the offset", () => {
  const take = withSong({ duration_s: 3.5, offset_s: 1 });
  take.plan.segments = [{ index: 0, voice: [1, 6] }];
  show(take);
  fireEvent.click(screen.getByRole("button", { name: "Preview timing" }));
  expect(screen.getByText("0:01.0 – 0:03.5")).toBeInTheDocument();
  expect(screen.queryByRole("slider")).toBeNull();
});

it("opens an independent draft only for a four-second range inside a singing clip", () => {
  const take = withSong();
  take.plan.keyframes.forEach((k) => { k.status = "done"; });
  const onDraft = vi.fn();
  show(take, { onDraft });
  fireEvent.click(screen.getByRole("button", { name: "Preview timing" }));
  fireEvent.mouseDown(screen.getByRole("combobox", { name: /Preview range/ }));
  expect(screen.queryByRole("option", { name: /Clip 2/ })).toBeNull();
  fireEvent.click(screen.getByRole("option", { name: /Clip 3/ }));
  const slider = screen.getByRole("slider");
  expect(slider).toHaveAttribute("min", "39.5");
  expect(slider).toHaveAttribute("max", "56");
  fireEvent.change(slider, { target: { value: "51.5" } });
  expect(screen.getByText("0:51.5 – 0:55.5")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Open 4-second draft" }));
  expect(onDraft).toHaveBeenCalledWith({ mode: "song_preview", index: 2, start_s: 51.5 });
  expect(run).not.toHaveBeenCalled();
});

it("keeps timing available without offering a draft when no singing picture is ready", () => {
  show(withSong(), { onDraft: vi.fn() });
  fireEvent.click(screen.getByRole("button", { name: "Preview timing" }));
  expect(screen.getByText(/A motion draft needs/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Open 4-second draft" })).toBeNull();
});
