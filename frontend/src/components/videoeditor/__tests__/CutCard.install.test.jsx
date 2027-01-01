// Make the video on a machine without the cut engine's packages: one press
// installs them and makes the video.
import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("react-router-dom", () => ({ useNavigate: () => vi.fn() }));
vi.mock("../../../api/cutService", async () => {
  const actual = await vi.importActual("../../../api/cutService");
  return { ...actual, submitCutJob: vi.fn(), followCutJob: vi.fn(), installCutEngine: vi.fn() };
});
vi.mock("../../../api/videoEditorService", async () => {
  const actual = await vi.importActual("../../../api/videoEditorService");
  return {
    ...actual,
    getEditorTools: vi.fn(async () => ({ melt: { found: true }, shotcut: { found: true } })),
    listProjects: vi.fn(async () => ({ projects: [] })),
    listStyleRecipes: vi.fn(async () => []),
  };
});
vi.mock("../../../api/networkAccess", () => ({ offerNetworkAccess: () => false }));
vi.mock("../usePlanJob", () => ({ usePlanJob: () => ({ start: vi.fn(), planning: false, progress: 0, stageLabel: "", error: null }) }));
vi.mock("../../../hooks/useJobsGate", () => ({ default: () => ({ gpuBlocked: false }) }));
vi.mock("../ArrangementPreview", () => ({ default: () => null }));
vi.mock("../../share/ShareExportButton", () => ({ default: () => null }));
vi.mock("../../common/GpuGateBanner", () => ({ default: () => null }));

import { CutNotInstalled, followCutJob, installCutEngine, submitCutJob } from "../../../api/cutService";
import CutCard from "../CutCard";

const cut = { source: "clips", clips: [{ id: 5, filename: "harbor.mp4" }], style: "walkthrough", frame: "source" };
const show = (onWork) => render(
  <CutCard cut={cut} setCut={vi.fn()} styles={[{ id: "walkthrough", name: "Walkthrough" }]} take={null} onWork={onWork} />,
);

beforeEach(() => {
  submitCutJob.mockReset();
  installCutEngine.mockReset();
  followCutJob.mockReset();
  followCutJob.mockResolvedValue({ id: "a1", status: "done", result: { ok: false } });
});

describe("Make the video without the cut engine", () => {
  it("installs it on the press, says so to the timeline, and goes on", async () => {
    submitCutJob.mockRejectedValueOnce(new CutNotInstalled("about 35 MB")).mockResolvedValue({ id: "a1" });
    let installed;
    installCutEngine.mockReturnValue(new Promise((done) => { installed = done; }));
    const onWork = vi.fn();
    show(onWork);
    fireEvent.click(await screen.findByRole("button", { name: "Make the video" }));
    await waitFor(() => expect(installCutEngine).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/about 35 MB/)).toBeTruthy();
    await waitFor(() => expect(onWork).toHaveBeenLastCalledWith(expect.objectContaining({ busy: true, installing: true })));
    installed({ installed: true });
    await waitFor(() => expect(submitCutJob).toHaveBeenCalledTimes(2));
  });

  it("offers Install again when it fails", async () => {
    submitCutJob.mockRejectedValue(new CutNotInstalled("about 35 MB"));
    installCutEngine.mockRejectedValue(new Error("no room on the disk"));
    const onWork = vi.fn();
    show(onWork);
    fireEvent.click(await screen.findByRole("button", { name: "Make the video" }));
    expect(await screen.findByText(/no room on the disk/)).toBeTruthy();
    expect(onWork).toHaveBeenLastCalledWith(expect.objectContaining({ failed: expect.stringMatching(/no room on the disk/) }));
    fireEvent.click(screen.getByRole("button", { name: "Install" }));
    await waitFor(() => expect(installCutEngine).toHaveBeenCalledTimes(2));
  });
});
