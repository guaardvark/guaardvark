import React from "react";
import { describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";

const answers = vi.hoisted(() => ({ notes: null }));
vi.mock("../../../api/updateService", () => ({
  getUpdateStatus: () => Promise.resolve({ data: { installed_version: "3.12.3", updated_from: "3.12.2" } }),
  getWhatsNew: () => new Promise((resolve) => { answers.notes = resolve; }),
}));

import { SEEN_VERSION_KEY } from "../../../utils/updateNotice";
import UpdateNotice from "../UpdateNotice";

describe("UpdateNotice", () => {
  it("opens the window at once and fills it when the notes arrive", async () => {
    localStorage.setItem(SEEN_VERSION_KEY, "3.12.2");
    render(<UpdateNotice />);
    fireEvent.click(await screen.findByTestId("update-notice-open"));
    expect(screen.getByTestId("whats-new-dialog")).toBeTruthy();
    expect(screen.getByRole("progressbar")).toBeTruthy();
    await act(async () => answers.notes({ data: { version: "3.12.3", markdown: "- **Security.** Update now." } }));
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(screen.getByText(/Update now/)).toBeTruthy();
  });
});
