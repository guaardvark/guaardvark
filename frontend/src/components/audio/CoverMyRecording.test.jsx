import React from "react";
import { describe, it, expect, beforeEach, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

const coverRecording = vi.fn();
vi.mock("../../api/coverRecordingService", () => ({
  coverRecording: (...args) => coverRecording(...args),
}));
// The library picker has its own tests; here it hands back one recording.
vi.mock("../common/MediaPickerDialog", () => ({
  default: ({ open, onPick, onClose }) => (open ? (
    <button
      type="button"
      onClick={() => {
        onPick([{ id: 12, filename: "Messias.wav" }]);
        onClose();
      }}
    >
      pick Messias
    </button>
  ) : null),
}));

import CoverMyRecording, { DEFAULT_STRENGTH } from "./CoverMyRecording";

const openDialog = async (props = {}) => {
  render(<CoverMyRecording {...props} />);
  fireEvent.click(screen.getByRole("button", { name: "Cover my recording" }));
  return screen.findByRole("dialog");
};

const fill = (dialog) => {
  fireEvent.click(within(dialog).getByRole("button", { name: "Choose a recording" }));
  fireEvent.click(screen.getByText("pick Messias"));
  fireEvent.change(within(dialog).getByLabelText("Style"), { target: { value: "death metal" } });
  fireEvent.change(within(dialog).getByLabelText("Lyrics"), { target: { value: "[Verse]\nla" } });
};

beforeEach(() => {
  coverRecording.mockReset();
});

describe("CoverMyRecording", () => {
  it("starts from the Music tab's style and lyrics, editable for this cover only", async () => {
    let tab = { style: "lofi hip hop, mellow piano", lyrics: "[Verse]\nRain on the window" };
    const musicFields = vi.fn(() => tab);
    let dialog = await openDialog({ musicFields });
    expect(within(dialog).getByLabelText("Style")).toHaveValue("lofi hip hop, mellow piano");
    expect(within(dialog).getByLabelText("Lyrics")).toHaveValue("[Verse]\nRain on the window");

    fireEvent.change(within(dialog).getByLabelText("Style"), { target: { value: "death metal" } });
    expect(tab.style).toBe("lofi hip hop, mellow piano");

    // Reopened after the tab changed: the tab's new text wins.
    fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    tab = { style: "bossa nova", lyrics: "" };
    fireEvent.click(screen.getByRole("button", { name: "Cover my recording" }));
    dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Style")).toHaveValue("bossa nova");
    // A field the tab leaves empty keeps what the dialog had.
    expect(within(dialog).getByLabelText("Lyrics")).toHaveValue("[Verse]\nRain on the window");
  });

  it("stays empty when the Music tab is empty", async () => {
    const dialog = await openDialog({ musicFields: () => ({ style: "  ", lyrics: "" }) });
    expect(within(dialog).getByLabelText("Style")).toHaveValue("");
    expect(within(dialog).getByLabelText("Lyrics")).toHaveValue("");
  });

  it("needs a recording and a style before it can start", async () => {
    const dialog = await openDialog();
    const start = within(dialog).getByRole("button", { name: "Cover" });
    expect(start).toBeDisabled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Choose a recording" }));
    fireEvent.click(screen.getByText("pick Messias"));
    expect(within(dialog).getByText("Recording: Messias.wav")).toBeInTheDocument();
    expect(start).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Style"), { target: { value: "  " } });
    expect(start).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Style"), { target: { value: "death metal" } });
    expect(start).toBeEnabled();
  });

  it("sends the recording, style, lyrics and strength and plays the cover", async () => {
    coverRecording.mockResolvedValue({ document_id: 77 });
    const dialog = await openDialog();
    fill(dialog);
    expect(within(dialog).getByText(`Follow the recording: ${DEFAULT_STRENGTH.toFixed(2)}`)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cover" }));

    await waitFor(() => expect(within(dialog).getByLabelText("Cover", { selector: "audio" })).toBeInTheDocument());
    const sent = coverRecording.mock.calls[0][0];
    expect(sent).toMatchObject({ documentId: 12, stylePrompt: "death metal", lyrics: "[Verse]\nla", strength: DEFAULT_STRENGTH });
    expect(within(dialog).getByLabelText("Cover", { selector: "audio" }))
      .toHaveAttribute("src", "/api/files/document/77/download");
    expect(within(dialog).getByText("Saved to the library.")).toBeInTheDocument();
  });

  it("offers Manage models when ACE-Step 1.5 is not installed", async () => {
    coverRecording.mockRejectedValue(Object.assign(new Error("ACE-Step 1.5 is not installed"), { needsInstall: "ace-step-1.5" }));
    const onOpenModels = vi.fn();
    const dialog = await openDialog({ onOpenModels });
    fill(dialog);
    fireEvent.click(within(dialog).getByRole("button", { name: "Cover" }));

    expect(await within(dialog).findByText("ACE-Step 1.5 is not installed")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: /manage models/i }));
    expect(onOpenModels).toHaveBeenCalledWith("ace-step-1.5");
  });
});
