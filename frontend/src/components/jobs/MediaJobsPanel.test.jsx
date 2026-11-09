import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

const JOBS = {
  video_gen: [
    { id: "video_gen:a", native_id: "a", kind: "video_gen", label: "Beach batch", status: "running", progress: 40,
      cancellable: true, metadata: { pausable: true } },
    { id: "video_gen:b", native_id: "b", kind: "video_gen", label: "Old batch", status: "completed", progress: 100,
      finished_at: "2026-11-20T10:00:00", cancellable: false, metadata: {} },
    { id: "video_gen:c", native_id: "c", kind: "video_gen", label: "Held batch", status: "paused",
      cancellable: true, metadata: { resumable: true } },
  ],
  music_video: [
    { id: "music_video:1", native_id: "1", kind: "music_video", label: "Song video", status: "completed",
      finished_at: "2026-11-21T10:00:00", cancellable: false },
  ],
  video_render: [
    { id: "video_render:p", native_id: "p", kind: "video_render", label: "Exporting timeline", status: "running",
      progress: 10, cancellable: false },
  ],
  image_batch: [
    { id: "image_batch:i", native_id: "i", kind: "image_batch", label: "Images: Posters", status: "failed",
      finished_at: "2026-11-22T10:00:00", cancellable: false },
  ],
};

const api = vi.hoisted(() => ({
  listJobs: vi.fn(),
  pauseJob: vi.fn(async () => ({ paused: true })),
  resumeJob: vi.fn(async () => ({ resumed: true })),
  cancelJob: vi.fn(async () => ({ cancelled: true })),
}));

vi.mock("../../api/jobsService", () => ({
  JOB_KINDS_FOR_MEDIA_PANEL: ["video_gen", "music_video", "video_render", "image_batch"],
  listJobs: (...args) => api.listJobs(...args),
  pauseJob: (...args) => api.pauseJob(...args),
  resumeJob: (...args) => api.resumeJob(...args),
  cancelJob: (...args) => api.cancelJob(...args),
}));

import MediaJobsPanel from "./MediaJobsPanel";

describe("MediaJobsPanel", () => {
  beforeEach(() => {
    Object.values(api).forEach((fn) => fn.mockClear());
    api.listJobs.mockImplementation(async ({ kinds }) => ({ jobs: JOBS[kinds[0]] || [] }));
  });

  it("asks for each kind on its own and keeps finished jobs in the list", async () => {
    render(<MediaJobsPanel />);
    expect(await screen.findByText("Old batch")).toBeInTheDocument();
    for (const label of ["Beach batch", "Held batch", "Song video", "Exporting timeline", "Images: Posters"]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    expect(api.listJobs.mock.calls.map(([args]) => args.kinds)).toEqual([
      ["video_gen"], ["music_video"], ["video_render"], ["image_batch"],
    ]);
    expect(api.listJobs.mock.calls.every(([args]) => args.statuses === undefined)).toBe(true);
  });

  it("pauses and resumes video batches", async () => {
    render(<MediaJobsPanel />);
    fireEvent.click(await screen.findByTestId("video-job-pause-a"));
    await waitFor(() => expect(api.pauseJob).toHaveBeenCalledWith("video_gen:a"));
    fireEvent.click(screen.getByTestId("video-job-resume-c"));
    await waitFor(() => expect(api.resumeJob).toHaveBeenCalledWith("video_gen:c"));
    expect(screen.queryByTestId("video-job-pause-b")).toBeNull();
  });

  it("filters to finished jobs", async () => {
    render(<MediaJobsPanel />);
    await screen.findByText("Beach batch");
    fireEvent.click(screen.getByRole("radio", { name: "Finished" }));
    expect(screen.queryByText("Beach batch")).toBeNull();
    expect(screen.getByText("Old batch")).toBeInTheDocument();
    expect(screen.getByText("Images: Posters")).toBeInTheDocument();
  });

  it("leaves the title to the board card when embedded", async () => {
    render(<MediaJobsPanel embedded />);
    await screen.findByText("Old batch");
    expect(screen.queryByText("Media jobs")).toBeNull();
    expect(screen.getByText(/^Video batches, music videos, image batches/)).toBeInTheDocument();
  });
});
