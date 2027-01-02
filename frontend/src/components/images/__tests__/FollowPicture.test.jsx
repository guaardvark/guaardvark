import React, { useState } from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";

vi.mock("../../../api/imageEditService", () => ({
  uploadPhoto: vi.fn(async () => ({ data: { url: "/api/outputs/edit_inputs/p.png", width: 800, height: 1200 } })),
  makePictureGuide: vi.fn(async (_image, kind) => ({ data: { url: `/api/outputs/edit_inputs/guide_${kind}.png`, kind } })),
}));

import { makePictureGuide, uploadPhoto } from "../../../api/imageEditService";
import FollowPicture from "../FollowPicture";

const KINDS = {
  pose: { strength: 0.9, min: 0.7, max: 1 },
  depth: { strength: 0.7, min: 0.6, max: 1 },
  outline: { strength: 0.7, min: 0.6, max: 1 },
};
const sent = vi.fn();
const Page = ({ start = null, ...props }) => {
  const [value, setValue] = useState(start);
  sent(value);
  return <FollowPicture value={value} onChange={setValue} kinds={KINDS} installed {...props} />;
};
const PICTURE = { image: "/api/outputs/edit_inputs/p.png", width: 800, height: 1200, kind: "pose", strength: 0.9 };
const show = (props) => act(async () => { render(<Page start={PICTURE} {...props} />); });

beforeEach(() => vi.clearAllMocks());

describe("Follow a picture", () => {
  it("adds a picture, follows its pose at the measured strength and shows the guide", async () => {
    const onAdded = vi.fn();
    const { container } = render(<Page onAdded={onAdded} />);
    fireEvent.click(screen.getByRole("button", { name: "Follow a picture" }));
    await act(async () => {
      fireEvent.change(container.querySelector("input[type=file]"), {
        target: { files: [new File(["x"], "p.png", { type: "image/png" })] },
      });
    });
    expect(uploadPhoto).toHaveBeenCalledTimes(1);
    expect(sent).toHaveBeenLastCalledWith(PICTURE);
    expect(onAdded).toHaveBeenCalled();
    expect(screen.getByAltText("What is followed").getAttribute("src")).toContain("guide_pose.png");
  });

  it("takes each guide's own strength when what to follow changes", async () => {
    await show();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Depth" })); });
    expect(sent).toHaveBeenLastCalledWith({ ...PICTURE, kind: "depth", strength: 0.7 });
    expect(makePictureGuide).toHaveBeenLastCalledWith(PICTURE.image, "depth");
  });

  it("says why a guide could not be made", async () => {
    makePictureGuide.mockRejectedValueOnce(new Error("No person was found in that picture."));
    await show();
    expect(screen.getByText(/No person was found/)).toBeInTheDocument();
  });

  it("asks for no guide before the pack is installed", async () => {
    await show({ installed: false });
    expect(makePictureGuide).not.toHaveBeenCalled();
  });

  it("offers the model that can follow when another is picked", async () => {
    const onUseModel = vi.fn();
    await show({ wrongModel: true, onUseModel });
    fireEvent.click(screen.getByRole("button", { name: "Use Z-Image Turbo" }));
    expect(onUseModel).toHaveBeenCalled();
  });

  it("the X takes the picture out", async () => {
    await show();
    fireEvent.click(screen.getByRole("button", { name: "Stop following a picture" }));
    expect(sent).toHaveBeenLastCalledWith(null);
  });
});
