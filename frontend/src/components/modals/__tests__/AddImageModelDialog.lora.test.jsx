import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import axios from "axios";
import AddImageModelDialog from "../AddImageModelDialog";

vi.mock("axios");

const families = [
  { id: "zimage", label: "Z-Image", lora: true, encoder: false, single_file: false, encoder_slots: [], engine: "offline" },
  { id: "krea2", label: "Krea 2", lora: true, encoder: false, single_file: false, encoder_slots: [], engine: "offline" },
  { id: "sd", label: "SD 1.5", lora: false, encoder: false, single_file: true, encoder_slots: [], engine: "offline" },
];

const preview = (extra = {}) => ({
  hf_repo: "krea/Krea-2-LoRA-retroanime",
  revision: "main",
  src: null,
  files: [{ src: "retroanime.safetensors", size: 150_000_000, arch: "lora", arch_label: "LoRA" }],
  has_model_index: false,
  warnings: [],
  suggested_role: "lora",
  suggested_family: "krea2",
  suggested_slot: null,
  unwired: null,
  families,
  ...extra,
});

const lookUp = async (data) => {
  axios.post.mockResolvedValueOnce({ data: { success: true, data } });
  fireEvent.change(screen.getByLabelText("Hugging Face URL"), {
    target: { value: `https://huggingface.co/${data.hf_repo}` },
  });
  fireEvent.click(screen.getByRole("button", { name: "Look up" }));
  await screen.findByText(data.hf_repo, { exact: false });
};

beforeEach(() => {
  axios.post.mockReset();
});

const renderDialog = () => render(<AddImageModelDialog open onClose={vi.fn()} showMessage={vi.fn()} />);

describe("AddImageModelDialog with a Krea 2 LoRA", () => {
  it("preselects the suggested family and offers Krea 2 for LoRAs", async () => {
    renderDialog();
    await lookUp(preview());
    const family = screen.getByRole("combobox");
    expect(family).toHaveTextContent("Krea 2");
    fireEvent.mouseDown(family);
    const options = screen.getAllByRole("option").map((o) => o.textContent);
    expect(options).toEqual(["Z-Image", "Krea 2"]);
  });

  it("shows the card's trigger words and works without them", async () => {
    const view = renderDialog();
    await lookUp(preview({ trigger_words: ["retro anime", "cel shading"] }));
    expect(screen.getByText("Trigger words (put them in your prompt to use this LoRA): retro anime, cel shading")).toBeInTheDocument();

    view.unmount();
    renderDialog();
    await lookUp(preview());
    expect(screen.queryByText(/Trigger words/)).not.toBeInTheDocument();
  });

  it("adds the picked file's header words, the ones Add will keep", async () => {
    renderDialog();
    await lookUp(
      preview({
        trigger_words: ["retro anime"],
        files: [
          { src: "one.safetensors", size: 1, arch: "lora", arch_label: "LoRA", trigger_words: ["r3tro"] },
          { src: "two.safetensors", size: 1, arch: "lora", arch_label: "LoRA", trigger_words: [] },
        ],
      }),
    );
    expect(screen.getByText("Trigger words (put them in your prompt to use this LoRA): retro anime")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /one\.safetensors/ }));
    expect(screen.getByText("Trigger words (put them in your prompt to use this LoRA): retro anime, r3tro")).toBeInTheDocument();
  });

  it("drops the last repo's family when a new lookup suggests none", async () => {
    renderDialog();
    await lookUp(preview());
    await lookUp(preview({ hf_repo: "someone/mystery-lora", suggested_family: null }));
    expect(screen.getByRole("combobox")).not.toHaveTextContent("Krea 2");
    expect(screen.getByRole("button", { name: "Add only" })).toBeDisabled();
  });

  it("shows the server's header-check refusal word for word", async () => {
    const refusal =
      "retroanime.safetensors can't be added as a Krea 2 LoRA. It is a LoKr adapter, a different " +
      "format from LoRA that the Krea 2 engine cannot load. Look for a LoRA version of it.";
    renderDialog();
    await lookUp(preview());
    fireEvent.click(screen.getByRole("radio", { name: /retroanime\.safetensors/ }));
    axios.post.mockRejectedValueOnce({
      message: "Request failed with status code 400",
      response: { status: 400, data: { success: false, error: { code: "BAD_REQUEST", message: refusal } } },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add only" }));
    expect(await screen.findByText(refusal)).toBeInTheDocument();
    expect(axios.post).toHaveBeenLastCalledWith(
      "/api/batch-image/models/user",
      expect.objectContaining({ role: "lora", family: "krea2" }),
    );
  });
});
