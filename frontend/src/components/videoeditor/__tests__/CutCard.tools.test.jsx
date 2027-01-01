// The Cut card and the two programs it needs: melt renders the Art Director's
// arrangement, Shotcut opens the project. A press is never met with a raw
// error for want of either: the card says so, installs it, and carries on.
import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

vi.mock("react-router-dom", () => ({ useNavigate: () => vi.fn() }));
vi.mock("../../../api/videoEditorService", async () => {
  const actual = await vi.importActual("../../../api/videoEditorService");
  return {
    ...actual,
    getEditorTools: vi.fn(),
    installEditorTool: vi.fn(),
    openInShotcut: vi.fn(),
    renderArrangement: vi.fn(),
    ensureVideoEditorService: vi.fn(async () => {}),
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

import { ensureVideoEditorService, getEditorTools, installEditorTool, openInShotcut, renderArrangement } from "../../../api/videoEditorService";
import CutCard from "../CutCard";
import { directedKey } from "../CutDirector";

const base = {
  source: "clips",
  clips: [{ id: 5, filename: "harbor.mp4" }],
  song: { id: 9, filename: "song.wav" },
  style: "walkthrough",
  frame: "source",
  barsPerCut: 2,
};
const directedCut = () => ({
  ...base,
  directed: {
    key: directedKey(base),
    job: "plan1",
    notes: "{}",
    result: { arrangement: { clips: [{ clip_id: "5" }] }, song: { duration_seconds: 12 }, clip_analyses: [] },
  },
});
const madeCut = () => ({
  ...directedCut(),
  made: { key: "director:plan1", doc: { id: 99, filename: "cut.mp4" }, mlt: "cut.mlt", project: true },
});
const styles = [{ id: "walkthrough", name: "Walkthrough" }];
const show = (cut) => render(<CutCard cut={cut} setCut={vi.fn()} styles={styles} take={null} />);

beforeEach(() => {
  getEditorTools.mockReset();
  installEditorTool.mockReset();
  openInShotcut.mockReset();
  renderArrangement.mockReset();
  renderArrangement.mockResolvedValue({ documents: [{ id: 99, filename: "cut.mp4" }], mlt_path: "cut.mlt" });
  installEditorTool.mockResolvedValue({ success: true });
});

describe("the Cut card without melt", () => {
  it("says so before any press and offers Install melt", async () => {
    getEditorTools.mockResolvedValue({ melt: { found: false }, shotcut: { found: true } });
    show(directedCut());
    const ask = await screen.findByTestId("cut-needs-melt");
    expect(ask.textContent).toMatch(/rendered with melt, which is not installed/);
    expect(screen.getByRole("button", { name: "Install melt" })).toBeTruthy();
  });

  it("holds Make the video, installs melt, then makes the video", async () => {
    getEditorTools.mockResolvedValue({ melt: { found: false }, shotcut: { found: true } });
    show(directedCut());
    await screen.findByTestId("cut-needs-melt");
    fireEvent.click(screen.getByRole("button", { name: "Make the video" }));
    expect(renderArrangement).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Install melt" }));
    await waitFor(() => expect(installEditorTool).toHaveBeenCalledWith("melt"));
    await waitFor(() => expect(renderArrangement).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByTestId("cut-needs-melt")).toBeNull());
  });

  it("turns the render's own refusal into the same Install, and carries on after it", async () => {
    // What is installed could not be read, so the render is the first to say.
    getEditorTools.mockRejectedValue(new Error("offline"));
    renderArrangement.mockRejectedValueOnce({ response: { status: 409, data: { missing: "melt", error: "The video is rendered with melt, which is not installed on this machine." } } });
    show(directedCut());
    fireEvent.click(screen.getByRole("button", { name: "Make the video" }));
    const ask = await screen.findByTestId("cut-needs-melt");
    expect(ask.textContent).toMatch(/The video is rendered with melt/);
    fireEvent.click(screen.getByRole("button", { name: "Install melt" }));
    await waitFor(() => expect(renderArrangement).toHaveBeenCalledTimes(2));
  });

  it("keeps the Install button and shows why when the install did not go through", async () => {
    getEditorTools.mockResolvedValue({ melt: { found: false }, shotcut: { found: true } });
    const refused = { response: { status: 409, data: { error: "Run this on the machine itself, then try again: sudo apt-get update && sudo apt-get install -y melt" } } };
    refused.videoEditorMessage = refused.response.data.error;
    installEditorTool.mockRejectedValue(refused);
    show(directedCut());
    fireEvent.click(await screen.findByRole("button", { name: "Install melt" }));
    await waitFor(() => expect(screen.getByTestId("cut-needs-melt").textContent).toMatch(/sudo apt-get install -y melt/));
    expect(screen.getByRole("button", { name: "Install melt" })).toBeTruthy();
    expect(renderArrangement).not.toHaveBeenCalled();
  });
});

describe("Open in Shotcut with the editor service stopped", () => {
  it("starts the service, then opens the project", async () => {
    getEditorTools.mockResolvedValue({ melt: { found: true }, shotcut: { found: true } });
    const order = [];
    ensureVideoEditorService.mockImplementation(async (onStarting) => { onStarting?.(); order.push("service"); });
    openInShotcut.mockImplementation(async () => { order.push("shotcut"); return { launched: "cut.mlt" }; });
    show(madeCut());
    await waitFor(() => expect(getEditorTools).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("button", { name: "Open in Shotcut" }));
    await waitFor(() => expect(openInShotcut).toHaveBeenCalledWith("cut.mlt"));
    expect(order).toEqual(["service", "shotcut"]);
    await screen.findByText("Shotcut is opening the project.");
    ensureVideoEditorService.mockImplementation(async () => {});
  });

  it("shows why the service could not be started", async () => {
    getEditorTools.mockResolvedValue({ melt: { found: true }, shotcut: { found: true } });
    ensureVideoEditorService.mockRejectedValueOnce(new Error("The editor service did not start."));
    show(madeCut());
    await waitFor(() => expect(getEditorTools).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("button", { name: "Open in Shotcut" }));
    await screen.findByText(/The editor service did not start\./);
    expect(openInShotcut).not.toHaveBeenCalled();
  });
});

describe("Open in Shotcut without Shotcut", () => {
  it("says Shotcut is not installed, installs it, then opens the project", async () => {
    getEditorTools.mockResolvedValue({ melt: { found: true }, shotcut: { found: false } });
    openInShotcut.mockResolvedValue({ launched: "cut.mlt" });
    show(madeCut());
    await waitFor(() => expect(getEditorTools).toHaveBeenCalled());
    await waitFor(() => {
      fireEvent.click(screen.getByRole("button", { name: "Open in Shotcut" }));
      expect(screen.getByTestId("cut-needs-shotcut")).toBeTruthy();
    });
    expect(screen.getByTestId("cut-needs-shotcut").textContent).toMatch(/Shotcut is not installed on this machine/);
    expect(openInShotcut).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Install Shotcut" }));
    await waitFor(() => expect(installEditorTool).toHaveBeenCalledWith("shotcut"));
    await waitFor(() => expect(openInShotcut).toHaveBeenCalledWith("cut.mlt"));
    await screen.findByText("Shotcut is opening the project.");
  });

  it("turns the service's own refusal into the Install button", async () => {
    getEditorTools.mockRejectedValue(new Error("offline"));
    const refused = { response: { status: 409, data: { missing: "shotcut", error: "Shotcut is not installed on this machine, so the project cannot be opened in it." } } };
    refused.videoEditorMessage = refused.response.data.error;
    openInShotcut.mockRejectedValueOnce(refused);
    show(madeCut());
    fireEvent.click(screen.getByRole("button", { name: "Open in Shotcut" }));
    await screen.findByTestId("cut-needs-shotcut");
    expect(screen.getByRole("button", { name: "Install Shotcut" })).toBeTruthy();
  });
});
