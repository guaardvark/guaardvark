import { describe, expect, it } from "vitest";
import { jobRows, matchesStatus, moveBefore, sortRows } from "./jobRows";

const t = (key) => key;
const task = (id, more = {}) => ({ id, name: `Job ${id}`, type: "content_generation", status: "waiting", ...more });
const batch = (id, more = {}) => ({ id: `video_gen:${id}`, kind: "video_gen", native_id: id, status: "completed", label: `VideoGen: ${id}`, metadata: {}, ...more });
const follows = (kind, id) => ({ handler_config: { handoff: { kind, batch_id: id } } });

describe("jobRows", () => {
  it("makes one row of a scheduled job and the batch it started", () => {
    const rows = jobRows([task(1, { type: "video_batch", status: "completed", ...follows("video_batch", "B1") })], [batch("B1"), batch("B2")], t);
    expect(rows.map((row) => row.id)).toEqual(["task:1", "video_gen:B2"]);
    expect(rows[1].title).toBe("B2");
  });

  it("keeps the work in the list when its job has ended and it has not", () => {
    const film = { id: "production:4", kind: "production", native_id: 4, status: "paused", label: "Film", metadata: {} };
    const leg = task(2, { type: "film_crew", status: "completed", ...follows("film_crew", "4") });
    expect(jobRows([leg], [film], t).map((row) => row.id)).toEqual(["task:2", "production:4"]);
    expect(jobRows([{ ...leg, status: "in-progress" }], [film], t)).toHaveLength(1);
  });

  it("leaves out the render of a batch's clip", () => {
    const render = { id: "video_render:x", kind: "video_render", native_id: "x", status: "running", label: "Render", metadata: { batch_id: "B1" } };
    expect(jobRows([], [render, { ...render, id: "video_render:y", metadata: {} }], t).map((row) => row.id)).toEqual(["video_render:y"]);
  });

  it("orders running, the night's line, set times, held, then the newest", () => {
    const rows = jobRows([
      task(1, { status: "completed", updated_at: "2026-12-01T00:00:00Z" }),
      task(2, { status: "completed", updated_at: "2026-12-02T00:00:00Z" }),
      task(3, { schedule_type: "immediate" }),
      task(4, { schedule_type: "at", due_date: "2026-12-20T00:00:00Z" }),
      task(5, { schedule_type: "night_shift", queue_rank: 2 }),
      task(6, { schedule_type: "night_shift", queue_rank: 1 }),
      task(7, { status: "in-progress" }),
    ], [], t);
    expect(sortRows(rows).map((row) => row.task.id)).toEqual([7, 6, 5, 4, 3, 2, 1]);
  });

  it("lists a repeating job between runs as scheduled", () => {
    const [row] = jobRows([task(1, { status: "pending", cron_expression: "0 3 * * *" })], [], t);
    expect(matchesStatus(row, "scheduled")).toBe(true);
    expect(matchesStatus(row, "active")).toBe(false);
  });
});

describe("moveBefore", () => {
  it("moves an id to where another one is", () => {
    expect(moveBefore([1, 2, 3], 3, 1)).toEqual([3, 1, 2]);
    expect(moveBefore([1, 2, 3], 1, 3)).toEqual([2, 3, 1]);
    expect(moveBefore([1, 2, 3], 9, 1)).toEqual([1, 2, 3]);
  });
});
