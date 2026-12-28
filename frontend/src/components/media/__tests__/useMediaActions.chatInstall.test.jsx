import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../common/SnackbarProvider", () => ({ useSnackbar: () => ({ showMessage: vi.fn() }) }));

import useMediaActions from "../useMediaActions";
import { useAppStore } from "../../../stores/useAppStore";

const menu = (profile) => {
  useAppStore.setState({ profile });
  const { result } = renderHook(() => useMediaActions(), { wrapper: ({ children }) => <MemoryRouter>{children}</MemoryRouter> });
  return result.current.fileMenuActions({ id: 1, filename: "walk.mp4" }).length;
};

describe("file menu of a video", () => {
  afterEach(() => useAppStore.setState({ profile: null }));

  it("offers only what an install without the studio can do", () => {
    expect(menu({ studio: false, hidden_routes: [] })).toBe(1);
    expect(menu({ studio: true, hidden_routes: [] })).toBe(6);
  });
});
