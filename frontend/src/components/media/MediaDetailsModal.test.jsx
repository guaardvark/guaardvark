import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi } from "vitest";

const copied = [];
vi.mock("../../utils/copyText", () => ({ default: (text) => { copied.push(text); return Promise.resolve(true); } }));
vi.mock("../../api/mediaRecipeService", () => ({
  getDocumentRecipe: () => Promise.resolve({
    kind: "music",
    prompt: "German children's song, acoustic guitar",
    lyrics: "[Verse]\nIm Bienenstock ist's warm und still",
    rewritten_prompt: "Gentle German children's song, warm acoustic guitar, 90 bpm",
    rows: [],
  }),
  getClipRecipe: () => Promise.resolve(null),
  regenerateMedia: vi.fn(),
}));

import MediaDetailsModal from "./MediaDetailsModal";

describe("MediaDetailsModal", () => {
  it("copies the lyrics as well as the prompt", async () => {
    render(
      <MemoryRouter>
        <MediaDetailsModal open target={{ kind: "document", documentId: 69, name: "song.flac" }} onClose={() => {}} />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByLabelText("Copy lyrics"));
    fireEvent.click(screen.getByLabelText("Copy prompt"));
    expect(copied).toEqual([
      "[Verse]\nIm Bienenstock ist's warm und still",
      "German children's song, acoustic guitar",
    ]);
  });

  it("copies the prompt that was sent to the model", async () => {
    copied.length = 0;
    render(
      <MemoryRouter>
        <MediaDetailsModal open target={{ kind: "document", documentId: 69, name: "song.flac" }} onClose={() => {}} />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByLabelText("Copy the prompt sent to the model"));
    expect(copied).toEqual(["Gentle German children's song, warm acoustic guitar, 90 bpm"]);
  });
});
