import React from "react";
import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import WhatsNewDialog from "../WhatsNewDialog";

const show = (markdown) =>
  render(<WhatsNewDialog open onClose={() => {}} notes={{ version: "3.9.0", title: "Easy to update", markdown }} />);

describe("WhatsNewDialog", () => {
  it("renders the section as markdown under its version", () => {
    show("- **Updates.** One button.\n- See [the docs](https://example.org/docs).");
    expect(screen.getByText("What's new in 3.9.0")).toBeInTheDocument();
    expect(screen.getByText("Updates.").tagName).toBe("STRONG");
    const link = screen.getByText("the docs");
    expect(link).toHaveAttribute("href", "https://example.org/docs");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("renders no raw HTML, no image and no link that is not http(s)", () => {
    show('<img src="https://example.org/x.png" onerror="alert(1)"><script>alert(1)</script>\n\n![pic](https://example.org/p.png)\n\n[run](javascript:alert(1)) [file](file:///etc/passwd)');
    const dialog = screen.getByTestId("whats-new-dialog");
    expect(dialog.querySelector("img")).toBeNull();
    expect(dialog.querySelector("script")).toBeNull();
    expect(dialog.querySelectorAll("a")).toHaveLength(0);
  });

  it("says so when the changelog has no notes for the version", () => {
    show("");
    expect(screen.getByText("The changelog has no notes for 3.9.0.")).toBeInTheDocument();
  });
});
