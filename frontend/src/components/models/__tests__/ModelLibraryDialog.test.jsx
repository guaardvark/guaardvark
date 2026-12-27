import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import axios from "axios";
import ModelLibraryDialog from "../ModelLibraryDialog";
import { diskText, filterModels, isDownloadOf, kindCounts, sizeLabel } from "../modelLibrary";
import { downloadModelOf, resetModelDownloads } from "../../../stores/useModelDownloadsStore";

vi.mock("axios");

const row = (over = {}) => ({
  kind: "video", id: "wan", name: "Wan 2.2", description: "Clips from a picture", state: "installed", installed: true,
  download_bytes: 0, size_bytes: 28_600_000_000, shared_bytes: 0, shared_with: [], tracker: "video",
  install_body: { model_id: "wan" }, applies_to: [], cast_base: null, user: false, gated: false,
  commercial_blocked: false, ram_gb: null, fits_ram: null, missing_files: [], incomplete_files: {}, removable: true,
  ...over,
});
const missing = row({
  kind: "image", id: "org/zimage", name: "Z-Image", state: "available", installed: false, download_bytes: 20_500_000_000,
  size_bytes: 0, tracker: "image", install_body: { model_path: "org/zimage" }, removable: false, description: "",
});
const PLAN = { bytes: 21_580_000_000, paths: ["models/unet/high.gguf"], kept_for: ["Wan S2V"], stays: [], also: [], busy: null };

let library;
let plan;
beforeEach(() => {
  resetModelDownloads();
  library = {
    models: [row(), missing], installed_count: 1, installed_bytes: 28_600_000_000, problems: {},
    disks: [{ path: "/", free_bytes: 2_100_000_000_000, total_bytes: 3_900_000_000_000 }],
    machine: { wsl: false, ram_gb: 64 },
  };
  plan = { ...PLAN };
  axios.get.mockReset();
  axios.post.mockReset();
  axios.delete.mockReset();
  axios.get.mockImplementation(async (url) => {
    if (url === "/api/settings/model-library") return { data: { success: true, data: library } };
    if (url.startsWith("/api/settings/model-library/")) return { data: { success: true, data: plan } };
    return { data: { success: true, data: { is_downloading: false }, is_downloading: false } };
  });
  axios.post.mockResolvedValue({ data: { success: true, data: {} } });
  axios.delete.mockResolvedValue({ data: { success: true, data: PLAN } });
});

const open = async (props = {}) => {
  const showMessage = vi.fn();
  render(<ModelLibraryDialog open onClose={() => {}} showMessage={showMessage} {...props} />);
  await screen.findByTestId("model-row-video-wan");
  return showMessage;
};

describe("the list", () => {
  it("shows the total, the free space and each model's state", async () => {
    await open();
    expect(screen.getByTestId("model-library-summary")).toHaveTextContent(
      "1 model installed, 29 GB on disk · 2.1 TB free of 3.9 TB",
    );
    expect(screen.getByTestId("model-row-video-wan")).toHaveTextContent("29 GB on disk");
    expect(screen.getByTestId("model-row-image-org/zimage")).toHaveTextContent("21 GB to download");
  });

  it("opens on the kind it was asked for and filters by state and words", async () => {
    render(<ModelLibraryDialog open kind="image" onClose={() => {}} />);
    await screen.findByTestId("model-row-image-org/zimage");
    expect(screen.queryByTestId("model-row-video-wan")).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "Installed" }));
    expect(screen.getByText("No model matches these filters.")).toBeInTheDocument();
  });

  it("says which studio could not be read and still lists the rest", async () => {
    library.problems = { chat: "Ollama is not running" };
    await open();
    expect(screen.getByText(/Chat models could not be listed: Ollama is not running/)).toBeInTheDocument();
  });
});

