import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const api = { check: vi.fn(), status: vi.fn(), install: vi.fn() };
const showMessage = vi.fn();

vi.mock("../../../api/pluginsService", async () => {
  const actual = await vi.importActual("../../../api/pluginsService");
  return {
    ...actual,
    checkComfyUpdate: (...args) => api.check(...args),
    getComfyUpdateStatus: (...args) => api.status(...args),
    installComfy: (...args) => api.install(...args),
  };
});
vi.mock("../../common/SnackbarProvider", () => ({ useSnackbar: () => ({ showMessage }) }));

import { ComfyInstallOffer } from "../ComfyUpdate";
import {
  COMFY_NOT_INSTALLED_CODE,
  comfyNotInstalledOf,
  offerComfyInstall,
  withComfyInstallOffer,
} from "../../../api/pluginsService";
import { NETWORK_ACCESS_BLOCKED_EVENT } from "../../../api/networkAccess";

const SENTENCE = "ComfyUI is not installed yet. Install it with the Install button on the ComfyUI card (Plugins page).";
const IDLE = { state: "idle", phase: null, phase_label: null, percent: 0, log_tail: [] };
const freshCheck = {
  installed: null, target: "0.47.0", installable: true, available: false, busy: null, disk_free_gb: 80.2,
  previous: null, needs_repair: null, external: false, download: "Downloads ComfyUI 0.47.0 from GitHub",
};

// The three bodies the backend answers with.
const standard = { success: false, error: { code: COMFY_NOT_INSTALLED_CODE, message: SENTENCE } };
const flat = { error: SENTENCE, error_code: COMFY_NOT_INSTALLED_CODE, installable: true };
const withFailure = {
  success: false,
  error: { code: "BAD_REQUEST", message: SENTENCE, details: { failure: { kind: "comfyui_down", code: COMFY_NOT_INSTALLED_CODE, installable: false } } },
};

const mount = () => render(<MemoryRouter><ComfyInstallOffer /></MemoryRouter>);

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  showMessage.mockReset();
  api.status.mockResolvedValue(IDLE);
});

describe("comfyNotInstalledOf", () => {
  it("reads the refusal out of every body the backend sends it in", () => {
    const thrown = Object.assign(new Error(SENTENCE), { status: 409, data: standard });
    expect(comfyNotInstalledOf(thrown)).toEqual({ message: SENTENCE, installable: true });
    expect(comfyNotInstalledOf(standard)).toEqual({ message: SENTENCE, installable: true });
    expect(comfyNotInstalledOf({ response: { status: 409, data: flat } })).toEqual({ message: SENTENCE, installable: true });
    expect(comfyNotInstalledOf(withFailure)).toEqual({ message: SENTENCE, installable: false });
    // The schedule routes: the standard body with installable under error.details.
    const scheduled = { success: false, error: { code: COMFY_NOT_INSTALLED_CODE, message: SENTENCE, details: { installable: false } } };
    expect(comfyNotInstalledOf(scheduled)).toEqual({ message: SENTENCE, installable: false });
  });

  it("is null for any other refusal", () => {
    expect(comfyNotInstalledOf({ success: false, error: { code: "MODEL_NOT_INSTALLED", message: "x" } })).toBeNull();
    expect(comfyNotInstalledOf(new Error("offline"))).toBeNull();
    expect(comfyNotInstalledOf(null)).toBeNull();
    expect(offerComfyInstall(new Error("offline"), vi.fn())).toBe(false);
  });
});

