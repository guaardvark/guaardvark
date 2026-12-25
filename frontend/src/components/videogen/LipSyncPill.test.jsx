import React from "react";
import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { FullRenderButton } from "./LipSyncPill";

describe("FullRenderButton", () => {
  it("offers the full render on a quick lip-sync clip", () => {
    const onRender = vi.fn();
    render(<FullRenderButton result={{ success: true, metadata: { can_render_full: true } }} onRender={onRender} />);
    fireEvent.click(screen.getByRole("button", { name: /full/i }));
    expect(onRender).toHaveBeenCalledTimes(1);
  });

  it.each([
    [{ success: true, metadata: { can_render_full: false } }],
    [{ success: true, metadata: {} }],
    [{ success: false, metadata: { can_render_full: true } }],
  ])("shows nothing when there is no fuller render: %j", (result) => {
    const { container } = render(<FullRenderButton result={result} onRender={() => {}} />);
    expect(container).toBeEmptyDOMElement();
  });
});
