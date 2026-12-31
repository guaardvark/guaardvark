import React from "react";
import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import BatchQueuePanel from "../BatchQueuePanel";

describe("BatchQueuePanel in a Results card", () => {
  it("scrolls a long queue instead of squashing its rows", () => {
    const queue = Array.from({ length: 12 }, (_, i) => ({
      batch_id: `ImageBatch_${i}`, display_name: `Batch ${i}`, status: "completed",
      total_images: 4, completed_images: 4, failed_images: 0,
    }));
    render(<BatchQueuePanel dense queue={queue} onCancel={vi.fn()} onClearCompleted={vi.fn()} />);
    const strip = screen.getByTestId("image-queue-strip");
    expect(strip).toHaveStyle({ maxHeight: "172px", overflowY: "auto" });
    expect(strip.children).toHaveLength(12);
    for (const row of strip.children) expect(getComputedStyle(row).flexShrink).toBe("0");
  });
});
