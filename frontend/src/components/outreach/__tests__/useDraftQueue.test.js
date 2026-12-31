import { act, renderHook } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { fetchDraftPage } from "../../../api/outreachService";
import { useDraftQueue } from "../useDraftQueue";

vi.mock("../../../api/outreachService", () => ({ fetchDraftPage: vi.fn() }));

const page = (id, total = 2) => ({ items: [{ id }], total, page_size: 1 });

it("loads additional drafts and refreshes all visible pages without duplicates", async () => {
  const error = vi.fn();
  const { result } = renderHook(() => useDraftQueue("approved", error));
  fetchDraftPage.mockResolvedValueOnce(page(1));
  await act(() => result.current.refresh());
  expect(result.current.total).toBe(2);
  fetchDraftPage.mockResolvedValueOnce(page(1)).mockResolvedValueOnce(page(2));
  await act(() => result.current.loadMore());
  expect(result.current.rows).toEqual([{ id: 1 }, { id: 2 }]);
  fetchDraftPage.mockResolvedValueOnce(page(2)).mockResolvedValueOnce(page(2));
  await act(() => result.current.refresh());
  expect(result.current.rows).toEqual([{ id: 2 }]);
  expect(error).not.toHaveBeenCalled();
});

it("ignores an outdated poll after a newer response", async () => {
  const error = vi.fn();
  const { result } = renderHook(() => useDraftQueue("queue", error));
  let finish;
  fetchDraftPage.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  fetchDraftPage.mockResolvedValueOnce(page(3, 1));
  await act(async () => {
    const old = result.current.refresh();
    await result.current.refresh();
    finish(page(4));
    await old;
  });
  expect(result.current.rows).toEqual([{ id: 3 }]);
  expect(result.current.total).toBe(1);
});
