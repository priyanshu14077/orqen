import { describe, expect, it } from "vitest";

import type { Standings } from "@/lib/api/types";

import { newAccepts, problemHref, toRows } from "./board";

const CONTEST = "00000000-0000-4000-8000-000000000001";
const PROBLEM = "00000000-0000-4000-8000-0000000000aa";

const cell = (label: string, over: Partial<Standings["rows"][number]["cells"][number]> = {}) => ({
  label,
  best_score: null,
  submits: 0,
  rejected: 0,
  accepted: false,
  accepted_minute: null,
  ...over,
});

const standings = (rows: Standings["rows"]): Standings => ({
  contest_id: CONTEST,
  phase: "running",
  starts_at: "2026-12-01T12:00:00Z",
  ends_at: "2026-12-01T15:00:00Z",
  penalty_minutes: 20,
  server_now: "2026-12-01T13:00:00Z",
  problems: [],
  rows,
});

describe("problemHref", () => {
  it("sends contest submits while running, practice after, and nothing before", () => {
    expect(problemHref(CONTEST, PROBLEM, "running")).toBe(`/p/${PROBLEM}/submit?contest=${CONTEST}`);
    expect(problemHref(CONTEST, PROBLEM, "ended")).toBe(`/p/${PROBLEM}/submit`);
    expect(problemHref(CONTEST, PROBLEM, "upcoming")).toBeUndefined();
  });
});

describe("toRows", () => {
  const board = standings([
    { rank: 1, handle: "amy", you: false, solved: 1, penalty: 40, cells: [cell("A", { best_score: 100, submits: 2, rejected: 1, accepted: true, accepted_minute: 20 }), cell("B")] },
    { rank: 1, handle: "zed", you: true, solved: 1, penalty: 40, cells: [cell("A", { best_score: 100, submits: 1, accepted: true, accepted_minute: 40 }), cell("B", { best_score: 62.5, submits: 3, rejected: 3 })] },
    { rank: 3, handle: "kim", you: false, solved: 0, penalty: 0, cells: [cell("A"), cell("B")] },
  ]);

  it("marks rows that share a rank as tied and keeps the server's order", () => {
    expect(toRows(board).map((r) => [r.handle, r.rank, r.tie, r.you])).toEqual([
      ["amy", 1, true, false],
      ["zed", 1, true, true],
      ["kim", 3, false, false],
    ]);
  });

  it("draws accepts with their minute and rejects, and failures with attempts and best", () => {
    const [amy, zed, kim] = toRows(board);
    expect(amy.cells).toEqual([{ state: "accepted", minute: 20, rejected: 1 }, { state: "none" }]);
    expect(zed.cells[1]).toEqual({ state: "rejected", attempts: 3, best: 62.5 });
    expect(kim.cells).toEqual([{ state: "none" }, { state: "none" }]);
  });

  it("finds accepts that are new since the last refresh", () => {
    const before = toRows(standings([board.rows[2]]));
    const after = toRows(board);
    expect([...newAccepts(before, after)].sort()).toEqual(["amy:0", "zed:0"]);
    expect(newAccepts(after, after).size).toBe(0);
  });
});
