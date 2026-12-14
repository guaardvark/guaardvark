import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import VideoLoraPanel, { loraChoicePayload, offeredFor } from "./VideoLoraPanel";
import { imageLoraPayload } from "../images/ImageLoraPanel";

vi.mock("../../stores/useModelDownloadsStore", () => ({ useModelsChanged: () => {} }));

const ROWS = [
  { id: "wan22", name: "Wan 2.2", type: "video" },
  { id: "film-grain", name: "Film grain", type: "lora", is_ready: true, applies_to: ["wan22"], strength: 0.7 },
  { id: "neon", name: "Neon", type: "lora", is_ready: true, applies_to: ["wan22"] },
];

const renderPanel = (value, onChange = vi.fn()) => {
  render(<VideoLoraPanel models={["wan22"]} rows={ROWS} value={value} onChange={onChange} />);
  return onChange;
};

describe("VideoLoraPanel stacking", () => {
  it("offers the LoRAs made for the model", () => {
    expect(offeredFor(ROWS, ["wan22"]).adapters.map((a) => a.id)).toEqual(["film-grain", "neon"]);
  });

  it("adds a LoRA after those already on", () => {
    const onChange = renderPanel({ adapters: [{ id: "film-grain", strength: 1.2 }], text_encoder: "" });
    fireEvent.click(screen.getByText("Neon"));
    expect(onChange).toHaveBeenCalledWith({ adapters: [{ id: "film-grain", strength: 1.2 }, { id: "neon" }], text_encoder: "" });
  });

  it("turns off a LoRA that was stored twice", () => {
    const onChange = renderPanel({ adapters: [{ id: "neon" }, { id: "film-grain" }, { id: "neon" }] });
    fireEvent.click(screen.getByText("Neon"));
    expect(onChange).toHaveBeenCalledWith({ adapters: [{ id: "film-grain" }] });
  });

  it("holds a typed strength above 2 at 2", () => {
    const onChange = renderPanel({ adapters: [{ id: "neon" }] });
    const field = screen.getByLabelText("Strength of Neon");
    fireEvent.change(field, { target: { value: "5" } });
    fireEvent.blur(field);
    expect(onChange).toHaveBeenCalledWith({ adapters: [{ id: "neon", strength: 2 }] });
    expect(field).toHaveValue(2);
  });

  it("goes back to the last strength for zero", () => {
    const onChange = renderPanel({ adapters: [{ id: "neon", strength: 1.1 }] });
    const field = screen.getByLabelText("Strength of Neon");
    fireEvent.change(field, { target: { value: "0" } });
    fireEvent.blur(field);
    expect(onChange).not.toHaveBeenCalled();
    expect(field).toHaveValue(1.1);
  });
});

describe("LoRA payloads", () => {
  it("send each LoRA once, and only those that fit the models", () => {
    const offered = offeredFor(ROWS, ["wan22"]);
    const value = { adapters: [{ id: "neon", strength: 1 }, { id: "gone" }, { id: "neon", strength: 2 }], text_encoder: "" };
    expect(loraChoicePayload(value, offered)).toEqual({ video_adapters: [{ id: "neon", strength: 1 }] });
  });

  it("send each image LoRA once", () => {
    const rows = [{ id: "ink", applies_to: ["zimage"] }];
    expect(imageLoraPayload([{ id: "ink" }, { id: "ink", strength: 2 }], rows, [{ id: "zimage" }])).toEqual([{ id: "ink" }]);
  });
});
