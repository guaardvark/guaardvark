// Cancel shows while the server says something runs, and a cancelled production offers Retry.
import React from "react";
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

vi.mock("./StoryboardGrid", () => ({ default: () => null }));
vi.mock("./CastingPanel", () => ({ default: () => null }));
vi.mock("./RenderSettings", () => ({ default: () => null }));
vi.mock("../common/ProjectTemplateButtons", () => ({ SaveTemplateButton: () => null }));

import ProductionDetail from "./ProductionDetail";

const production = (over) => ({
  id: 7, name: "Harbor", script_text: "INT.", shots: [], settings_json: {},
  current_stage: "storyboard_gen", status: "storyboard_gen", can_cancel: true, ...over,
});

describe("ProductionDetail cancel", () => {
  it("offers Cancel while something runs", () => {
    const onCancel = vi.fn();
    render(<ProductionDetail production={production()} onCancel={onCancel} />);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalledWith(7);
  });

  it("offers Retry and no Cancel once cancelled", () => {
    const onRetry = vi.fn();
    render(<ProductionDetail production={production({ status: "cancelled", can_cancel: false })} onCancel={vi.fn()} onRetry={onRetry} />);
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Retry stage" }));
    expect(onRetry).toHaveBeenCalledWith(7);
    expect(screen.getByText(/Finished pictures and clips are kept/)).toBeTruthy();
  });

  it("offers no Cancel while the production waits for the person", () => {
    render(<ProductionDetail production={production({ current_stage: "awaiting_approval", status: "awaiting_approval", can_cancel: false })} onCancel={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
  });
});
