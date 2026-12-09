import React from "react";
import { describe, it, expect, beforeEach, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

const getSingSetting = vi.fn();
const singInSavedVoice = vi.fn();
vi.mock("../../api/singInVoiceService", () => ({
  getSingSetting: (...args) => getSingSetting(...args),
  singInSavedVoice: (...args) => singInSavedVoice(...args),
}));
// The library picker has its own tests; here it hands back one song.
vi.mock("../common/MediaPickerDialog", () => ({
  default: ({ open, onPick, onClose }) => (open ? (
    <button
      type="button"
      onClick={() => {
        onPick([{ id: 12, filename: "Road Song.wav" }]);
        onClose();
      }}
    >
      pick Road Song
    </button>
  ) : null),
}));

import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import SingInMyVoice from "./SingInMyVoice";

const SettingsAt = () => {
  const { pathname, hash } = useLocation();
  return <div data-testid="settings-at">{pathname + hash}</div>;
};

const clips = [
  { id: "mine", filename: "mine.wav", display_name: "My voice", voice_id: "clone:mine.wav", consented: true },
  { id: "aunt", filename: "aunt.wav", display_name: "Aunt Gravity", voice_id: "clone:aunt.wav", consented: true },
  { id: "raw", filename: "raw.wav", display_name: "Unasked", voice_id: "clone:raw.wav", consented: false },
];

const openDialog = async (props = {}) => {
  render(<SingInMyVoice clips={clips} {...props} />);
  fireEvent.click(await screen.findByRole("button", { name: "Sing it in my voice" }));
  return screen.findByRole("dialog");
};

beforeEach(() => {
  getSingSetting.mockReset();
  singInSavedVoice.mockReset();
  getSingSetting.mockResolvedValue({ enabled: true });
});

describe("SingInMyVoice", () => {
  it("says it is off and links to the voice settings while the switch is off", async () => {
    getSingSetting.mockResolvedValue({ enabled: false });
    render(
      <MemoryRouter initialEntries={["/audio"]}>
        <Routes>
          <Route path="/audio" element={<SingInMyVoice clips={clips} madeSong={{ id: 4 }} />} />
          <Route path="/settings" element={<SettingsAt />} />
        </Routes>
      </MemoryRouter>,
    );
    const hint = await screen.findByTestId("sing-off-hint");
    expect(hint).toHaveTextContent("It is experimental and turned off");
    expect(screen.queryByRole("button", { name: "Sing it in my voice" })).not.toBeInTheDocument();
    fireEvent.click(within(hint).getByRole("link", { name: "turn it on in the voice settings" }));
    // SettingsPage opens the voice settings dialog for this hash.
    expect(await screen.findByTestId("settings-at")).toHaveTextContent("/settings#settings-voice");
  });

  it("offers the feature instead of the line once the switch is on", async () => {
    getSingSetting.mockResolvedValue({ enabled: false });
    const first = render(<MemoryRouter><SingInMyVoice clips={clips} /></MemoryRouter>);
    await screen.findByTestId("sing-off-hint");
    first.unmount();
    // Turned on in Settings; the Music tab reads the switch again when it is shown.
    getSingSetting.mockResolvedValue({ enabled: true });
    render(<MemoryRouter><SingInMyVoice clips={clips} /></MemoryRouter>);
    expect(await screen.findByRole("button", { name: "Sing it in my voice" })).toBeInTheDocument();
    expect(screen.queryByTestId("sing-off-hint")).not.toBeInTheDocument();
  });

  it("shows nothing when the switch cannot be read", async () => {
    getSingSetting.mockRejectedValue(new Error("offline"));
    const { container } = render(<SingInMyVoice clips={clips} />);
    await waitFor(() => expect(getSingSetting).toHaveBeenCalled());
    await act(async () => {});
    expect(container).toBeEmptyDOMElement();
  });

  it("offers the saved voices only, and keeps the melody unless unticked", async () => {
    const dialog = await openDialog({ madeSong: { id: 4 } });
    expect(within(dialog).getByText("Song: the song just made")).toBeInTheDocument();
    expect(within(dialog).getByRole("checkbox", { name: "Keep the original melody" })).toBeChecked();
    fireEvent.mouseDown(within(dialog).getByRole("combobox"));
    const offered = screen.getAllByRole("option").map((option) => option.textContent);
    expect(offered).toEqual(["My voice", "Aunt Gravity"]);
  });

  it("cannot start without a song, and starts with the picked song, voice and melody choice", async () => {
    singInSavedVoice.mockResolvedValue({ document_id: 77, path: "/x/out.wav" });
    const dialog = await openDialog();
    expect(within(dialog).getByText("No song chosen yet.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Start" })).toBeDisabled();

    fireEvent.click(within(dialog).getByRole("button", { name: "Choose a song" }));
    fireEvent.click(screen.getByText("pick Road Song"));
    expect(within(dialog).getByText("Song: Road Song.wav")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Keep the original melody" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Start" }));

    const player = await within(dialog).findByLabelText("The song in your voice");
    expect(player).toHaveAttribute("src", "/api/files/document/77/download");
    expect(singInSavedVoice).toHaveBeenCalledTimes(1);
    expect(singInSavedVoice.mock.calls[0][0]).toMatchObject({
      documentId: 12, voiceId: "clone:mine.wav", keepMelody: false,
    });
    expect(within(dialog).getByText("Saved to Files, in the Audio folder.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Sing it again" })).toBeEnabled();
  });

  it("shows each step while the job runs, and Cancel aborts it", async () => {
    // The service notices an aborted signal on its next poll and rejects as cancelled.
    let call;
    let poll;
    singInSavedVoice.mockImplementation((args) => {
      call = args;
      return new Promise((resolve, reject) => {
        poll = () => args.signal.aborted && reject(Object.assign(new Error("cancelled"), { code: "cancelled" }));
      });
    });
    const dialog = await openDialog({ madeSong: { id: 4 } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Start" }));
    expect(await within(dialog).findByText("Waiting to start")).toBeInTheDocument();

    act(() => call.onProgress({ status: "running", stage: "convert", percent: 12 }));
    expect(within(dialog).getByText("Changing the voice")).toBeInTheDocument();
    expect(within(dialog).getByRole("progressbar", { name: "Sing it in my voice" })).toHaveAttribute("aria-valuenow", "12");
    act(() => call.onProgress({ status: "running", stage: "melody", percent: 17 }));
    expect(within(dialog).getByText(/^Putting the melody back\./)).toBeInTheDocument();
    expect(within(dialog).getByRole("progressbar", { name: "Sing it in my voice" })).not.toHaveAttribute("aria-valuenow");

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(call.signal.aborted).toBe(true);
    await act(async () => { poll(); });
    expect(await within(dialog).findByRole("button", { name: "Close" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("alert")).toBeNull();
  });

  it("shows what the backend refused, with the way to Manage models for a missing model", async () => {
    singInSavedVoice.mockRejectedValue(Object.assign(
      new Error("Hybrid Demucs is not installed (missing hdemucs_high_trained.pt)."),
      { needsInstall: "hdemucs-high" },
    ));
    const onOpenModels = vi.fn();
    const dialog = await openDialog({ madeSong: { id: 4 }, onOpenModels });
    fireEvent.click(within(dialog).getByRole("button", { name: "Start" }));
    expect(await within(dialog).findByText(/Hybrid Demucs is not installed/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Manage models" }));
    expect(onOpenModels).toHaveBeenCalledWith("hdemucs-high");
  });

  it("words a failure that came with no message", async () => {
    singInSavedVoice.mockRejectedValue(Object.assign(new Error("failed"), { code: "failed" }));
    const dialog = await openDialog({ madeSong: { id: 4 } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Start" }));
    expect(await within(dialog).findByText("The song could not be re-sung.")).toBeInTheDocument();
  });

  it("asks for a saved voice when there is none", async () => {
    render(<SingInMyVoice clips={[clips[2]]} madeSong={{ id: 4 }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Sing it in my voice" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/^You have no saved voice yet\./)).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Start" })).toBeDisabled();
  });
});
