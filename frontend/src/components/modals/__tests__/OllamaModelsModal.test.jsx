import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";

vi.mock("axios", () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));

import axios from "axios";
import OllamaModelsModal from "../OllamaModelsModal";
import { resetModelDownloads, useModelDownloadsStore } from "../../../stores/useModelDownloadsStore";

// A 16 GB card with 62 GB of RAM: a 9 GB model fits on the card, a 20 GB one
// splits into RAM, a 200 GB one fits nowhere.
const row = (over) => ({
  group: "chat", good_at: "", parameter_size: "4.2B", quantization: "Q4_K_M", context_length: 262144,
  capabilities: [], license: "Apache-2.0", size_gb: 3.3, need_gb: 3.4, fit: "gpu", fits_vram: true,
  fits_ram: true, installed: false, installed_name: null, update_available: false, needs_newer_ollama: false,
  in_use: null, catalog: true, ...over,
});

const LIST = {
  success: true,
  data: {
    models: [
      row({ name: "qwen3.5:4b", installed: true, installed_name: "qwen3.5:4b", in_use: "chat" }),
      row({ name: "qwen3.5:9b", installed: true, installed_name: "qwen3.5:9b", update_available: true, size_gb: 6.6 }),
      row({ name: "gemma4:12b", size_gb: 8.0, need_gb: 9.4 }),
      row({ name: "qwen3.8:27b", size_gb: 17.7, need_gb: 18.9, fit: "split", fits_vram: false }),
      row({ name: "mimo-v2.6:9b", group: "coding", requires_ollama: "0.50.0", needs_newer_ollama: true }),
      row({ name: "nomic-embed-text:latest", group: "embedding", size_gb: 0.3, need_gb: 0.3 }),
    ],
    installed_other: [
      { name: "someone/custom:latest", group: "chat", size_gb: 2.0, installed: true, installed_name: "someone/custom:latest", in_use: null, catalog: false },
    ],
    machine: { total_ram_gb: 62, ram_floor_gb: 6.2, total_vram_mb: 16376, gpu_reserve_mb: 2048, wsl: false },
    ollama: { online: true, version: "0.40.17" },
    catalog_refreshed_at: "2026-11-29",
  },
};

const IDLE = { success: true, data: { is_downloading: false, status: "idle" } };

let list;
beforeEach(() => {
  resetModelDownloads();
  list = LIST;
  axios.get.mockReset();
  axios.post.mockReset();
  axios.get.mockImplementation(async (url) => ({ data: url === "/api/ollama-models" ? list : IDLE }));
  axios.post.mockImplementation(async (url, body) => {
    if (url === "/api/ollama-models/normalize") {
      if (String(body.model).startsWith("https://evil")) {
        const err = new Error("400");
        err.response = { status: 400, data: { success: false, error: { message: "Only links to ollama.com or huggingface.co are accepted." } } };
        throw err;
      }
      return { data: { success: true, data: { model: "hf.co/unsloth/Qwen3-8B-GGUF:Q4_K_M" } } };
    }
    if (url === "/api/ollama-models/pull") return { data: { success: true, data: { model: body.model } } };
    if (url === "/api/ollama-models/delete") return { data: { success: true, data: { model: body.model } } };
    return { data: { success: false } };
  });
});

afterEach(() => resetModelDownloads());

const openModal = async (props = {}) => {
  render(<OllamaModelsModal open onClose={() => {}} showMessage={() => {}} {...props} />);
  await act(async () => {});
};

const rowOf = (name) => screen.getByText(name).closest("li");

