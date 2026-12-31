import React from "react";
import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { BetterRenderButtons, CinemaNote } from "./LipSyncPill";

describe("BetterRenderButtons", () => {
  it("offers the full render and the larger one on a quick clip", () => {
    const onRender = vi.fn();
    render(<BetterRenderButtons result={{ better_renders: ["full", "cinema"] }} onRender={onRender} />);
    fireEvent.click(screen.getByRole("button", { name: /full/i }));
    fireEvent.click(screen.getByRole("button", { name: /1280×720/ }));
    expect(onRender.mock.calls).toEqual([["full"], ["cinema"]]);
  });

  it.each([[{ better_renders: [] }], [{}], [null]])("shows nothing when there is no better render: %j", (result) => {
    const { container } = render(<BetterRenderButtons result={result} onRender={() => {}} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("CinemaNote", () => {
  it("says a clip kept the smaller size, and nothing for one drawn larger", () => {
    const { rerender, container } = render(<CinemaNote cinema={{ problem: "Out of GPU memory" }} />);
    expect(screen.getByText(/832×480/)).toBeInTheDocument();
    rerender(<CinemaNote cinema={{ width: 1280, height: 720 }} />);
    expect(container).toBeEmptyDOMElement();
  });
});
