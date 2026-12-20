import React from "react";
import { describe, it, expect, beforeEach, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

const getJobPriority = vi.fn();
const setJobOrderMode = vi.fn();
vi.mock("../../../api/settingsService", () => ({
  getJobPriority: (...args) => getJobPriority(...args),
  setJobOrderMode: (...args) => setJobOrderMode(...args),
}));

import JobOrderSetting from "../JobOrderSetting";

const slider = () => screen.getByRole("slider");
const explain = () => screen.getByTestId("job-order-explain");

beforeEach(() => {
  getJobPriority.mockReset();
  setJobOrderMode.mockReset();
});

describe("JobOrderSetting", () => {
  it("shows the stored mode with its explanation", async () => {
    getJobPriority.mockResolvedValue({ data: { job_order_mode: "balanced", job_priority_enabled: true } });
    render(<JobOrderSetting />);
    await waitFor(() => expect(slider()).not.toBeDisabled());
    expect(slider()).toHaveAttribute("aria-valuetext", "Balanced");
    expect(explain()).toHaveTextContent("Nothing pauses for a chat.");
    expect(setJobOrderMode).not.toHaveBeenCalled();
  });

  it("reads the older on/off answer as interactive first", async () => {
    getJobPriority.mockResolvedValue({ data: { job_priority_enabled: true } });
    render(<JobOrderSetting />);
    await waitFor(() => expect(slider()).toHaveAttribute("aria-valuetext", "Interactive first"));
  });

  it("saves a step toward first come, first served", async () => {
    getJobPriority.mockResolvedValue({ data: { job_order_mode: "balanced" } });
    setJobOrderMode.mockResolvedValue({ data: { job_order_mode: "fifo", job_priority_enabled: false } });
    const showMessage = vi.fn();
    render(<JobOrderSetting showMessage={showMessage} />);
    await waitFor(() => expect(slider()).not.toBeDisabled());
    fireEvent.keyDown(slider(), { key: "ArrowLeft" });
    await waitFor(() => expect(setJobOrderMode).toHaveBeenCalledWith("fifo"));
    await waitFor(() => expect(showMessage).toHaveBeenCalledWith("Job order: first come, first served", "success"));
    expect(slider()).toHaveAttribute("aria-valuetext", "First come, first served");
  });

  it("goes back to the stored mode when the save fails", async () => {
    getJobPriority.mockResolvedValue({ data: { job_order_mode: "balanced" } });
    setJobOrderMode.mockResolvedValue({ error: "database is locked" });
    const showMessage = vi.fn();
    render(<JobOrderSetting showMessage={showMessage} />);
    await waitFor(() => expect(slider()).not.toBeDisabled());
    fireEvent.keyDown(slider(), { key: "ArrowRight" });
    await waitFor(() => expect(showMessage).toHaveBeenCalledWith("Job order was not saved", "error"));
    expect(slider()).toHaveAttribute("aria-valuetext", "Balanced");
  });
});
