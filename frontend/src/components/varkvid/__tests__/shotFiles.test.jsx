import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";

vi.mock("../../../api/varkvidService", () => ({
  addMedia: vi.fn(),
  previewShot: vi.fn(async () => ({ code: "NO_PREVIEW" })),
  hearVoice: vi.fn(),
}));
import { addMedia } from "../../../api/varkvidService";
import { translate as t } from "../../../i18n";
import ShotCard from "../ShotCard";
import BannerAndNames, { readNames } from "../BannerAndNames";

const onChange = vi.fn();
const shot = { template: "list", heading: "Pick your pattern", items: ["Diamonds", "Slots"], narration: "Three patterns." };
const card = (props) =>
  render(
    <ShotCard shot={shot} index={1} count={4} shape="wide" notes={[]} open={false} t={t}
      onToggle={vi.fn()} onChange={onChange} onMove={vi.fn()} onRemove={vi.fn()} onError={vi.fn()} {...props} />,
  );

beforeEach(() => vi.clearAllMocks());

describe("a file on a shot", () => {
  it("dropping a video makes it a clip shot with its words kept", async () => {
    addMedia.mockResolvedValue({ data: { id: "c.mp4", url: "/m/c.mp4", kind: "video" } });
    const { container } = card();
    const file = new File(["x"], "c.mp4", { type: "video/mp4" });
    await act(async () => {
      fireEvent.drop(container.querySelector("[data-shot]"), { dataTransfer: { files: [file], types: ["Files"] } });
    });
    expect(addMedia).toHaveBeenCalledWith(file);
    expect(onChange).toHaveBeenCalledWith(1, expect.objectContaining({
      template: "clip", media: "c.mp4", heading: "Pick your pattern", narration: "Three patterns.",
    }));
  });

  it("offers a second file only while both shapes are made", () => {
    const still = { ...shot, template: "still", media: "a.jpg" };
    const { rerender } = card({ shot: still, open: true, bothShapes: true });
    expect(screen.getByRole("button", { name: "Another file for tall" })).toBeInTheDocument();
    rerender(<div />);
    card({ shot: still, open: true });
    expect(screen.queryByRole("button", { name: "Another file for tall" })).toBeNull();
  });

  it("holds a shot longer", async () => {
    card({ open: true });
    fireEvent.mouseDown(screen.getByRole("combobox", { name: /Stay on this shot/ }));
    fireEvent.click(screen.getByRole("option", { name: "3 more seconds" }));
    expect(onChange).toHaveBeenCalledWith(1, expect.objectContaining({ hold: 3 }));
  });
});

describe("banner and names", () => {
  it("reads one name per line and leaves an unfinished line in the box", () => {
    const onSayAs = vi.fn();
    render(<BannerAndNames banner={{ left: "THE SHOP" }} sayAs={{}} onBanner={vi.fn()} onSayAs={onSayAs} t={t} />);
    const box = screen.getByLabelText("How names are spoken");
    fireEvent.change(box, { target: { value: "Nguyen = win\nKub" } });
    expect(onSayAs).toHaveBeenCalledWith({ Nguyen: "win" });
    expect(box).toHaveValue("Nguyen = win\nKub");
    expect(readNames("A=b=c\n=x\ny=")).toEqual({ A: "b=c" });
  });
});
