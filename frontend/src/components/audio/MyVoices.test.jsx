import React from "react";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";

const setLanguageDefault = vi.fn();
vi.mock("../../api/savedVoicesService", async (importOriginal) => ({
  ...(await importOriginal()),
  getSystemVoice: () => Promise.resolve({ voice: "" }),
  setSystemVoice: vi.fn(),
  renameVoice: vi.fn(),
  setLanguageDefault: (...args) => setLanguageDefault(...args),
}));

import MyVoices from "./MyVoices";

const CLIPS = [
  { id: "anna", filename: "anna.wav", display_name: "Anna", voice_id: "clone:anna.wav", consented: true, default_for: ["de"] },
  { id: "ben", filename: "ben.wav", display_name: "Ben", voice_id: "clone:ben.wav", consented: true, default_for: [] },
];
const LANGUAGES = [{ code: "de", label: "German" }, { code: "fr", label: "French" }];

const renderVoices = (props = {}) => {
  const onChanged = vi.fn();
  render(
    <MemoryRouter>
      <MyVoices
        clips={CLIPS}
        languages={LANGUAGES}
        onUse={vi.fn()}
        onImportFile={vi.fn()}
        onSaved={vi.fn()}
        onChanged={onChanged}
        {...props}
      />
    </MemoryRouter>,
  );
  return { onChanged };
};

const row = (name) => screen.getAllByTestId("my-voice-row").find((r) => within(r).queryByText(name));

describe("MyVoices language defaults", () => {
  beforeEach(() => setLanguageDefault.mockReset());

  it("marks the voice that is a language's default", () => {
    renderVoices();
    expect(within(row("Anna")).getByText("Default for German")).toBeInTheDocument();
    expect(within(row("Ben")).queryByText(/Default for German/)).not.toBeInTheDocument();
  });

  it("makes a voice a language's default and names the voice that has it now", async () => {
    setLanguageDefault.mockResolvedValue({ defaults: { de: "clone:ben.wav" } });
    const { onChanged } = renderVoices();
    fireEvent.click(within(row("Ben")).getByRole("button", { name: "Default for a language" }));
    const german = await screen.findByRole("menuitem", { name: /German/ });
    expect(within(german).getByText("now: Anna")).toBeInTheDocument();
    fireEvent.click(german);
    await waitFor(() => expect(setLanguageDefault).toHaveBeenCalledWith(CLIPS[1], "de", true));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it("clears the default from the voice that has it", async () => {
    setLanguageDefault.mockResolvedValue({ defaults: {} });
    renderVoices();
    fireEvent.click(within(row("Anna")).getByRole("button", { name: "Default for a language" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "No longer the default for German" }));
    await waitFor(() => expect(setLanguageDefault).toHaveBeenCalledWith(CLIPS[0], "de", false));
  });

  it("offers no language menu without Chatterbox's languages", () => {
    renderVoices({ languages: [] });
    expect(within(row("Ben")).queryByRole("button", { name: "Default for a language" })).not.toBeInTheDocument();
  });
});
