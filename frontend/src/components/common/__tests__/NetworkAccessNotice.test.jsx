import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import NetworkAccessNotice, { NetworkAccessAlert } from "../NetworkAccessNotice";
import {
  announceNetworkAccessBlocked,
  NETWORK_ACCESS_CHANGED_EVENT,
  networkAccessBlockOf,
  offerNetworkAccess,
} from "../../../api/networkAccess";
import { updateNetworkAccess } from "../../../api/settingsService";
import { translate } from "../../../i18n";

vi.mock("../../../api/settingsService", async (importOriginal) => ({
  ...(await importOriginal()),
  updateNetworkAccess: vi.fn(),
}));

const REFUSAL = {
  error: "Network Access is off, so Guaardvark cannot reach huggingface.co to install this model. Set Network Access to Internet in Settings to allow it.",
  code: "network_access_off",
  needed: "internet",
  purpose: "model-install",
  mode: "off",
  host: "huggingface.co",
};

const renderNotice = () =>
  render(
    <MemoryRouter>
      <NetworkAccessNotice />
    </MemoryRouter>,
  );

describe("NetworkAccessNotice", () => {
  beforeEach(() => {
    updateNetworkAccess.mockReset();
  });

  it("shows the server's sentence, turns Network Access on to the mode needed, then retries", async () => {
    updateNetworkAccess.mockResolvedValue({ mode: "internet" });
    const retry = vi.fn(async () => {});
    const changed = vi.fn();
    window.addEventListener(NETWORK_ACCESS_CHANGED_EVENT, changed);
    renderNotice();

    act(() => {
      offerNetworkAccess({ data: REFUSAL }, retry);
    });
    expect(await screen.findByText(REFUSAL.error)).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("network-access-turn-on"));
    await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
    expect(updateNetworkAccess).toHaveBeenCalledWith({ mode: "internet" });
    expect(changed).toHaveBeenCalled();
    expect(
      await screen.findByText(translate("layoutCommon.networkAccess.doneRetried", {
        mode: translate("layoutCommon.networkAccess.modes.internet"),
      })),
    ).toBeInTheDocument();
    window.removeEventListener(NETWORK_ACCESS_CHANGED_EVENT, changed);
  });

  it("says where it can be changed when this device may not change it", async () => {
    const refused = Object.assign(new Error("refused"), {
      status: 403,
      data: { code: "network_control_key_required", machine: "studio" },
    });
    updateNetworkAccess.mockRejectedValue(refused);
    const retry = vi.fn();
    renderNotice();

    act(() => {
      offerNetworkAccess({ data: { ...REFUSAL, needed: "local", host: "192.168.1.20" } }, retry);
    });
    fireEvent.click(await screen.findByTestId("network-access-turn-on"));
    expect(
      await screen.findByText(translate("layoutCommon.networkAccess.changeElsewhere", { machine: "studio" })),
    ).toBeInTheDocument();
    expect(updateNetworkAccess).toHaveBeenCalledWith({ mode: "local" });
    expect(retry).not.toHaveBeenCalled();
  });

  it("shows a refusal no page asked about once, after a moment", async () => {
    renderNotice();
    const block = networkAccessBlockOf(REFUSAL);
    act(() => announceNetworkAccessBlocked(block));
    expect(await screen.findByText(REFUSAL.error, {}, { timeout: 2000 })).toBeInTheDocument();
  });

  it("stays quiet while the page shows the refusal inline", async () => {
    const block = networkAccessBlockOf(REFUSAL);
    render(
      <MemoryRouter>
        <NetworkAccessNotice />
        <NetworkAccessAlert block={block} />
      </MemoryRouter>,
    );
    act(() => announceNetworkAccessBlocked(block));
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(screen.getAllByText(REFUSAL.error)).toHaveLength(1);
    expect(screen.getByTestId("network-access-alert")).toBeInTheDocument();
  });
});
