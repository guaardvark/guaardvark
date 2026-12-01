import React from "react";
import { describe, it, expect, beforeEach, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

const getSingSetting = vi.fn();
const setSingSetting = vi.fn();
vi.mock("../../../api/singInVoiceService", () => ({
  getSingSetting: (...args) => getSingSetting(...args),
  setSingSetting: (...args) => setSingSetting(...args),
}));

import SingInVoiceSetting from "../SingInVoiceSetting";

const chip = () => screen.getByRole("switch", { name: "Sing it in my voice (experimental)" });

beforeEach(() => {
  getSingSetting.mockReset();
  setSingSetting.mockReset();
});

describe("SingInVoiceSetting", () => {
  it("is off as the backend reports it, and says it is experimental", async () => {
    getSingSetting.mockResolvedValue({ enabled: false });
    render(<SingInVoiceSetting />);
    await waitFor(() => expect(chip()).not.toBeDisabled());
    expect(chip()).toHaveAttribute("aria-checked", "false");
    expect(screen.getByText(/^Experimental\. Adds "Sing it in my voice" to the Music tab/)).toBeInTheDocument();
    expect(setSingSetting).not.toHaveBeenCalled();
  });

  it("switches on and shows what the backend stored", async () => {
    getSingSetting.mockResolvedValue({ enabled: false });
    setSingSetting.mockResolvedValue({ enabled: true });
    render(<SingInVoiceSetting />);
    await waitFor(() => expect(chip()).not.toBeDisabled());
    fireEvent.click(chip());
    await waitFor(() => expect(chip()).toHaveAttribute("aria-checked", "true"));
    expect(setSingSetting).toHaveBeenCalledWith(true);
  });

  it("stays as it was and says so when the switch is not saved", async () => {
    getSingSetting.mockResolvedValue({ enabled: true });
    setSingSetting.mockRejectedValue(new Error("offline"));
    render(<SingInVoiceSetting />);
    await waitFor(() => expect(chip()).toHaveAttribute("aria-checked", "true"));
    fireEvent.click(chip());
    expect(await screen.findByText("The switch was not saved.")).toBeInTheDocument();
    expect(chip()).toHaveAttribute("aria-checked", "true");
  });

  it("cannot be switched while the backend has not answered", async () => {
    getSingSetting.mockRejectedValue(new Error("offline"));
    render(<SingInVoiceSetting />);
    await waitFor(() => expect(getSingSetting).toHaveBeenCalled());
    expect(chip()).toBeDisabled();
  });
});
