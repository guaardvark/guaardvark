import { describe, it, expect } from "vitest";
import { promptControlsState } from "./videoPromptControls";

const base = { verbatimPrompts: false, inputMode: "text" };

describe("promptControlsState: Motion chips", () => {
  it("are added to the prompt with Verbatim off", () => {
    const { motion } = promptControlsState(base);
    expect(motion).toEqual({ active: true, note: "added to the prompt" });
  });

  it("still apply under Exact text", () => {
    expect(promptControlsState({ ...base, fidelityMode: true }).motion.active).toBe(true);
  });

  it("do nothing under Verbatim prompts on Text and Image input, naming Settings", () => {
    for (const inputMode of ["text", "image"]) {
      const { motion } = promptControlsState({ ...base, inputMode, verbatimPrompts: true });
      expect(motion.active).toBe(false);
      expect(motion.note).toMatch(/Verbatim prompts is on in Settings/);
    }
  });

  it("still reach the reference compiler under Verbatim on References input", () => {
    const { motion } = promptControlsState({ ...base, inputMode: "references", verbatimPrompts: true });
    expect(motion).toEqual({ active: true, note: "via the reference compiler" });
  });
});

describe("promptControlsState: Prompt style", () => {
  it("is added to the prompt in the plain case", () => {
    expect(promptControlsState(base).style).toEqual({ active: true, note: "" });
  });

  it("is dropped under Verbatim prompts", () => {
    const { style } = promptControlsState({ ...base, verbatimPrompts: true });
    expect(style.active).toBe(false);
    expect(style.note).toMatch(/Verbatim prompts is on in Settings/);
  });

  it("is dropped under Exact text unless the Director or Storyboard reads it", () => {
    for (const inputMode of ["text", "image"]) {
      expect(promptControlsState({ ...base, inputMode, fidelityMode: true }).style.active).toBe(false);
    }
    expect(promptControlsState({ ...base, fidelityMode: true, directorMode: true }).style.active).toBe(true);
    expect(promptControlsState({ ...base, fidelityMode: true, storyboardMode: true }).style.active).toBe(true);
  });

  it("survives Verbatim only through Storyboard, which the worker keeps", () => {
    expect(promptControlsState({ ...base, verbatimPrompts: true, directorMode: true }).style.active).toBe(false);
    expect(promptControlsState({ ...base, verbatimPrompts: true, storyboardMode: true }).style.active).toBe(true);
    expect(promptControlsState({ ...base, inputMode: "image", verbatimPrompts: true, storyboardMode: true }).style.active).toBe(false);
  });

  it("is dropped by the reference compiler under Exact text", () => {
    const { style } = promptControlsState({ ...base, inputMode: "references", fidelityMode: true });
    expect(style.active).toBe(false);
    expect(style.note).toMatch(/Exact text/);
  });
});
