import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { getProfile } from "../../../api/settingsService";
import ProfileSection from "../ProfileSection";

vi.mock("../../../api/settingsService", () => ({ getProfile: vi.fn(), setProfile: vi.fn() }));
vi.mock("../../common/SnackbarProvider", () => ({ useSnackbar: () => ({ showMessage: vi.fn() }) }));

const answer = (over) => ({
  active: { name: "workstation" },
  configured: "workstation",
  named: false,
  env_writable: true,
  available: [
    { name: "chat", label: "Guaardvark Chat", source: "core" },
    { name: "workstation", label: "Workstation", source: "core" },
  ],
  ...over,
});

describe("Product profile in Settings", () => {
  beforeEach(() => vi.clearAllMocks());

  it("stays out of the way where nobody ever chose a profile", async () => {
    getProfile.mockResolvedValue(answer());
    render(<ProfileSection />);
    await waitFor(() => expect(getProfile).toHaveBeenCalled());
    expect(screen.queryByText("Product profile")).toBeNull();
  });

  it("shows for someone who switched to the default profile, so they can switch back", async () => {
    getProfile.mockResolvedValue(answer({ named: true }));
    render(<ProfileSection />);
    expect(await screen.findByText("Product profile")).toBeTruthy();
    expect(screen.getByRole("combobox").textContent).toBe("Workstation");
  });
});
