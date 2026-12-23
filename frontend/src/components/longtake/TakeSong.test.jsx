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
