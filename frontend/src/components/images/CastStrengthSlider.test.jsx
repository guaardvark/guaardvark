import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import CastStrengthSlider from "./CastStrengthSlider";

const answer = (data) => Promise.resolve({ ok: true, json: () => Promise.resolve({ data }) });

beforeEach(() => {
  global.fetch = vi.fn(() => answer({ strength: 1.3, family: "zimage", min: 0, max: 1.5 }));
});
afterEach(() => { delete global.fetch; });

describe("CastStrengthSlider (#584)", () => {
  it("starts at the Settings value the backend works out for the cast and model", async () => {
    render(<CastStrengthSlider subjectIds={[2]} model="zimage-turbo" value={null} onChange={() => {}} />);
    await screen.findByText("1.30");
    const url = String(global.fetch.mock.calls[0][0]);
    expect(url).toContain("/batch-image/cast-lora-strength?");
    expect(url).toContain("subject_ids=2");
    expect(url).toContain("model=zimage-turbo");
    // Untouched: no way back needed.
    expect(screen.queryByRole("button", { name: /Settings value/ })).toBeNull();
  });

  it("shows the value set for this render and offers the Settings value back", async () => {
    const onChange = vi.fn();
    render(<CastStrengthSlider subjectIds={[2]} model="auto" value={0.5} onChange={onChange} />);
    await screen.findByText("0.50");
    const back = await screen.findByRole("button", { name: "Settings value (1.30)" });
    fireEvent.click(back);
    expect(onChange).toHaveBeenCalledWith(null);
  });

  it("moving the slider reports the value", async () => {
    const onChange = vi.fn();
    render(<CastStrengthSlider subjectIds={[2]} model="auto" value={null} onChange={onChange} />);
    await screen.findByText("1.30");
    const input = screen.getByRole("slider");
    fireEvent.change(input, { target: { value: 0.75 } });
    expect(onChange).toHaveBeenCalledWith(0.75);
  });

  it("nothing without a cast or a LoRA", async () => {
    const { container, rerender } = render(<CastStrengthSlider subjectIds={[]} value={null} onChange={() => {}} />);
    expect(container.textContent).toBe("");
    global.fetch = vi.fn(() => answer({ strength: null, min: 0, max: 1.5 }));
    rerender(<CastStrengthSlider subjectIds={[9]} value={null} onChange={() => {}} />);
    await waitFor(() => expect(global.fetch).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });
});
