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
import { COMFY_NOT_INSTALLED_CODE, comfyNotInstalledOf, offerComfyInstall } from "../../../api/pluginsService";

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
});
