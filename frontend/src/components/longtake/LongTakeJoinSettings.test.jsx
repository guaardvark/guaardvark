import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import LongTakeJoinSettings from "./LongTakeJoinSettings";

const RANGES = {
  pin_strength: { min: 0.05, max: 1, off: 1, whole: false },
  pin_strength_low: { min: 0, max: 1, off: null, whole: false },
  join_repair_frames: { min: 0, max: 6, off: 0, whole: true },
};

const open = (props) => {
  const onChange = vi.fn();
  render(<LongTakeJoinSettings settings={{}} ranges={RANGES} disabled={false} onChange={onChange} {...props} />);
  fireEvent.click(screen.getByRole("button", { name: /Joins/ }));
  return onChange;
};

describe("LongTakeJoinSettings", () => {
  it("shows nothing when the backend lists no join settings", () => {
    const { container } = render(<LongTakeJoinSettings settings={{}} ranges={{}} onChange={vi.fn()} />);
    expect(container.firstChild).toBeNull();
  });

  it("stays closed until opened and then shows each setting at off", () => {
    render(<LongTakeJoinSettings settings={{}} ranges={RANGES} onChange={vi.fn()} />);
    expect(screen.queryByLabelText("Keyframe strength")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Joins (experimental)" }));
    expect(screen.getByLabelText("Keyframe strength").value).toBe("1");
    expect(screen.getByLabelText("Keyframe strength, detail pass").value).toBe("");
    expect(screen.getByLabelText("Re-made frames per side").value).toBe("0");
  });

  it("sends a changed value when its field is left", () => {
    const onChange = open();
    const field = screen.getByLabelText("Keyframe strength");
    fireEvent.change(field, { target: { value: "0.6" } });
    fireEvent.blur(field);
    expect(onChange).toHaveBeenCalledWith({ pin_strength: 0.6 });
  });

  it("sends null for a field that is emptied, and nothing for one left as it was", () => {
    const onChange = open({ settings: { pin_strength_low: 0.2, join_repair_frames: 2 } });
    const low = screen.getByLabelText("Keyframe strength, detail pass");
    fireEvent.change(low, { target: { value: "" } });
    fireEvent.blur(low);
    expect(onChange).toHaveBeenCalledWith({ pin_strength_low: null });
    onChange.mockClear();
    fireEvent.blur(screen.getByLabelText("Re-made frames per side"));
    expect(onChange).not.toHaveBeenCalled();
  });

  it("puts back the stored value for text it cannot use", () => {
    const onChange = open({ settings: { join_repair_frames: 2 } });
    const field = screen.getByLabelText("Re-made frames per side");
    fireEvent.change(field, { target: { value: "9" } });
    fireEvent.blur(field);
    expect(onChange).not.toHaveBeenCalled();
    expect(field.value).toBe("2");
  });

  it("says how many settings are away from off", () => {
    render(<LongTakeJoinSettings settings={{ pin_strength: 0.7, join_repair_frames: 2 }} ranges={RANGES} onChange={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Joins (experimental): 2 settings changed" })).toBeTruthy();
  });
});
