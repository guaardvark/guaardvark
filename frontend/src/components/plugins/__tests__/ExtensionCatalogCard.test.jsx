import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";

vi.mock("../../../api/extensionsService", () => ({
  getExtensionStatus: vi.fn(),
  installExtension: vi.fn(),
}));
vi.mock("../../../api/networkAccess", () => ({ offerNetworkAccess: vi.fn() }));

import { getExtensionStatus, installExtension } from "../../../api/extensionsService";
import { offerNetworkAccess } from "../../../api/networkAccess";
import ExtensionCatalogCard from "../ExtensionCatalogCard";

const base = {
  id: "mcbeak", name: "Mr. McBeak", description: "Hands-free voice.",
  state: "not_installed", download_gb: 2.6, checkout: "/home/me/mr-mcbeak",
  warnings: [], log: "/x/logs/extension_install.log",
};

describe("ExtensionCatalogCard", () => {
  beforeEach(() => { vi.useFakeTimers(); vi.clearAllMocks(); });

  it("offers Install with the download size while not installed", () => {
    render(<ExtensionCatalogCard extension={base} />);
    expect(screen.getByTestId("extension-mcbeak-install")).toBeEnabled();
    expect(screen.getByText(/2\.6 GB/)).toBeInTheDocument();
  });

  it("installs, follows the job, and ends asking for a restart", async () => {
    installExtension.mockResolvedValue({ data: { ...base, state: "installing", detail: "Downloading Mr. McBeak" } });
    getExtensionStatus.mockResolvedValue({ data: { ...base, state: "needs_restart",
      warnings: ["libportaudio2 is not installed"] } });
    const showMessage = vi.fn();
    render(<ExtensionCatalogCard extension={base} showMessage={showMessage} />);
    await act(async () => { fireEvent.click(screen.getByTestId("extension-mcbeak-install")); });
    expect(screen.getByText("Downloading Mr. McBeak")).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(2100); });
    expect(screen.getByText(/Restart Guaardvark to finish/)).toBeInTheDocument();
    expect(screen.getByText(/libportaudio2/)).toBeInTheDocument();
    expect(screen.queryByTestId("extension-mcbeak-install")).toBeNull();
    expect(showMessage).toHaveBeenCalledWith(expect.stringContaining("installed"), "success");
  });

  it("hands a Network Access refusal to the app-wide offer, with a retry", async () => {
    const err = Object.assign(new Error("Network Access is off"), { networkAccess: { needed: "internet" } });
    installExtension.mockRejectedValue(err);
    render(<ExtensionCatalogCard extension={base} />);
    await act(async () => { fireEvent.click(screen.getByTestId("extension-mcbeak-install")); });
    expect(offerNetworkAccess).toHaveBeenCalledWith(err, expect.any(Function));
  });

  it("shows the reason and Try again after a failure", () => {
    render(<ExtensionCatalogCard extension={{ ...base, state: "failed", error: "setup stopped (exit 3)" }} />);
    expect(screen.getByText(/setup stopped/)).toBeInTheDocument();
    expect(screen.getByTestId("extension-mcbeak-install")).toHaveTextContent("Try again");
  });
});