describe("Install", () => {
  it("starts the studio's own download and shows it running", async () => {
    await open();
    const zimage = screen.getByTestId("model-row-image-org/zimage");
    await act(async () => fireEvent.click(within(zimage).getByRole("button", { name: "Install" })));
    expect(axios.post).toHaveBeenCalledWith("/api/batch-image/models/download", { model_path: "org/zimage" });
    expect(within(zimage).getByRole("progressbar")).toBeInTheDocument();
  });

  it("asks first when the model needs more memory than the computer has", async () => {
    library.models[1] = { ...missing, fits_ram: false, ram_gb: 96 };
    await open();
    fireEvent.click(within(screen.getByTestId("model-row-image-org/zimage")).getByRole("button", { name: "Install" }));
    expect(axios.post).not.toHaveBeenCalled();
    expect(screen.getByText("96 GB")).toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Install anyway" })));
    expect(axios.post).toHaveBeenCalledTimes(1);
  });

  it("shows the server's reason when it refuses", async () => {
    const showMessage = await open();
    axios.post.mockRejectedValue({ response: { status: 409, data: { error: { message: "Already downloading" } } } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Install" })));
    expect(showMessage).toHaveBeenCalledWith("Already downloading", "warning");
  });
});

describe("Remove", () => {
  const ask = async () => {
    fireEvent.click(screen.getByRole("button", { name: "Remove Wan 2.2" }));
    await screen.findByText("models/unet/high.gguf");
  };

  it("names what goes and what stays, and deletes only after Remove", async () => {
    const showMessage = await open();
    await ask();
    expect(screen.getByText("22 GB")).toBeInTheDocument();
    expect(screen.getByText(/files that Wan S2V still use/)).toBeInTheDocument();
    expect(axios.delete).not.toHaveBeenCalled();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Remove" })));
    expect(axios.delete).toHaveBeenCalledWith("/api/settings/model-library/video/wan");
    expect(showMessage).toHaveBeenCalledWith("Wan 2.2 was removed. 22 GB freed.", "success");
    const reads = () => axios.get.mock.calls.filter(([url]) => url === "/api/settings/model-library").length;
    await waitFor(() => expect(reads()).toBe(2));
  });

  it("cannot be confirmed while the model is busy", async () => {
    plan.busy = "A render is running";
    await open();
    await ask();
    expect(screen.getByText("A render is running")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove" })).toBeDisabled();
  });

  it("offers nothing for a model that is not on disk", async () => {
    await open();
    expect(screen.queryByRole("button", { name: "Remove Z-Image" })).toBeNull();
  });
});

describe("the list's logic", () => {
  it("labels sizes in decimal units", () => {
    expect([0, 74_000_000, 1_600_000_000, 413_000_000_000, 2_145_000_000_000].map(sizeLabel)).toEqual([
      "0 MB", "74 MB", "1.6 GB", "413 GB", "2.1 TB",
    ]);
  });

  it("names the disk only when there are several", () => {
    const t = (key) => key;
    const disk = { path: "/", free_bytes: 1, total_bytes: 2 };
    expect(diskText([disk], t)).toEqual(["models.library.free"]);
    expect(diskText([disk, disk], t)).toEqual(["models.library.freeOn", "models.library.freeOn"]);
  });

  it("keeps a partly installed model under both states and sorts by size", () => {
    const partial = row({ id: "p", name: "Part", state: "partial", size_bytes: 5 });
    const models = [partial, missing, row()];
    const ids = (filter) => filterModels(models, filter).map((m) => m.id);
    expect(ids({ state: "installed" })).toEqual(["p", "wan"]);
    expect(ids({ state: "available" })).toEqual(["p", "org/zimage"]);
    expect(ids({ sort: "size" })).toEqual(["wan", "org/zimage", "p"]);
    expect(filterModels([missing, row()], { search: "PICTURE wan" }).map((m) => m.id)).toEqual(["wan"]);
    expect(kindCounts(models)).toEqual([["image", 1], ["video", 2]]);
  });

  it("matches a running voice download by its type as well as its id", () => {
    const base = { id: "base", tracker: "voice", install_body: { model_id: "base", model_type: "whisper" } };
    const running = (type) => ({ is_downloading: true, current_model: "base", model_type: type });
    expect(isDownloadOf(base, running("whisper"), downloadModelOf)).toBe(true);
    expect(isDownloadOf(base, running("piper"), downloadModelOf)).toBe(false);
  });
});
