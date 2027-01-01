import React from "react";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

const copied = [];
vi.mock("../../utils/copyText", () => ({ default: (text) => { copied.push(text); return Promise.resolve(true); } }));

import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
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

describe("ImageLightbox edit", () => {
  const Where = () => {
    const { pathname, search } = useLocation();
    return <p>{pathname + search}</p>;
  };
  const inApp = (props, at = "/images") => render(
    <MemoryRouter initialEntries={[at]}>
      <Routes>
        <Route path="/images" element={<ImageLightbox imageUrl={URL_} onClose={() => {}} {...props} />} />
        <Route path="/image-edit" element={<Where />} />
      </Routes>
    </MemoryRouter>,
  );

  it("opens the Image Edit page with the picture and the library file it came from", () => {
    inApp({ documentId: 7 });
    fireEvent.click(screen.getByRole("button", { name: "Edit image (E)" }));
    expect(screen.getByText(`/image-edit?image=${encodeURIComponent(URL_)}&document=7`)).toBeInTheDocument();
  });

  it("does so on E and when it is opened to edit", () => {
    const first = inApp({});
    fireEvent.keyDown(window, { key: "e" });
    expect(screen.getByText(`/image-edit?image=${encodeURIComponent(URL_)}`)).toBeInTheDocument();
    first.unmount();
    inApp({ documentId: 7, initialEditMode: true });
    expect(screen.getByText(/document=7/)).toBeInTheDocument();
  });

  it("keeps its own editor where the page cannot be reached", () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ json: () => ({ success: false }) })));
    render(<ImageLightbox imageUrl={URL_} documentId={7} onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit image (E)" }));
    expect(screen.getByText(/Scroll to zoom/)).toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});
