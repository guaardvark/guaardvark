import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";

vi.mock("axios", () => ({ default: { get: vi.fn(), post: vi.fn() } }));

import axios from "axios";
import OllamaLookupDialog from "../OllamaLookupDialog";

// Shapes as /api/ollama-models/lookup and /search answer them (see
// backend/services/ollama_lookup.py), trimmed to a few tags.
const tag = (over) => ({
  size_bytes: 1, size_gb: 1, need_gb: 1.2, fit: "gpu", quant: null, context: "256K", inputs: ["text", "image"],
  updated: "2 months ago", digest: null, latest: false, main: true, ...over,
});

const QWEN = {
  name: "qwen3.5",
  ref: "qwen3.5:latest",
  exists: true,
  requested_tag: null,
  description: "Qwen 3.5 is a family of open-source multimodal models.",
  capabilities: ["vision", "tools", "thinking"],
  license: null,
  url: "https://ollama.com/library/qwen3.5",
  tags: [
    tag({ tag: "4b", name: "qwen3.5:4b", size_gb: 3.3, need_gb: 3.4 }),
    tag({ tag: "9b", name: "qwen3.5:9b", size_gb: 6.6, need_gb: 6.9 }),
    tag({ tag: "27b", name: "qwen3.5:27b", size_gb: 17, need_gb: 18, fit: "split" }),
    tag({ tag: "9b-mlx", name: "qwen3.5:9b-mlx", size_gb: 8.9, need_gb: null, fit: "not_here", not_here: "mac_only" }),
    tag({ tag: "122b", name: "qwen3.5:122b", size_gb: 81, need_gb: 85.6, fit: "too_big" }),
  ],
  fits: { "4b": "fits", "9b": "fits", "27b": "tight", "9b-mlx": "not_here", "122b": "too_big" },
  suggested_tag: "9b",
  install_tag: "9b",
  install_tag_exists: true,
  machine: { total_vram_mb: 16376, total_ram_gb: 32, wsl: false },
};

const NOT_FOUND = {
  name: "quartzwombat", ref: "quartzwombat:latest", exists: false, requested_tag: null, description: null, capabilities: [],
  license: null, url: "https://ollama.com/library/quartzwombat", tags: [], fits: {}, suggested_tag: null,
  install_tag: null, install_tag_exists: null, machine: {},
};

// ollama.com/search?q=quartzwombat lists no model (recorded 2026-12-19).
let lookupAnswer;
beforeEach(() => {
  axios.get.mockReset();
  axios.get.mockImplementation(async (url) => {
    if (url === "/api/ollama-models/lookup") return { data: { success: true, data: lookupAnswer } };
    if (url === "/api/ollama-models/search") return { data: { success: true, data: { results: [] } } };
    return { data: { success: false } };
  });
});

const openDialog = async (query, props = {}) => {
  render(<OllamaLookupDialog open query={query} onClose={() => {}} onInstall={() => {}} {...props} />);
  await act(async () => {});
};

describe("Find a model on Ollama", () => {
  it("keeps Install off for a name the library does not have", async () => {
    lookupAnswer = NOT_FOUND;
    const onInstall = vi.fn();
    await openDialog("quartzwombat", { onInstall });
    expect(axios.get).toHaveBeenCalledWith("/api/ollama-models/lookup", { params: { ref: "quartzwombat" } });
    expect(screen.getByText("The Ollama library has no model named quartzwombat.")).toBeInTheDocument();
    // ollama.com is searched for similar names; it has none.
    expect(axios.get).toHaveBeenCalledWith("/api/ollama-models/search", { params: { q: "quartzwombat" } });
    expect(screen.getByText("Nothing on Ollama matches that.")).toBeInTheDocument();
    const install = screen.getByRole("button", { name: "Install" });
    expect(install).toBeDisabled();
    fireEvent.click(install);
    expect(onInstall).not.toHaveBeenCalled();
  });

  it("preselects the recommended tag and installs it", async () => {
    lookupAnswer = QWEN;
    const onInstall = vi.fn();
    const onClose = vi.fn();
    await openDialog("qwen3.5", { onInstall, onClose });
    expect(screen.getByText("Found qwen3.5 with 5 tags. Recommended for this machine: 9b.")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "9b" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "4b" })).not.toBeChecked();
    expect(screen.getByText("Recommended")).toBeInTheDocument();
    // An MLX build is shown but cannot be picked off a Mac.
    expect(screen.getByRole("radio", { name: "9b-mlx" })).toBeDisabled();
    expect(screen.getByText("Too big")).toBeInTheDocument();
    expect(screen.getByText("Needs 85.6 GB")).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Install qwen3.5:9b" }));
    });
    expect(onInstall).toHaveBeenCalledWith(expect.objectContaining({ name: "qwen3.5:9b", fit: "gpu" }));
    expect(onClose).toHaveBeenCalled();
  });

  it("says why a typed tag cannot run here instead of calling it missing", async () => {
    lookupAnswer = { ...QWEN, requested_tag: "9b-mlx" };
    await openDialog("qwen3.5:9b-mlx");
    expect(screen.getByText(/qwen3.5:9b-mlx is an MLX build, which Ollama runs only on Apple Silicon Macs/)).toBeInTheDocument();
    expect(screen.queryByText(/has no tag/)).toBeNull();
    // The recommended tag is picked instead.
    expect(screen.getByRole("radio", { name: "9b" })).toBeChecked();
  });

  it("offers Network Access when the lookup is refused", async () => {
    const refused = new Error("409");
    refused.response = {
      status: 409,
      data: { error: "Network Access is off.", code: "network_access_off", needed: "internet", purpose: "model-lookup", mode: "off", host: "ollama.com" },
    };
    axios.get.mockImplementationOnce(async () => {
      throw refused;
    });
    const offered = vi.fn();
    window.addEventListener("guaardvark:network-access-blocked", offered);
    await openDialog("qwen3.5");
    window.removeEventListener("guaardvark:network-access-blocked", offered);
    expect(offered).toHaveBeenCalledTimes(1);
    expect(offered.mock.calls[0][0].detail.block.purpose).toBe("model-lookup");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("button", { name: "Install" })).toBeDisabled();
  });
});
