import React from "react";
import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import BatchHistoryRow from "../BatchHistoryRow";

const batch = { batch_id: "ImageBatch_1", display_name: "Night city", completed_images: 4, status: "completed" };

describe("BatchHistoryRow", () => {
  it("shows the name and image count, opens on click, and keeps retry and delete to their own buttons", async () => {
    const onOpen = vi.fn();
    const onAdjustRetry = vi.fn();
    const onDelete = vi.fn(() => Promise.resolve());
    render(
      <BatchHistoryRow
        batch={batch}
        dateStr="Nov 16"
        onOpen={onOpen}
        onLoad={vi.fn()}
        onHide={vi.fn()}
        onDelete={onDelete}
        onDownload={vi.fn()}
        onAdjustRetry={onAdjustRetry}
      />,
    );
    expect(screen.getByText("Night city")).toBeInTheDocument();
    expect(screen.getByText("4 images")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Adjust & Retry" }));
    expect(onAdjustRetry).toHaveBeenCalledWith("ImageBatch_1");

    // The X asks first, and says the images leave the disk.
    fireEvent.click(screen.getByRole("button", { name: "Delete batch" }));
    expect(onDelete).not.toHaveBeenCalled();
    expect(screen.getByText("Delete “Night city”? Its 4 images are removed from disk.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(onDelete).toHaveBeenCalledWith("ImageBatch_1"));
    expect(onOpen).not.toHaveBeenCalled();

    fireEvent.click(screen.getByText("Night city"));
    expect(onOpen).toHaveBeenCalledWith(batch, 0);
  });

  it("cancels the delete with Escape and hides from the list only through the menu", () => {
    const onDelete = vi.fn(() => Promise.resolve());
    const onHide = vi.fn();
    render(
      <BatchHistoryRow
        batch={batch}
        onOpen={vi.fn()}
        onLoad={vi.fn()}
        onHide={onHide}
        onDelete={onDelete}
        onDownload={vi.fn()}
        onAdjustRetry={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Delete batch" }));
    fireEvent.keyDown(screen.getByRole("alertdialog"), { key: "Escape" });
    expect(onDelete).not.toHaveBeenCalled();

    fireEvent.contextMenu(screen.getByText("Night city"), { clientX: 10, clientY: 10 });
    fireEvent.click(screen.getByRole("menuitem", { name: "Hide from list" }));
    expect(onHide).toHaveBeenCalledWith("ImageBatch_1");
    expect(onDelete).not.toHaveBeenCalled();
  });

  it("keeps the X disabled while the batch is queued or rendering", () => {
    render(
      <BatchHistoryRow
        batch={{ ...batch, status: "running" }}
        live
        onOpen={vi.fn()}
        onLoad={vi.fn()}
        onHide={vi.fn()}
        onDelete={vi.fn()}
        onDownload={vi.fn()}
        onAdjustRetry={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: "Delete batch" })).toBeDisabled();
  });

  it("loads an unfinished batch instead of opening its gallery", () => {
    const onLoad = vi.fn();
    render(
      <BatchHistoryRow
        batch={{ ...batch, status: "running" }}
        onOpen={vi.fn()}
        onLoad={onLoad}
        onHide={vi.fn()}
        onDownload={vi.fn()}
        onAdjustRetry={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText("Night city"));
    expect(onLoad).toHaveBeenCalledWith("ImageBatch_1");
    expect(screen.getByText("running")).toBeInTheDocument();
  });
});
