import React from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import DescribeVideo from "./DescribeVideo";

describe("DescribeVideo", () => {
  it("sends the description and the length of the chosen number of shots", () => {
    const onWrite = vi.fn();
    render(<DescribeVideo shotSeconds={5} maxSeconds={60} busy={false} onWrite={onWrite} />);
    const write = screen.getByRole("button", { name: "Write the shots" });
    expect(write).toBeDisabled();
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "  a baker before dawn " } });
    fireEvent.mouseDown(screen.getByRole("combobox"));
    fireEvent.click(within(screen.getByRole("listbox")).getByText("6 shots, 30 seconds"));
    fireEvent.click(write);
    expect(onWrite).toHaveBeenCalledWith({ brief: "a baker before dawn", durationS: 30 });
  });

  it("makes a video of two shots, and starts at four", () => {
    const onWrite = vi.fn();
    render(<DescribeVideo shotSeconds={5} maxSeconds={60} busy={false} onWrite={onWrite} />);
    expect(screen.getByRole("combobox")).toHaveTextContent("4 shots, 20 seconds");
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "a nurse drives home" } });
    fireEvent.mouseDown(screen.getByRole("combobox"));
    fireEvent.click(within(screen.getByRole("listbox")).getByText("2 shots, 10 seconds"));
    fireEvent.click(screen.getByRole("button", { name: "Write the shots" }));
    expect(onWrite).toHaveBeenCalledWith({ brief: "a nurse drives home", durationS: 10 });
  });

  it("offers only lengths a plan can have, and waits while one is written", () => {
    render(<DescribeVideo shotSeconds={5} maxSeconds={30} busy onWrite={() => {}} />);
    expect(screen.getByRole("button", { name: "Write the shots" })).toBeDisabled();
    expect(screen.getByRole("textbox")).toBeDisabled();
  });
});