describe("ComfyInstallOffer", () => {
  it("fetches nothing until a request is refused", () => {
    mount();
    expect(api.check).not.toHaveBeenCalled();
    expect(api.status).not.toHaveBeenCalled();
    expect(screen.queryByTestId("comfyui-install-offer")).toBeNull();
  });

  it("installs ComfyUI where the person pressed and sends the request again when it is running", async () => {
    api.check.mockResolvedValue(freshCheck);
    api.install.mockResolvedValue({ state: "running", kind: "install", to: "0.47.0", percent: 5, phase_label: "Downloading the new ComfyUI", log_tail: [] });
    const retry = vi.fn();
    mount();

    let offered;
    act(() => { offered = offerComfyInstall(standard, retry); });
    expect(offered).toBe(true);

    const button = await screen.findByRole("button", { name: "Install ComfyUI 0.47.0" });
    expect(retry).not.toHaveBeenCalled();
    api.status.mockResolvedValue({ state: "succeeded", kind: "install", to: "0.47.0", percent: 100, log_tail: [] });
    fireEvent.click(button);

    await waitFor(() => expect(api.install).toHaveBeenCalledTimes(1));
    expect(await screen.findByTestId("comfyui-install-offer-progress")).toBeTruthy();
    await waitFor(() => expect(retry).toHaveBeenCalledTimes(1), { timeout: 4000 });
    expect(screen.queryByTestId("comfyui-install-offer")).toBeNull();
  });

  it("does not send the request again when the install fails, and says what happened", async () => {
    api.check.mockResolvedValue(freshCheck);
    api.install.mockResolvedValue({ state: "running", kind: "install", to: "0.47.0", percent: 5, log_tail: [] });
    const retry = vi.fn();
    mount();
    act(() => { offerComfyInstall(flat, retry); });

    const button = await screen.findByRole("button", { name: "Install ComfyUI 0.47.0" });
    api.status.mockResolvedValue({ state: "failed", kind: "install", message: "git clone failed: no route to host", log_tail: ["fatal"] });
    fireEvent.click(button);

    expect(await screen.findByText("git clone failed: no route to host", {}, { timeout: 4000 })).toBeTruthy();
    expect(retry).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Open Plugins" })).toBeTruthy();
  });

  it("sends the person to the ComfyUI card when Install would be refused", async () => {
    api.check.mockResolvedValue({ ...freshCheck, installable: false, previous: "0.46.0" });
    mount();
    act(() => { offerComfyInstall({ ...flat, error: "ComfyUI is not in place on this machine.", installable: false }, vi.fn()); });

    expect(await screen.findByText("ComfyUI is not in place on this machine.")).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Open Plugins" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Install ComfyUI/ })).toBeNull();
    expect(api.install).not.toHaveBeenCalled();
  });

  it("says why when what the install needs cannot be read, and asks again on request", async () => {
    api.check.mockRejectedValueOnce(new Error("The backend did not answer (HTTP 500)."));
    mount();
    act(() => { offerComfyInstall(standard, vi.fn()); });

    expect(await screen.findByTestId("comfyui-install-offer-check-failed")).toBeTruthy();
    expect(screen.getByText(/The backend did not answer \(HTTP 500\)\./)).toBeTruthy();
    expect(screen.queryByText("Checking what the install needs…")).toBeNull();

    api.check.mockResolvedValue(freshCheck);
    fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    expect(await screen.findByRole("button", { name: "Install ComfyUI 0.47.0" })).toBeTruthy();
    expect(screen.queryByTestId("comfyui-install-offer-check-failed")).toBeNull();
  });

  it("hands an Install that Network Access refused to the Network Access offer, with the Install as its retry", async () => {
    api.check.mockResolvedValue(freshCheck);
    const block = { error: "Network Access is off, so ComfyUI cannot be downloaded.", code: "network_access_off", needed: "internet", mode: "off" };
    api.install.mockRejectedValueOnce(Object.assign(new Error(block.error), { status: 409, data: block }));
    const blocked = vi.fn();
    window.addEventListener(NETWORK_ACCESS_BLOCKED_EVENT, blocked);
    mount();
    act(() => { offerComfyInstall(standard, vi.fn()); });

    fireEvent.click(await screen.findByRole("button", { name: "Install ComfyUI 0.47.0" }));
    await waitFor(() => expect(blocked).toHaveBeenCalledTimes(1));
    window.removeEventListener(NETWORK_ACCESS_BLOCKED_EVENT, blocked);
    const { detail } = blocked.mock.calls[0][0];
    expect(detail.offered).toBe(true);
    expect(detail.block.needed).toBe("internet");
    expect(showMessage).not.toHaveBeenCalled();

    // The notice's button, after Network Access is turned on: the Install is pressed again.
    api.install.mockResolvedValue({ state: "running", kind: "install", to: "0.47.0", percent: 5, log_tail: [] });
    await act(async () => { await detail.retry(); });
    expect(api.install).toHaveBeenCalledTimes(2);
    expect(await screen.findByTestId("comfyui-install-offer-progress")).toBeTruthy();
  });

  it("answers every request that was refused while the offer is open with the one install", async () => {
    api.check.mockResolvedValue(freshCheck);
    api.install.mockResolvedValue({ state: "running", kind: "install", to: "0.47.0", percent: 5, log_tail: [] });
    const first = vi.fn();
    const second = vi.fn();
    mount();
    act(() => { offerComfyInstall(standard, first); });
    const button = await screen.findByRole("button", { name: "Install ComfyUI 0.47.0" });
    let offered;
    act(() => { offered = offerComfyInstall(flat, second); });
    expect(offered).toBe(true);
    expect(screen.getAllByTestId("comfyui-install-offer")).toHaveLength(1);

    api.status.mockResolvedValue({ state: "succeeded", kind: "install", to: "0.47.0", percent: 100, log_tail: [] });
    fireEvent.click(button);
    await waitFor(() => expect(first).toHaveBeenCalledTimes(1), { timeout: 4000 });
    expect(second).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("comfyui-install-offer")).toBeNull();
  });

  it("tells each caller when the offer is closed without an install", async () => {
    api.check.mockResolvedValue(freshCheck);
    const retry = vi.fn();
    const dismissed = vi.fn();
    const send = vi.fn().mockRejectedValue(Object.assign(new Error(SENTENCE), { status: 409, data: standard }));
    mount();
    let saved;
    await act(async () => {
      offerComfyInstall(standard, retry, { onDismiss: dismissed });
      saved = withComfyInstallOffer(send);
      saved.catch(() => {});
    });
    await screen.findByRole("button", { name: "Install ComfyUI 0.47.0" });
    fireEvent.click(screen.getByRole("button", { name: "Close" }));

    await expect(saved).rejects.toThrow(SENTENCE);
    expect(dismissed).toHaveBeenCalledTimes(1);
    expect(retry).not.toHaveBeenCalled();
    expect(send).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("comfyui-install-offer")).toBeNull();
  });
});

