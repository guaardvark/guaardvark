import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import TakeTitleBar from "./TakeTitleBar";

const TAKES = [
  { id: "ls_000000000001", title: "The standoff", brief: "snowman and reindeer", duration_s: 11, status: "done" },
  { id: "ls_000000000002", title: "Party reveal", brief: "duck with a muffin", duration_s: 20, status: "planned" },
];

const renderBar = (props) =>
  render(<TakeTitleBar title="The standoff" takes={TAKES} currentId="ls_000000000001" onSave={vi.fn()} onOpen={vi.fn()} {...props} />);

describe("TakeTitleBar", () => {
  it("saves a changed name with the save icon or Enter, and not an unchanged one", () => {
    const onSave = vi.fn();
    renderBar({ onSave });
    const box = screen.getByRole("textbox", { name: /take name/i });
    expect(screen.getByRole("button", { name: /save the name/i })).toBeDisabled();
    fireEvent.change(box, { target: { value: "  The standoff at Camp 42B " } });
    fireEvent.click(screen.getByRole("button", { name: /save the name/i }));
    expect(onSave).toHaveBeenCalledWith("The standoff at Camp 42B");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSave).toHaveBeenCalledTimes(2);
  });

  it("puts the name back on Escape", () => {
    renderBar();
    const box = screen.getByRole("textbox", { name: /take name/i });
    fireEvent.change(box, { target: { value: "something else" } });
    fireEvent.keyDown(box, { key: "Escape" });
    expect(box).toHaveValue("The standoff");
  });

  it("opens a take, or a new one, from the load list, which searches names and briefs", () => {
    const onOpen = vi.fn();
    renderBar({ onOpen });
    fireEvent.click(screen.getByRole("button", { name: /open a take/i }));
    fireEvent.change(screen.getByPlaceholderText(/search/i), { target: { value: "muffin" } });
    expect(screen.queryByText("The standoff")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("Party reveal"));
    expect(onOpen).toHaveBeenCalledWith("ls_000000000002");
  });

  it("starts a new take from the load list", () => {
    const onOpen = vi.fn();
    renderBar({ onOpen });
    fireEvent.click(screen.getByRole("button", { name: /open a take/i }));
    fireEvent.click(screen.getByRole("button", { name: /new take/i }));
    expect(onOpen).toHaveBeenCalledWith("");
  });
});
