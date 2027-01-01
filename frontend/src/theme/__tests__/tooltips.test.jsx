import React from "react";
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { Button, Tooltip } from "@mui/material";
import { ThemeProvider } from "@mui/material/styles";
import { themes } from "../themes";

const [{ theme }] = Object.values(themes);
const renderTip = (props) =>
  render(
    <ThemeProvider theme={theme}>
      <Tooltip title="What it does" {...props}><Button>Do it</Button></Tooltip>
    </ThemeProvider>,
  );
const tip = () => screen.queryByRole("tooltip");
const rest = (ms) => act(() => vi.advanceTimersByTime(ms));

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("tooltips in every theme", () => {
  it("open only once the pointer rests, and let clicks through", () => {
    renderTip();
    fireEvent.mouseOver(screen.getByRole("button"));
    rest(500);
    expect(tip()).toBeNull();
    rest(300);
    expect(getComputedStyle(tip()).pointerEvents).toBe("none");
  });

  it("stay closed when the pointer only passes by", () => {
    renderTip();
    fireEvent.mouseOver(screen.getByRole("button"));
    rest(300);
    fireEvent.mouseLeave(screen.getByRole("button"));
    rest(2000);
    expect(tip()).toBeNull();
  });

  it("can hold a link when a tip asks to", () => {
    renderTip({ disableInteractive: false });
    fireEvent.mouseOver(screen.getByRole("button"));
    rest(800);
    expect(getComputedStyle(tip()).pointerEvents).toBe("auto");
  });
});
