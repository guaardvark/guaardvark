import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import axios from "axios";
import ImageModelsModal from "../ImageModelsModal";
import { resetModelDownloads } from "../../../stores/useModelDownloadsStore";

vi.mock("axios");

const STATUS_URL = "/api/batch-image/models/download-status";
const families = [
  { id: "zimage", label: "Z-Image", lora: true },
  { id: "krea2", label: "Krea 2", lora: true },
];
const lora = (extra) => ({
  type: "lora",
  user: true,
  is_downloaded: true,
  size_gb: 0.15,
  hf_repo: "krea/Krea-2-LoRA-retroanime",
  ...extra,
});

let listing;

beforeEach(() => {
  resetModelDownloads();
  axios.get.mockReset();
  axios.get.mockImplementation(async (url) => {
    if (url === STATUS_URL) return { data: { success: true, data: { is_downloading: false, status: "idle" } } };
    return { data: { success: true, data: listing } };
  });
});

afterEach(() => resetModelDownloads());

const renderModal = () => render(<ImageModelsModal open onClose={vi.fn()} showMessage={vi.fn()} />);

describe("ImageModelsModal LoRA rows", () => {
  it("names the family and lists trigger words when the entry has them", async () => {
    listing = {
      models: [],
      adapters: [
        lora({ id: "a", name: "Retro anime", family: "krea2", trigger_words: ["retro anime", "cel shading"] }),
        lora({ id: "b", name: "Older entry", family: "zimage" }),
      ],
      encoders: [],
      editing: [],
      families,
    };
    renderModal();
    expect(await screen.findByText("LoRA · Krea 2")).toBeInTheDocument();
    expect(screen.getByText("LoRA · Z-Image")).toBeInTheDocument();
    expect(screen.getByText("Trigger words (put them in your prompt to use this LoRA): retro anime, cel shading")).toBeInTheDocument();
    expect(screen.getAllByText(/Trigger words/)).toHaveLength(1);
  });

  it("falls back to the family id when the listing has no family names", async () => {
    listing = { models: [], adapters: [lora({ id: "a", name: "Retro anime", family: "krea2" })], encoders: [], editing: [] };
    renderModal();
    expect(await screen.findByText("LoRA · krea2")).toBeInTheDocument();
  });
});
