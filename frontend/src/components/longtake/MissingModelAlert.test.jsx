import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import MissingModelAlert, { missingModelOf } from "./MissingModelAlert";
import { useModelDownloadsStore } from "../../stores/useModelDownloadsStore";

const need = { message: "MOSS-Image is not installed.", model: "moss-image",
  install: { kind: "image", body: { model_path: "moss-image" } } };

describe("A press held for a model that is not installed", () => {
  let installAll;
  beforeEach(() => {
    installAll = vi.fn();
    useModelDownloadsStore.setState((s) => ({ installAll, versions: { ...s.versions, image: 3 },
      statuses: { ...s.statuses, image: { is_downloading: false, status: "idle" } } }));
  });

  it("reads the refusal out of a 409 and nothing out of other errors", () => {
    const refused = { response: { status: 409, data: { error: need.message, missing_model: "moss-image", install: need.install } } };
    expect(missingModelOf(refused)).toEqual(need);
    expect(missingModelOf({ response: { status: 409, data: { error: "The take is busy." } } })).toBeNull();
    expect(missingModelOf(new Error("offline"))).toBeNull();
  });

  it("installs the model and sends the press again when the download ends", () => {
    const again = vi.fn();
    render(<MissingModelAlert need={need} onInstalled={again} onClose={vi.fn()} />);
    expect(screen.getByTestId("take-needs-model").textContent).toMatch(/MOSS-Image is not installed\./);
    fireEvent.click(screen.getByRole("button", { name: "Install moss-image" }));
    expect(installAll).toHaveBeenCalledWith("image", [
      { body: { model_path: "moss-image" }, name: "moss-image", status: { current_model: "moss-image" } }]);
    expect(screen.getByTestId("take-needs-model").textContent).toMatch(/carries on by itself/);
    expect(again).not.toHaveBeenCalled();
    act(() => useModelDownloadsStore.setState((s) => ({ versions: { ...s.versions, image: 4 },
      statuses: { ...s.statuses, image: { is_downloading: false, status: "completed" } } })));
    expect(again).toHaveBeenCalledTimes(1);
  });

  it("does not send the press again after a download that failed", () => {
    const again = vi.fn();
    render(<MissingModelAlert need={need} onInstalled={again} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Install moss-image" }));
    act(() => useModelDownloadsStore.setState((s) => ({ versions: { ...s.versions, image: 4 },
      statuses: { ...s.statuses, image: { is_downloading: false, status: "failed" } } })));
    expect(again).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Install moss-image" })).toBeTruthy();
  });

  it("offers Install again when the download was refused, and still carries on if it starts later", () => {
    const again = vi.fn();
    render(<MissingModelAlert need={need} onInstalled={again} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Install moss-image" }));
    act(() => useModelDownloadsStore.setState((s) => ({ refusals: { ...s.refusals, image: { n: (s.refusals.image?.n || 0) + 1, message: "off" } } })));
    expect(screen.getByRole("button", { name: "Install moss-image" })).toBeEnabled();
    act(() => useModelDownloadsStore.setState((s) => ({ statuses: { ...s.statuses, image: { is_downloading: true, status: "downloading", progress: 42 } } })));
    expect(screen.getByRole("button", { name: /42%/ })).toBeDisabled();
    act(() => useModelDownloadsStore.setState((s) => ({ versions: { ...s.versions, image: 4 },
      statuses: { ...s.statuses, image: { is_downloading: false, status: "completed" } } })));
    expect(again).toHaveBeenCalledTimes(1);
  });

  it("shows only the reason when the page cannot install what is missing", () => {
    render(<MissingModelAlert need={{ ...need, install: null }} onInstalled={vi.fn()} onClose={vi.fn()} />);
    expect(screen.queryByRole("button", { name: /Install/ })).toBeNull();
  });
});
