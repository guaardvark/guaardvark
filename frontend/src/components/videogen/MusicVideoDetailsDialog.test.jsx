import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import MusicVideoDetailsDialog, { detailsOf, detailsRequest } from "./MusicVideoDetailsDialog";
import { changeMusicVideoDetails } from "../../api/musicVideoService";
import { uploadFile } from "../../api/documentService";

vi.mock("../../api/musicVideoService", () => ({
  changeMusicVideoDetails: vi.fn(), uploadMusicVideoPhoto: vi.fn(), musicVideoPhotoUrl: (name) => `/photos/${name}`,
}));
vi.mock("../../api/documentService", () => ({ uploadFile: vi.fn() }));
vi.mock("../images/ImageLoraPanel", () => ({
  default: () => <div data-testid="image-loras" />, useKeyframeLoraFamilies: () => ({ families: [], reason: null }),
}));
vi.mock("./VideoLoraPanel", () => ({ default: () => <div data-testid="video-loras" /> }));

const video = { id: 5, name: "Rain", song_name: "first.wav", cut_count: 4, keyframe_model: "zimage-turbo", i2v_model: "wan22-5b" };
const nothing = { redraw: [], keep_pictures: [], rerender: [], keep_clips: [], cut_loras_dropped: [] };

const open = (props = {}) => {
  const onApplied = vi.fn();
  render(
    <MusicVideoDetailsDialog
      open video={video} onClose={() => {}} onApplied={onApplied} plainKeyframeModel="zimage-turbo"
      cast={[{ id: 9, name: "Ranger", trigger_word: "rngr" }]} imageLoraRows={[]} videoModelRows={[]} maxPhotos={3}
      {...props}
    />,
  );
  return onApplied;
};

const pickCast = async () => {
  fireEvent.mouseDown(screen.getByRole("combobox"));
  fireEvent.click(within(await screen.findByRole("listbox")).getByText("Ranger (rngr)"));
};

describe("MusicVideoDetailsDialog", () => {
  beforeEach(() => vi.clearAllMocks());

  it("asks for nothing until something differs", () => {
    open();
    expect(screen.getByRole("button", { name: "Apply" })).toBeDisabled();
    expect(changeMusicVideoDetails).not.toHaveBeenCalled();
    expect(detailsRequest(detailsOf(video), detailsOf(video), null)).toEqual({});
  });

  it("lists what a new cast makes out of date, then applies the same request", async () => {
    const report = {
      changes: ["cast"], song: null, rewrite_shots: true,
      effects: { ...nothing, redraw: [0, 1, 3], keep_pictures: [2], rerender: [0], keep_clips: [2] },
    };
    const updated = { id: 5, name: "Rain" };
    changeMusicVideoDetails.mockImplementation(async (_id, body) => (body.preview ? report : updated));
    const onApplied = open();
    await pickCast();
    const effects = await screen.findByTestId("mv-details-effects");
    expect(effects).toHaveTextContent("Storyboard pictures to draw again: 3 of 4 (#0, #1, #3).");
    expect(effects).toHaveTextContent("Finished clips to render again: 1 of 2 (#0).");
    expect(changeMusicVideoDetails).toHaveBeenCalledWith(5, { subject_ids: [9], preview: true });
    fireEvent.click(screen.getByText("Apply"));
    await waitFor(() => expect(onApplied).toHaveBeenCalledWith(updated, true));
    expect(changeMusicVideoDetails).toHaveBeenLastCalledWith(5, { subject_ids: [9] });
  });

  it("says why a change cannot be used and does not offer to apply it", async () => {
    changeMusicVideoDetails.mockRejectedValue({ response: { data: { error: "Ranger has no trained LoRA yet." } } });
    open();
    await pickCast();
    expect(await screen.findByText("Ranger has no trained LoRA yet.")).toBeInTheDocument();
    expect(screen.getByText("Apply").closest("button")).toBeDisabled();
  });

  it("uploads a new song and keeps the shots when the server suggests it", async () => {
    uploadFile.mockResolvedValue({ document_id: 77 });
    changeMusicVideoDetails.mockImplementation(async (_id, body) => ({
      changes: ["song"], effects: nothing, rewrite_shots: false,
      song: { seconds: 8, old_seconds: 8, same_length: true, keep_shots: body.keep_shots ?? true },
    }));
    open();
    fireEvent.change(screen.getByTestId("mv-details-song"), { target: { files: [new File(["x"], "remix.wav")] } });
    expect(await screen.findByText("remix.wav")).toBeInTheDocument();
    const effects = await screen.findByTestId("mv-details-effects");
    expect(effects).toHaveTextContent("Cuts that land on the same beats keep their picture and clip");
    fireEvent.click(screen.getByLabelText("Keep the shots of this video"));
    await waitFor(() => expect(changeMusicVideoDetails).toHaveBeenLastCalledWith(
      5, { song_document_id: 77, keep_shots: false, preview: true }));
    await waitFor(() => expect(screen.getByTestId("mv-details-effects")).toHaveTextContent("The Director writes new shots."));
  });
});
