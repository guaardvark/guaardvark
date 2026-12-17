import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi } from "vitest";

vi.mock("../../api/mediaRecipeService", () => ({
  getDocumentRecipe: () => Promise.resolve({
    kind: "image",
    media: "image",
    prompt: "a lighthouse at dusk",
    rows: [],
    regenerate: { available: true, same_seed: true, reason: null },
    adjust: { path: "/batch-images", query: { retry: "ImageBatch_1", doc: 7 } },
  }),
  getClipRecipe: () => Promise.resolve(null),
  regenerateMedia: vi.fn(),
}));

import MediaDetailsModal from "./MediaDetailsModal";

const open = () => render(
  <MemoryRouter>
    <MediaDetailsModal open target={{ kind: "document", documentId: 7, name: "lighthouse.png" }} onClose={() => {}} />
  </MemoryRouter>,
);

describe("MediaDetailsModal: what each remake button does", () => {
  it.each([
    ["Adjust & Retry", /the seed included.*Nothing starts until you start it there/],
    ["Same seed", /same settings and seed/],
    ["Regenerate", /same settings and a new seed/],
  ])("%s says it on hover", async (label, text) => {
    open();
    const button = await screen.findByRole("button", { name: label });
    fireEvent.mouseOver(button.parentElement);
    const tip = await screen.findByRole("tooltip");
    expect(tip.textContent).toMatch(text);
  });
});
