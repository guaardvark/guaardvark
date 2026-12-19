import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

vi.mock("../../../api/videoOverlayService", () => ({
  overlayText: vi.fn(),
}));

import { overlayText } from "../../../api/videoOverlayService";
import TextOverlayCard from "../TextOverlayCard";

const videos = [{ id: 7, filename: "clip.mp4", size: 2 * 1024 * 1024 }];

describe("TextOverlayCard", () => {
  beforeEach(() => {
    overlayText.mockReset();
  });

  it("renders with the chosen size, color and position, then calls onRendered", async () => {
    const newDoc = { id: 99, filename: "clip_text.mp4" };
    overlayText.mockResolvedValue(newDoc);
    const onRendered = vi.fn();
    render(<TextOverlayCard videos={videos} onRendered={onRendered} />);

    fireEvent.mouseDown(screen.getAllByRole("combobox")[0]);
    fireEvent.click(await screen.findByText("clip.mp4"));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Hello" } });
    fireEvent.click(screen.getByRole("button", { name: /render/i }));

    await waitFor(() => expect(overlayText).toHaveBeenCalledTimes(1));
    expect(overlayText).toHaveBeenCalledWith(
      expect.objectContaining({
        documentId: 7,
        text: "Hello",
        fontSize: 48,
        fontColor: "white",
        position: "bottom-center",
      }),
    );
    await waitFor(() => expect(onRendered).toHaveBeenCalledWith(newDoc));
  });
});