describe("withComfyInstallOffer", () => {
  it("passes any other refusal through without an offer", async () => {
    mount();
    await expect(withComfyInstallOffer(() => Promise.reject(new Error("offline")))).rejects.toThrow("offline");
    expect(screen.queryByTestId("comfyui-install-offer")).toBeNull();
  });

  it("resolves with the answer of the request sent again after the install", async () => {
    api.check.mockResolvedValue(freshCheck);
    api.install.mockResolvedValue({ state: "running", kind: "install", to: "0.47.0", percent: 5, log_tail: [] });
    const send = vi.fn()
      .mockRejectedValueOnce(Object.assign(new Error(SENTENCE), { status: 409, data: standard }))
      .mockResolvedValue({ task_id: 7 });
    mount();
    let saved;
    await act(async () => { saved = withComfyInstallOffer(send); });
    const button = await screen.findByRole("button", { name: "Install ComfyUI 0.47.0" });
    api.status.mockResolvedValue({ state: "succeeded", kind: "install", to: "0.47.0", percent: 100, log_tail: [] });
    fireEvent.click(button);
    await expect(saved).resolves.toEqual({ task_id: 7 });
    expect(send).toHaveBeenCalledTimes(2);
  });
});

// The refusal as each service's own request code hands it on: fetch through
// handleResponse, fetch read by hand, and axios. Only the network is stubbed.
describe("a refused request opens the offer from the service that sent it", () => {
  const json = (status, body) =>
    new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  const fetchAnswering = (...responses) => {
    const fetchMock = vi.fn();
    responses.forEach((response) => fetchMock.mockResolvedValueOnce(response));
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
  };
  const closeOffer = async () => {
    await screen.findByTestId("comfyui-install-offer");
    fireEvent.click(await screen.findByRole("button", { name: "Close" }));
  };

  beforeEach(() => {
    api.check.mockResolvedValue(freshCheck);
  });

  it("a scheduled job: the Schedule press is answered with the install, and the job is saved after it", async () => {
    const { createScheduledBatch, WHEN } = await import("../../../api/nightShiftService");
    const refused = { success: false, error: { code: COMFY_NOT_INSTALLED_CODE, message: SENTENCE, details: { installable: true } } };
    const fetchMock = fetchAnswering(json(409, refused), json(200, { success: true, data: { task_id: 7, when: "night_shift" } }));
    api.install.mockResolvedValue({ state: "running", kind: "install", to: "0.47.0", percent: 5, log_tail: [] });
    mount();
    let saved;
    await act(async () => {
      saved = createScheduledBatch({ type: "music_video", request: {}, path: { mv_id: 3 } }, { when: WHEN.NIGHT_SHIFT });
    });
    const button = await screen.findByRole("button", { name: "Install ComfyUI 0.47.0" });
    api.status.mockResolvedValue({ state: "succeeded", kind: "install", to: "0.47.0", percent: 100, log_tail: [] });
    fireEvent.click(button);
    await expect(saved).resolves.toMatchObject({ task_id: 7 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toMatchObject({ type: "music_video", when: "night_shift" });
    vi.unstubAllGlobals();
  });

  it("the Media page's Regenerate: the failure record carries the code", async () => {
    const { regenerateMedia } = await import("../../../api/mediaRecipeService");
    fetchAnswering(json(409, {
      success: false, error: SENTENCE,
      failure: { kind: "comfyui_down", label: "ComfyUI not installed", message: SENTENCE, code: COMFY_NOT_INSTALLED_CODE, installable: true },
    }));
    mount();
    let again;
    await act(async () => {
      again = regenerateMedia({ document_id: 3 });
      again.catch(() => {});
    });
    await closeOffer();
    await expect(again).rejects.toThrow(SENTENCE);
    vi.unstubAllGlobals();
  });

  it("Film Crew and Cast sheets: the flat body an axios request is refused with", async () => {
    const axios = (await import("axios")).default;
    const { createProduction, generateSamples } = await import("../../../api/productionService");
    const refusal = Object.assign(new Error("Request failed with status code 409"), {
      response: { status: 409, data: { error: SENTENCE, error_code: COMFY_NOT_INSTALLED_CODE, error_kind: "comfyui_down", installable: true, missing: "comfyui" } },
    });
    const post = vi.spyOn(axios, "post").mockRejectedValue(refusal);
    mount();
    let made;
    await act(async () => {
      made = createProduction({ name: "Night market", script_text: "INT. MARKET." });
      made.catch(() => {});
    });
    await closeOffer();
    await expect(made).rejects.toBe(refusal);
    let sheet;
    await act(async () => {
      sheet = generateSamples(4, {});
      sheet.catch(() => {});
    });
    await closeOffer();
    await expect(sheet).rejects.toBe(refusal);
    post.mockRestore();
  });
});
