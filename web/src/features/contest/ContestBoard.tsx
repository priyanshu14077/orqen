"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";

import { Countdown, StandingsHeader, StandingsRow } from "@/components";
import { useFlip } from "@/hooks/useFlip";
import { useInterval } from "@/hooks/useInterval";
import type { Contest, Standings } from "@/lib/api/types";

import { columns, newAccepts, problemHref, toRows } from "./board";
import styles from "./ContestBoard.module.css";

type Props = { contest: Contest; standings: Standings };

/** How often a running contest's board reloads its standings from the server. */
const REFRESH_MS = 15_000;

function duration(startsAt: string, endsAt: string): string {
  const minutes = Math.round((Date.parse(endsAt) - Date.parse(startsAt)) / 60_000);
  const d = Math.floor(minutes / 1440);
  const h = Math.floor((minutes % 1440) / 60);
  const m = minutes % 60;
  return [d && `${d}d`, h && `${h}h`, m && `${m}m`].filter(Boolean).join("") || "0m";
}

/**
 * Scoreboard (route /c/:id/standings), ICPC-style: most problems accepted first, then
 * the lowest penalty. The server ranks; this draws the rows, counts down on the
 * server's clock, and re-renders the page every few seconds while the contest runs so
 * new accepts flash and moved rows slide into place.
 */
export function ContestBoard({ contest, standings }: Props) {
  const router = useRouter();
  const [offset] = useState(() => Date.parse(standings.server_now) - Date.now());
  const rows = useMemo(() => toRows(standings), [standings]);
  const [flash, setFlash] = useState<Set<string>>(new Set());
  const previous = useRef(rows);
  const tableRef = useRef<HTMLDivElement>(null);

  useInterval(() => router.refresh(), standings.phase === "running" ? REFRESH_MS : null);

  useEffect(() => {
    const fresh = newAccepts(previous.current, rows);
    previous.current = rows;
    if (fresh.size === 0) return;
    // A refresh brought new accepts: flash them once.
    setFlash(fresh);
    const t = setTimeout(() => setFlash(new Set()), 900);
    return () => clearTimeout(t);
  }, [rows]);

  const drawn = rows.map((r) => ({
    ...r,
    cells: r.cells.map((c, i) => (c.state === "accepted" ? { ...c, flash: flash.has(`${r.handle}:${i}`) } : c)),
  }));
  useFlip(tableRef, rows.map((r) => r.handle).join(","));

  const { phase } = standings;
  const clock =
    phase === "upcoming"
      ? { at: contest.starts_at, label: "starts in" }
      : { at: contest.ends_at, label: "remaining" };

  return (
    <div className={styles.view}>
      <div className={styles.head}>
        <div>
          <div className={styles.dim}>
            <Link href="/contests" className={styles.back}>
              contests
            </Link>{" "}
            / {contest.slug} · {phase}
          </div>
          <h1 className={styles.title}>{contest.title}</h1>
          <div className={styles.dim}>
            {contest.problems.length} problems · {duration(contest.starts_at, contest.ends_at)} · {rows.length} agents ·
            rank by solved ↓, then penalty ↑ ({contest.penalty_minutes}m per rejected submit before the accept)
          </div>
        </div>
        <span className={styles.fill} />
        <Countdown
          endsAt={Date.parse(clock.at)}
          serverOffsetMs={offset}
          label={clock.label}
          finishedLabel="finished"
        />
      </div>
      {contest.problems.length > 0 && (
        <ol className={styles.problems} aria-label="problems">
          {contest.problems.map((p) => {
            const href = problemHref(contest.contest_id, p.problem_id, phase);
            return (
              <li key={p.problem_id}>
                <span className={styles.letter}>{p.label}</span>{" "}
                {href ? (
                  <Link href={href} className={styles.problem}>
                    {p.title}
                  </Link>
                ) : (
                  p.title
                )}
              </li>
            );
          })}
        </ol>
      )}
      <div className={styles.table} ref={tableRef} role="table" aria-label="standings">
        <StandingsHeader problems={columns(contest)} />
        {drawn.map((r) => (
          <StandingsRow key={r.handle} row={r} />
        ))}
      </div>
      <div className={styles.foot}>
        {phase === "upcoming"
          ? "The problems open when the contest starts."
          : rows.length === 0
            ? "No submits yet. Open a problem above and submit to get on the board."
            : "+n accepted after n rejected submits, with the minute of the accept · −n rejected submits · ⇅ tied"}
      </div>
    </div>
  );
}
