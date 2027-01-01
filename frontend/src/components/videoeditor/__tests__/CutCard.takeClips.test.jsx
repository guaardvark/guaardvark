// The clips of the open take on the Cut card: each can be made again by itself
// from its right-click menu, and the new clip takes the old one's place.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";

vi.mock("react-router-dom", () => ({ useNavigate: () => vi.fn() }));
vi.mock("../../../api/videoEditorService", async () => ({
  ...(await vi.importActual("../../../api/videoEditorService")),
  getEditorTools: vi.fn(async () => ({ melt: { found: true }, shotcut: { found: true } })),
  listProjects: vi.fn(async () => ({ projects: [] })),
  listStyleRecipes: vi.fn(async () => []),
}));
vi.mock("../../../api/cutService", async () => ({ ...(await vi.importActual("../../../api/cutService")), listCutStyles: vi.fn(async () => []) }));
vi.mock("../../../api/videoOverlayService", async () => ({
  ...(await vi.importActual("../../../api/videoOverlayService")), listLibraryPage: vi.fn(async () => ({ items: [], total: 0 })),
}));
vi.mock("../../../api/longTakeService", async () => ({
  ...(await vi.importActual("../../../api/longTakeService")), longTakeClipsAmong: vi.fn(), longTakeLibraryClips: vi.fn(),
}));
vi.mock("../../board/boardState", () => ({ loadBoardState: vi.fn(), saveBoardState: vi.fn(async () => {}) }));
vi.mock("../../../api/networkAccess", () => ({ offerNetworkAccess: () => false }));
vi.mock("../usePlanJob", () => ({ usePlanJob: () => ({ start: vi.fn(), planning: false, progress: 0, stageLabel: "", error: null }) }));
vi.mock("../../../hooks/useJobsGate", () => ({ default: () => ({ gpuBlocked: false }) }));
vi.mock("../ArrangementPreview", () => ({ default: () => null }));
vi.mock("../../share/ShareExportButton", () => ({ default: () => null }));
vi.mock("../../common/GpuGateBanner", () => ({ default: () => null }));

import { longTakeClipsAmong, longTakeLibraryClips } from "../../../api/longTakeService";
import { loadBoardState } from "../../board/boardState";
import useEditorTools, { swapCutClip } from "../useEditorTools";

const seg = (n, extra = {}) => ({ id: `s${n}`, index: n, state: "ready", url: `/${n}.mp4`, length_s: 5, ...extra });
const takeWith = (segments, status = "keyframes_ready", at = "2027-01-01T10:00:00+00:00") => ({ id: "ls_1", method: "clips", status, updated_at: at, clips: { ready: segments.length }, plan: { keyframes: [], segments } });
const LATER = "2027-01-01T10:05:00+00:00";
const asks = (over = {}) => ({
  locked: false, canMake: () => false, canRemake: () => true, canSetLength: () => true, make: vi.fn(), remake: vi.fn(), setLength: vi.fn(), ...over,
});
const menuItems = () => screen.getAllByRole("menuitem").map((item) => item.textContent);

beforeEach(() => {
  loadBoardState.mockResolvedValue({ cut: { source: "clips", clips: [{ id: 5, filename: "harbor.mp4" }, { id: 11, filename: "Hill clip 02.mp4", trim: [1, 4.5] }] } });
  longTakeClipsAmong.mockResolvedValue([{ id: 11, clip: "s1", current: true }]);
  longTakeLibraryClips.mockResolvedValue([{ id: 12, filename: "Hill clip 02 (2).mp4" }]);
});

const mount = async (take, takeClips) => {
  const hook = renderHook((props) => useEditorTools(props), { initialProps: { take, takeClips } });
  await waitFor(() => expect(longTakeClipsAmong).toHaveBeenCalled());
  await act(async () => {});
  const view = render(hook.result.current.cutCard);
  const again = async (props) => {
    if (props) await act(async () => hook.rerender(props));
    await act(async () => {});
    view.rerender(hook.result.current.cutCard);
  };
  await again();
  return again;
};

describe("a right-click on a clip of the cut", () => {
  it("offers making it again for a clip of the take, and only the cut's own actions for any other video", async () => {
    await mount(takeWith([seg(0), seg(1)]), asks());
    fireEvent.contextMenu(screen.getAllByTestId("cut-clip")[0]);
    expect(menuItems()).toEqual(["Trim this clip", "Move earlier", "Move later", "Take this clip out of the cut"]);
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
    fireEvent.contextMenu(screen.getAllByTestId("cut-clip")[1]);
    expect(menuItems().slice(0, 2)).toEqual(["Make another version", "Change length"]);
  });

  it("makes that one clip, says so, and puts the new one in its place when the run ends", async () => {
    const running = takeWith([seg(0), seg(1, { state: "making" })], "running", LATER);
    const takeClips = asks({ remake: vi.fn(async () => running) });
    const again = await mount(takeWith([seg(0), seg(1)]), takeClips);
    fireEvent.contextMenu(screen.getAllByTestId("cut-clip")[1]);
    await act(async () => { fireEvent.click(screen.getByRole("menuitem", { name: "Make another version" })); });
    expect(takeClips.remake).toHaveBeenCalledWith(1);
    await again({ take: running, takeClips });
    expect(screen.getByTestId("cut-clip-state").textContent).toMatch(/Clip 2 is being made again/);
    // Ready while the run goes on is not the end: the same run may make it once more.
    await again({ take: takeWith([seg(0), seg(1, { url: "/new.mp4" })], "running", LATER), takeClips });
    expect(longTakeLibraryClips).not.toHaveBeenCalled();
    await again({ take: takeWith([seg(0), seg(1, { url: "/new.mp4", length_s: 3.5 })], "keyframes_ready", LATER), takeClips });
    await waitFor(() => expect(longTakeLibraryClips).toHaveBeenCalledWith("ls_1", "s1"));
    await again();
    expect(screen.getByText("Hill clip 02 (2).mp4")).toBeTruthy();
    expect(screen.queryByText("Hill clip 02.mp4")).toBeNull();
  });
});

describe("a clip replaced on the cut", () => {
  const cut = { clips: [{ id: 11, filename: "a", trim: [1, 4.5] }, { id: 7, filename: "b" }], notes: { 11: { energy: "high" } } };
  it("keeps its place, its notes and the part of its trim the new clip is long enough for", () => {
    const doc = { id: 12, filename: "c" };
    expect(swapCutClip(cut, 11, doc, 5)).toEqual({ clips: [{ id: 12, filename: "c", trim: [1, 4.5] }, { id: 7, filename: "b" }], notes: { 12: { energy: "high" } } });
    expect(swapCutClip(cut, 11, doc, 3.5).clips[0].trim).toEqual([1, null]);
    expect(swapCutClip(cut, 11, doc, 1).clips[0].trim).toBeUndefined();
    expect(swapCutClip(cut, 11, { id: 7, filename: "b" }, 5).clips).toEqual([{ id: 7, filename: "b" }]);
  });
});
