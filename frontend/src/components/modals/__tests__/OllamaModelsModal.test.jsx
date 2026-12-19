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

const CHECKED = (models, errors = []) => ({
  success: true,
  data: { checked_at: "2026-12-18T09:30:00-05:00", models, errors },
});
const checked = (name, update) => ({
  name, tag: name.split(":")[1], catalog_digest: null, latest_digest: "sha256:" + "e".repeat(64),
  installed_digest: "sha256:" + "0".repeat(64), update_available: update, size_bytes: 1,
});

let list;
let checkAnswer;
beforeEach(() => {
  resetModelDownloads();
  list = LIST;
  checkAnswer = CHECKED([]);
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
    if (url === "/api/ollama-models/check-updates") return { data: checkAnswer };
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
  it("lists the picks by group with size, memory need and license", async () => {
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
    expect(screen.getByText("Checked against the Ollama library on 2026-11-29.")).toBeInTheDocument();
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
    // A Hugging Face name is not looked up, and the field says so.
    expect(screen.getByText(/hf.co\/unsloth\/Qwen3-8B-GGUF:Q4_K_M is a Hugging Face name, so it is not looked up first/)).toBeInTheDocument();
    expect(axios.get).not.toHaveBeenCalledWith("/api/ollama-models/lookup", expect.anything());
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
      fireEvent.click(screen.getByRole("button", { name: "Search" }));
    });
    expect(screen.getByText("Only links to ollama.com or huggingface.co are accepted.")).toBeInTheDocument();
    expect(axios.post).not.toHaveBeenCalledWith("/api/ollama-models/pull", expect.anything());
    expect(axios.get).not.toHaveBeenCalledWith("/api/ollama-models/lookup", expect.anything());
  });

  it("looks an Ollama name up before offering Install", async () => {
    axios.post.mockImplementation(async (url, body) => {
      if (url === "/api/ollama-models/normalize") return { data: { success: true, data: { model: "qwen3.5:latest" } } };
      if (url === "/api/ollama-models/pull") return { data: { success: true, data: { model: body.model } } };
      return { data: { success: false } };
    });
    axios.get.mockImplementation(async (url) => {
      if (url === "/api/ollama-models") return { data: list };
      if (url === "/api/ollama-models/lookup") {
        return {
          data: {
            success: true,
            data: {
              name: "qwen3.5", ref: "qwen3.5:latest", exists: true, requested_tag: null, description: "", capabilities: [],
              license: null, tags: [{ tag: "9b", name: "qwen3.5:9b", size_gb: 6.6, need_gb: 6.9, fit: "gpu", main: true }],
              fits: { "9b": "fits" }, suggested_tag: "9b", install_tag: "9b", install_tag_exists: true, machine: {},
            },
          },
        };
      }
      return { data: IDLE };
    });
    await openModal();
    const field = screen.getByTestId("ollama-custom-model");
    fireEvent.change(field, { target: { value: "qwen3.5" } });
    await act(async () => {
      fireEvent.keyDown(field, { key: "Enter" });
    });
    expect(axios.get).toHaveBeenCalledWith("/api/ollama-models/lookup", { params: { ref: "qwen3.5" } });
    const lookup = screen.getByRole("dialog", { name: "Find a model on Ollama" });
    await act(async () => {
      fireEvent.click(within(lookup).getByRole("button", { name: "Install qwen3.5:9b" }));
    });
    expect(axios.post).toHaveBeenLastCalledWith("/api/ollama-models/pull", { model: "qwen3.5:9b", update: false });
  });

  it("checks for updates only when asked and says what it found", async () => {
    await openModal();
    expect(axios.post).not.toHaveBeenCalledWith("/api/ollama-models/check-updates");
    checkAnswer = CHECKED([checked("qwen3.5:9b", true), checked("gemma4:12b", true), checked("someone/custom:latest", true), checked("qwen3.5:4b", false)]);
    const gets = axios.get.mock.calls.filter(([url]) => url === "/api/ollama-models").length;
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Check for updates" }));
    });
    expect(axios.post).toHaveBeenCalledWith("/api/ollama-models/check-updates");
    expect(screen.getByText("3 updates found")).toBeInTheDocument();
    // The list is read again so the rows show the new Update buttons and date.
    expect(axios.get.mock.calls.filter(([url]) => url === "/api/ollama-models").length).toBe(gets + 1);

    checkAnswer = CHECKED([checked("qwen3.5:4b", false)]);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Check for updates" }));
    });
    expect(screen.getByText("Everything is up to date")).toBeInTheDocument();

    checkAnswer = CHECKED([], [{ name: "qwen3.5:4b", error: "No answer within 10 seconds." }]);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Check for updates" }));
    });
    expect(screen.getByText("Could not reach Ollama: No answer within 10 seconds.")).toBeInTheDocument();
  });

  it("offers Network Access when the check is refused", async () => {
    await openModal();
    const refused = new Error("409");
    refused.response = {
      status: 409,
      data: { error: "Network Access is off.", code: "network_access_off", needed: "internet", purpose: "model-lookup", mode: "off", host: "registry.ollama.ai" },
    };
    axios.post.mockImplementationOnce(async () => {
      throw refused;
    });
    const offered = vi.fn();
    window.addEventListener("guaardvark:network-access-blocked", offered);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Check for updates" }));
    });
    window.removeEventListener("guaardvark:network-access-blocked", offered);
    expect(offered).toHaveBeenCalledTimes(1);
    const { detail } = offered.mock.calls[0][0];
    expect(detail.offered).toBe(true);
    expect(detail.block.purpose).toBe("model-lookup");
    expect(typeof detail.retry).toBe("function");
    expect(screen.queryByText(/Could not reach Ollama/)).toBeNull();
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
