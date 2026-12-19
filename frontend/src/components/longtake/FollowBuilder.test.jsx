import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import FollowBuilder from "./FollowBuilder";

const plan = { subject: "A duck", keyframes: [
  { index: 0, source: "file", t: 0, frame: "Living room" },
  { index: 1, source: "edit", t: 3.75, change_kind: "place", change: "Enter the kitchen." },
  { index: 2, source: "edit", t: 7.5, change_kind: "pose", change: "Step onto the counter." },
] };

it("shows planned changes at their actual times and edits the selected transition", () => {
  const onChange = vi.fn();
  const onSubject = vi.fn();
  render(<FollowBuilder plan={plan} onChange={onChange} onSubject={onSubject} />);
  expect(screen.getByText("3.75 s")).toBeTruthy();
  expect(screen.getByText("Enter the kitchen.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Edit change for keyframe 3" }));
  expect(onChange).toHaveBeenCalledWith(plan.keyframes[2]);
  fireEvent.change(screen.getByLabelText("Character to follow"), { target: { value: "A duck in a scarf" } });
  fireEvent.click(screen.getByText("Update character description"));
  expect(onSubject).toHaveBeenCalledWith("A duck in a scarf");
});

it("keeps the plan readable during a job but blocks changes", () => {
  render(<FollowBuilder plan={plan} disabled />);
  expect(screen.getByText("Step onto the counter.")).toBeTruthy();
  expect(screen.getByLabelText("Character to follow").disabled).toBe(true);
  expect(screen.getByRole("button", { name: "Edit change for keyframe 2" }).disabled).toBe(true);
});