describe("Manage Chat Models", () => {
  it("lists the picks by group with size, memory need and licence", async () => {
    await openModal();
    expect(screen.getByText("Chat")).toBeInTheDocument();
    expect(screen.getByText("Coding")).toBeInTheDocument();
    expect(screen.getByText("Document search (embeddings)")).toBeInTheDocument();
    expect(screen.getByText("Also installed")).toBeInTheDocument();
    const gemma = within(rowOf("gemma4:12b"));
    expect(gemma.getByText("8 GB")).toBeInTheDocument();
    expect(gemma.getByText("Needs 9.4 GB")).toBeInTheDocument();
    expect(gemma.getByText("256K context")).toBeInTheDocument();
    expect(gemma.getByText("Apache-2.0")).toBeInTheDocument();
    expect(screen.getByText(/Needs Ollama 0.50.0 or newer; this machine has 0.40.17/)).toBeInTheDocument();
    expect(screen.getByText(/checked against the Ollama library on 2026-11-29/)).toBeInTheDocument();
  });

  it("installs a model that fits the card at once", async () => {
    await openModal();
    await act(async () => {
      fireEvent.click(within(rowOf("gemma4:12b")).getByRole("button", { name: "Install" }));
    });
    expect(axios.post).toHaveBeenCalledWith("/api/ollama-models/pull", { model: "gemma4:12b", update: false });
    const status = useModelDownloadsStore.getState().statuses.ollama;
    expect(status.is_downloading).toBe(true);
    expect(status.current_model).toBe("gemma4:12b");
  });

  it("asks before installing a model bigger than the card", async () => {
    await openModal();
    fireEvent.click(within(rowOf("qwen3.8:27b")).getByRole("button", { name: "Install" }));
    expect(screen.getByText("qwen3.8:27b is bigger than this graphics card")).toBeInTheDocument();
    expect(axios.post).not.toHaveBeenCalled();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Install anyway" }));
    });
    expect(axios.post).toHaveBeenCalledWith("/api/ollama-models/pull", { model: "qwen3.8:27b", update: false });
  });

  it("offers Update for a stale build and keeps Delete off the model in use", async () => {
    await openModal();
    const stale = within(rowOf("qwen3.5:9b"));
    await act(async () => {
      fireEvent.click(stale.getByRole("button", { name: "Update" }));
    });
    expect(axios.post).toHaveBeenCalledWith("/api/ollama-models/pull", { model: "qwen3.5:9b", update: true });
    expect(within(rowOf("qwen3.5:4b")).getByRole("button", { name: "Delete" })).toBeDisabled();
    expect(within(rowOf("qwen3.5:4b")).getByText("Chat model")).toBeInTheDocument();
  });

  it("deletes only after the confirmation", async () => {
    const changed = vi.fn();
    await openModal({ onModelsChanged: changed });
    fireEvent.click(within(rowOf("someone/custom:latest")).getByRole("button", { name: "Delete" }));
    expect(screen.getByText("Delete someone/custom:latest?")).toBeInTheDocument();
    expect(axios.post).not.toHaveBeenCalled();
    const dialog = screen.getByRole("dialog", { name: /Delete someone\/custom:latest\?/ });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    });
    expect(axios.post).toHaveBeenCalledWith("/api/ollama-models/delete", { model: "someone/custom:latest" });
    expect(changed).toHaveBeenCalled();
  });

  it("checks a pasted link before offering Install", async () => {
    await openModal();
    const field = screen.getByTestId("ollama-custom-model");
    fireEvent.change(field, { target: { value: "https://huggingface.co/unsloth/Qwen3-8B-GGUF/blob/main/Qwen3-8B-Q4_K_M.gguf" } });
    await act(async () => {
      fireEvent.keyDown(field, { key: "Enter" });
    });
    expect(axios.post).toHaveBeenCalledWith("/api/ollama-models/normalize", {
      model: "https://huggingface.co/unsloth/Qwen3-8B-GGUF/blob/main/Qwen3-8B-Q4_K_M.gguf",
    });
    expect(screen.getByText("Install will download hf.co/unsloth/Qwen3-8B-GGUF:Q4_K_M through Ollama.")).toBeInTheDocument();
    const box = field.closest("div.MuiBox-root");
    await act(async () => {
      fireEvent.click(within(box).getByRole("button", { name: "Install" }));
    });
    expect(axios.post).toHaveBeenLastCalledWith("/api/ollama-models/pull", {
      model: "hf.co/unsloth/Qwen3-8B-GGUF:Q4_K_M", update: false,
    });
  });

  it("shows why a link was refused and installs nothing", async () => {
    await openModal();
    const field = screen.getByTestId("ollama-custom-model");
    fireEvent.change(field, { target: { value: "https://evil.example/model" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Check" }));
    });
    expect(screen.getByText("Only links to ollama.com or huggingface.co are accepted.")).toBeInTheDocument();
    expect(axios.post).not.toHaveBeenCalledWith("/api/ollama-models/pull", expect.anything());
  });

  it("says Ollama is off and offers no Install it cannot check", async () => {
    list = { ...LIST, data: { ...LIST.data, ollama: { online: false, version: null } } };
    await openModal();
    expect(screen.getByText(/Ollama is not answering, so this list cannot show what is installed/)).toBeInTheDocument();
    const gemma = within(rowOf("gemma4:12b"));
    expect(gemma.getByText("Can't check")).toBeInTheDocument();
    expect(gemma.queryByRole("button", { name: "Install" })).toBeNull();
  });
});
