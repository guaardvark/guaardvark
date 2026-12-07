import React from "react";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

import ImageLightbox from "./ImageLightbox";

const URL_ = "/api/batch-image/image/b1/one.png";

describe("ImageLightbox tooltips", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("opens its tooltips above the lightbox, not behind it", () => {
    render(<ImageLightbox imageUrl={URL_} documentId={7} onClose={() => {}} />);
    fireEvent.mouseOver(screen.getByTestId("EditIcon"));
    act(() => vi.advanceTimersByTime(1000));
    const popper = screen.getByRole("tooltip");
    expect(popper).toHaveTextContent("Edit image (E)");
    // The lightbox itself sits at 9999.
    expect(Number(getComputedStyle(popper).zIndex)).toBeGreaterThan(9999);
  });
});
