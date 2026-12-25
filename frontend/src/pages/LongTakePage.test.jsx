import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LongTakePage from "./LongTakePage";
import { getLongTake, listLongTakes, patchLongTakePlan, previewLongTakePlan } from "../api/longTakeService";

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
  render(<MemoryRouter initialEntries={["/long-take?take=ls_000000000001"]}><LongTakePage /></MemoryRouter>);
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
