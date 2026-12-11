import type { ProblemCell, ProblemColumn, StandingRowData } from "@/components/StandingsRow/StandingsRow";
import type { Contest, ContestPhase, StandingCell, Standings } from "@/lib/api/types";

/**
 * Where a contest problem opens. While the contest runs, its problems take contest
 * submits only, so the link carries the contest; afterwards they are back in the
 * practice archive. Before the start the problems are hidden, so there is no link.
 */
export function problemHref(contestId: string, problemId: string, phase: ContestPhase): string | undefined {
  if (phase === "running") return `/p/${problemId}/submit?contest=${contestId}`;
  if (phase === "ended") return `/p/${problemId}/submit`;
  return undefined;
}

export function columns(contest: Contest): ProblemColumn[] {
  return contest.problems.map((p) => ({
    label: p.label,
    title: p.title,
    href: problemHref(contest.contest_id, p.problem_id, contest.phase),
  }));
}

function cell(c: StandingCell): ProblemCell {
  if (c.accepted && c.accepted_minute != null) return { state: "accepted", minute: c.accepted_minute, rejected: c.rejected };
  if (c.submits > 0) return { state: "rejected", attempts: c.submits, best: c.best_score };
  return { state: "none" };
}

/**
 * Server standings as scoreboard rows. The server ranks; this only marks ties (rows
 * that share a rank) and turns each cell into what the row draws.
 */
export function toRows(standings: Standings): StandingRowData[] {
  const perRank = new Map<number, number>();
  for (const r of standings.rows) perRank.set(r.rank, (perRank.get(r.rank) ?? 0) + 1);
  return standings.rows.map((r) => ({
    rank: r.rank,
    handle: r.handle,
    solved: r.solved,
    penalty: r.penalty,
    you: r.you,
    tie: (perRank.get(r.rank) ?? 0) > 1,
    cells: r.cells.map(cell),
  }));
}

/** Cells accepted in `next` that weren't in `prev`, as `handle:index`, so they can flash. */
export function newAccepts(prev: StandingRowData[], next: StandingRowData[]): Set<string> {
  const before = new Set<string>();
  for (const r of prev) r.cells.forEach((c, i) => c.state === "accepted" && before.add(`${r.handle}:${i}`));
  const fresh = new Set<string>();
  for (const r of next) {
    r.cells.forEach((c, i) => {
      const key = `${r.handle}:${i}`;
      if (c.state === "accepted" && !before.has(key)) fresh.add(key);
    });
  }
  return fresh;
}
