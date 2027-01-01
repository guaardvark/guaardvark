import React from "react";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

const copied = [];
vi.mock("../../utils/copyText", () => ({ default: (text) => { copied.push(text); return Promise.resolve(true); } }));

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

describe("ImageLightbox prompt copy", () => {
  const PROMPT = "A street market at night, lanterns over the fruit stalls, wet cobblestones, people in rain jackets";
  const SENT = "Photo of a night street market, paper lanterns above fruit stalls, rain-wet cobblestones, shoppers in rain jackets";

  it("copies the whole prompt and the prompt sent to the model", async () => {
    copied.length = 0;
    render(
      <ImageLightbox
        imageUrl={URL_}
        imageName={PROMPT}
        caption={`Sent to the model: ${SENT}`}
        prompt={PROMPT}
        sentPrompt={SENT}
        onClose={() => {}}
      />,
    );
    fireEvent.click(screen.getByLabelText("Copy prompt"));
    fireEvent.click(screen.getByLabelText("Copy the prompt sent to the model"));
    expect(copied).toEqual([PROMPT, SENT]);
    // The tick says it worked.
    expect(await screen.findAllByTestId("CheckIcon")).toHaveLength(2);
  });

  it("offers no copy without a prompt", () => {
    render(<ImageLightbox imageUrl={URL_} imageName="scan.png" onClose={() => {}} />);
    expect(screen.queryByLabelText("Copy prompt")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Copy the prompt sent to the model")).not.toBeInTheDocument();
  });

  it("copying does not close the lightbox", () => {
    const onClose = vi.fn();
    render(<ImageLightbox imageUrl={URL_} imageName={PROMPT} prompt={PROMPT} onClose={onClose} />);
    fireEvent.click(screen.getByLabelText("Copy prompt"));
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("ImageLightbox icon button names", () => {
  it("names the arrows, Download and Close for screen readers", () => {
    render(
      <ImageLightbox
        imageUrl={URL_}
        imageName="one.png"
        hasPrev
        hasNext
        onPrev={() => {}}
        onNext={() => {}}
        onDownload={() => {}}
        onClose={() => {}}
      />,
    );
    expect(screen.getByRole("button", { name: "Previous image" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next image" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Download image" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Close" })).toBeInTheDocument();
  });
});

describe("ImageLightbox render details (#691)", () => {
  const LINE = "FLUX 3 Image Klein · 1024×1024 · 15 steps · guidance 1.0 · seed 4117345930 · 51 s";

  it("shows the line under the prompt and copies the seed", () => {
    copied.length = 0;
    render(<ImageLightbox imageUrl={URL_} prompt="a tram" details={LINE} seed={4117345930} onClose={() => {}} />);
    expect(screen.getByTestId("lightbox-render-details")).toHaveTextContent(LINE);
    fireEvent.click(screen.getByLabelText("Copy seed"));
    expect(copied).toEqual(["4117345930"]);
  });

  it("shows no line without details", () => {
    render(<ImageLightbox imageUrl={URL_} prompt="a tram" seed={7} onClose={() => {}} />);
    expect(screen.queryByTestId("lightbox-render-details")).toBeNull();
    expect(screen.queryByLabelText("Copy seed")).toBeNull();
  });
});
