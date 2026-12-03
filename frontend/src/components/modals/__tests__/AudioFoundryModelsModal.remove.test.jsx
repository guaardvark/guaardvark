import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import axios from "axios";
import AudioFoundryModelsModal from "../AudioFoundryModelsModal";
import { resetModelDownloads } from "../../../stores/useModelDownloadsStore";

vi.mock("axios");

const row = (over = {}) => ({
  id: "stable-audio-3-medium",
  name: "Stable Audio 3 Medium",
  description: "",
  group: "fx",
  size_gb: 10.4,
  installed: true,
  removable: true,
  missing_files: [],
  ...over,
});

const plan = (environment) => ({
  success: true,
  id: "stable-audio-3-medium",
  name: "Stable Audio 3 Medium",
  removable: true,
  busy: null,
  paths: [{ path: "data/models/stable-audio-3-medium/checkpoints/model.safetensors", bytes: 9_800_000_000 }],
  bytes: environment ? 31_800_000_000 : 9_800_000_000,
  environment: {
    path: "plugins/audio_foundry/venv-sa3",
    bytes: 22_000_000_000,
    offered: true,
    shared_with: [],
    included: environment,
  },
});

let models;
let busy;

beforeEach(() => {
  resetModelDownloads();
  models = [row(), row({ id: "stable-audio-open", name: "Stable Audio Open 1.0", installed: false })];
  busy = null;
  axios.get.mockReset();
  axios.delete.mockReset();
  axios.get.mockImplementation(async (url, cfg) => {
    if (url === "/api/audio-foundry/models")
      return { data: { success: true, models, plugin: { running: false }, defaults: {} } };
    if (url === "/api/audio-foundry/models/download-status") return { data: { success: true, is_downloading: false } };
    if (url === "/api/audio-foundry/models/stable-audio-3-medium/removal") {
      const env = cfg?.params?.environment === "1";
      return { data: { ...plan(env), busy } };
    }
    throw new Error(`no answer for ${url}`);
  });
  axios.delete.mockResolvedValue({ data: { success: true, bytes: 31_800_000_000, installed: false } });
});

afterEach(() => resetModelDownloads());

const openRemove = async () => {
  render(<AudioFoundryModelsModal open onClose={vi.fn()} showMessage={vi.fn()} />);
  // Only the installed row offers Remove.
  const buttons = await screen.findAllByRole("button", { name: "Remove" });
  expect(buttons).toHaveLength(1);
  fireEvent.click(buttons[0]);
  return screen.findByText("Remove Stable Audio 3 Medium?");
};

describe("AudioFoundryModelsModal Remove", () => {
  it("lists the server's plan and deletes with the same environment choice", async () => {
    await openRemove();
    expect(await screen.findByText(/checkpoints\/model\.safetensors \(9\.8 GB\)/)).toBeInTheDocument();
    expect(screen.getByText("9.8 GB")).toBeInTheDocument();

    fireEvent.click(screen.getByText(/Also delete its Python environment plugins\/audio_foundry\/venv-sa3 \(22\.0 GB\)/));
    expect(await screen.findByText("31.8 GB")).toBeInTheDocument();

    const dialog = screen.getByText("Remove Stable Audio 3 Medium?").closest("[role=dialog]");
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Remove" }));
    });
    expect(axios.delete).toHaveBeenCalledWith("/api/audio-foundry/models/stable-audio-3-medium", {
      params: { environment: "1" },
    });
  });

  it("shows why a busy model cannot go and does not delete", async () => {
    busy = "Stable Audio 3 Medium is loaded in the Audio Foundry.";
    await openRemove();
    expect(await screen.findByText(busy)).toBeInTheDocument();
    const dialog = screen.getByText("Remove Stable Audio 3 Medium?").closest("[role=dialog]");
    expect(within(dialog).getByRole("button", { name: "Remove" })).toBeDisabled();
    expect(axios.delete).not.toHaveBeenCalled();
  });
});
