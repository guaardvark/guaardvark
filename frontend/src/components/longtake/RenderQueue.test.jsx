import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import RenderQueue from "./RenderQueue";

const ROWS = [
  { id: "ls_00000000000c", number: 3, status: "rendering", started_at: 1000, phase: "sampling" },
  { id: "ls_00000000000b", number: 2, status: "queued" },
  { id: "ls_00000000000a", number: 1, status: "done", version_id: "v1", version_number: 4, seconds: 241 },
  { id: "ls_000000000009", number: 0, status: "failed", error: "out of memory" },
];

const renderQueue = (props) => render(
  <RenderQueue rows={ROWS} versionUrl={(id) => `/api/long-shot/x/file/${id}.mp4`} now={1_000_000 + 125_000}
    onPlay={vi.fn()} onStop={vi.fn()} onRemove={vi.fn()} {...props} />,
);

describe("RenderQueue", () => {
  it("lists each render with what can be done with it", () => {
    renderQueue();
    expect(screen.getByText("Render 4 · 4:01")).toBeInTheDocument();
    expect(screen.getByText("out of memory")).toBeInTheDocument();
    // Stop only for the ones that wait or run; play only for a finished one.
    expect(screen.getAllByRole("button", { name: /stop this render/i })).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: /play this render/i })).toHaveLength(1);
  });

  it("plays, stops and removes the render it is pressed on", () => {
    const onPlay = vi.fn();
    const onStop = vi.fn();
    const onRemove = vi.fn();
    renderQueue({ onPlay, onStop, onRemove });
    fireEvent.click(screen.getByRole("button", { name: /play this render/i }));
    expect(onPlay).toHaveBeenCalledWith("/api/long-shot/x/file/v1.mp4");
    fireEvent.click(screen.getAllByRole("button", { name: /stop this render/i })[1]);
    expect(onStop).toHaveBeenCalledWith("ls_00000000000b");
    fireEvent.click(screen.getAllByRole("button", { name: /take it off the list/i })[3]);
    expect(onRemove).toHaveBeenCalledWith("ls_000000000009");
  });

  it("shows nothing for a take with no queued renders", () => {
    const { container } = renderQueue({ rows: [] });
    expect(container).toBeEmptyDOMElement();
  });
});
