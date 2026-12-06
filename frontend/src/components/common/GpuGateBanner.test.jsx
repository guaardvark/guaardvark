import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import GpuGateBanner from "./GpuGateBanner";
import { resetHardwareProfileCache } from "../../hooks/useNoGpu";

const profile = (vendor) => ({ ok: true, json: async () => ({ gpu: { vendor } }) });

describe("GpuGateBanner on a machine without a GPU", () => {
  beforeEach(() => {
    resetHardwareProfileCache();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("says the feature needs a GPU and what works without one", async () => {
    const fetchMock = vi.fn().mockResolvedValue(profile("none"));
    vi.stubGlobal("fetch", fetchMock);
    render(<GpuGateBanner needsGpu="video" />);
    expect(await screen.findByText(/video generation needs one/)).toBeTruthy();
    expect(screen.getByText(/Chat, document search, voice/)).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith(expect.stringMatching(/\/node\/hardware-profile$/));
  });

  it("stays quiet on a GPU machine with nothing rendering", async () => {
    const fetchMock = vi.fn().mockResolvedValue(profile("nvidia"));
    vi.stubGlobal("fetch", fetchMock);
    const { container } = render(<GpuGateBanner needsGpu="video" />);
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    await Promise.resolve();
    expect(container.textContent).toBe("");
  });

  it("claims nothing when the hardware profile is missing", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: false, json: async () => ({}) });
    vi.stubGlobal("fetch", fetchMock);
    const { container } = render(<GpuGateBanner needsGpu="images" />);
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    await Promise.resolve();
    expect(container.textContent).toBe("");
  });

  it("keeps the busy notice where no feature is named", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(profile("none")));
    render(<GpuGateBanner gpuBusy blockReason="A video is rendering" queueMode />);
    expect(await screen.findByText(/A video is rendering/)).toBeTruthy();
  });
});
