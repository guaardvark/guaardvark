import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import DragDropImageUpload from "./DragDropImageUpload";
import { subjectMayHavePreview, subjectPreviewUrl } from "./CastLibraryView";

vi.mock("axios");

const PATHS = ["/data/cast_refs/7/a.png", "/data/cast_refs/7/b.png"];

describe("Cast cover (#582)", () => {
  it("a star on each reference photo picks it as the cover", () => {
    const onSetCover = vi.fn();
    render(<DragDropImageUpload subjectId={7} existingPaths={PATHS} onSetCover={onSetCover} />);
    const stars = screen.getAllByRole("button", { name: "Use as cover" });
    expect(stars).toHaveLength(2);
    fireEvent.click(stars[1]);
    expect(onSetCover).toHaveBeenCalledWith(1);
  });

  it("the cover's filled star goes back to the first photo", () => {
    const onSetCover = vi.fn();
    render(<DragDropImageUpload subjectId={7} existingPaths={PATHS} coverIndex={1} onSetCover={onSetCover} />);
    const on = screen.getByRole("button", { name: /This is the cover/ });
    expect(on.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(on);
    expect(onSetCover).toHaveBeenCalledWith(null);
  });

  it("no stars without a cover handler", () => {
    render(<DragDropImageUpload subjectId={7} existingPaths={PATHS} />);
    expect(screen.queryByRole("button", { name: "Use as cover" })).toBeNull();
  });

  it("the preview URL changes with the cover", () => {
    const base = subjectPreviewUrl({ id: 3 });
    expect(base).toMatch(/\/cast-library\/subjects\/3\/preview$/);
    expect(subjectPreviewUrl({ id: 3, cover: { ref_index: 2 } })).toBe(`${base}?cover=r2`);
    expect(subjectPreviewUrl({ id: 3, cover: { sample_id: 40 } })).toBe(`${base}?cover=s40`);
  });

  it("a member with a sample cover and no photos still asks for a preview", () => {
    expect(subjectMayHavePreview({ ref_image_paths: [] })).toBe(false);
    expect(subjectMayHavePreview({ ref_image_paths: [], cover: { sample_id: 1 } })).toBe(true);
  });
});
