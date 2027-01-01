import React from "react";
import { describe, it, expect, beforeEach, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";

// The install hook is the store's; here only what the picker does with it.
let waiting = null;
const start = vi.fn();
vi.mock("../../../stores/useModelDownloadsStore", () => ({
  useDownloadStatus: () => ({ is_downloading: true, progress: 42 }),
  useInstallThen: () => ({ waiting, start, pending: () => waiting, cancel: vi.fn() }),
}));

import StillsModelPicker from "../StillsModelPicker";

const PROFILES = [
  { id: "zimage-turbo", name: "Z-Image Turbo" },
  { id: "ideogram4", name: "Ideogram 4", installed: true, install_id: "ideogram4" },
  { id: "flux3-klein", name: "FLUX 3 Klein", installed: false, install_id: "flux3-klein" },
];

const pick = (name) => {
  fireEvent.mouseDown(screen.getByRole("combobox"));
  fireEvent.click(within(screen.getByRole("listbox")).getByText(name, { exact: false }));
};

let onSave;
let showMessage;
const draw = () =>
  render(
    <StillsModelPicker
      value="auto"
      profiles={PROFILES}
      onSave={onSave}
      reload={vi.fn()}
      showMessage={showMessage}
    />,
  );

beforeEach(() => {
  waiting = null;
  start.mockReset();
  onSave = vi.fn();
  showMessage = vi.fn();
});

describe("StillsModelPicker", () => {
  it("saves an installed model at once", () => {
    draw();
    pick("Ideogram 4");
    expect(onSave).toHaveBeenCalledWith("ideogram4");
    expect(start).not.toHaveBeenCalled();
  });

  it("saves a model the server does not mark (offline) at once", () => {
    draw();
    pick("Z-Image Turbo");
    expect(onSave).toHaveBeenCalledWith("zimage-turbo");
  });

  it("installs a missing model first and saves it once it is ready", () => {
    draw();
    pick("FLUX 3 Klein");
    expect(onSave).not.toHaveBeenCalled();
    expect(start).toHaveBeenCalledTimes(1);
    const [item, { then }] = start.mock.calls[0];
    expect(item).toEqual({ kind: "video", key: "flux3-klein", name: "FLUX 3 Klein", body: { model_id: "flux3-klein" } });
    then();
    expect(onSave).toHaveBeenCalledWith("flux3-klein");
  });

  it("keeps the old choice and says why when the install fails", () => {
    draw();
    pick("FLUX 3 Klein");
    const [, { failed }] = start.mock.calls[0];
    failed("Network Access is off");
    expect(onSave).not.toHaveBeenCalled();
    expect(showMessage).toHaveBeenCalledWith(expect.stringContaining("Network Access is off"), "error");
    failed(null);
    expect(showMessage.mock.calls[1][0]).toMatch(/not ready to render/);
  });

  it("shows the install's progress while it runs", () => {
    waiting = { key: "flux3-klein", name: "FLUX 3 Klein" };
    draw();
    expect(screen.getByRole("combobox")).toHaveTextContent("Installing FLUX 3 Klein… 42%");
    expect(screen.getByRole("combobox")).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByTestId("stills-install-progress")).toHaveTextContent("Installing FLUX 3 Klein… 42%");
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "42");
  });
});
