import React from "react";
import { describe, it, expect } from "vitest";
import { render, waitFor } from "@testing-library/react";
import CodeHighlighter from "./CodeHighlighter";

// The first import of the highlighter chunk is transformed on demand in tests.
const LOAD = { timeout: 8000 };

describe("CodeHighlighter", () => {
  it("shows the code at once and highlights it when the highlighter arrives", async () => {
    const { container } = render(<CodeHighlighter language="python">{"def f():\n    return 1"}</CodeHighlighter>);
    // Plain text first: nothing goes missing while the chunk loads.
    expect(container.textContent).toContain("def f():");
    await waitFor(() => expect(container.querySelector("code.language-python .token")).not.toBeNull(), LOAD);
    expect(container.textContent).toContain("return 1");
  }, 10000);

  it("an unregistered language shows as plain text", async () => {
    const { container } = render(<CodeHighlighter language="brainfuck">{"+[----->+++<]>+."}</CodeHighlighter>);
    await waitFor(() => expect(container.querySelector("code.language-brainfuck")).not.toBeNull(), LOAD);
    expect(container.textContent).toBe("+[----->+++<]>+.");
    expect(container.querySelector(".token")).toBeNull();
  }, 10000);
});
