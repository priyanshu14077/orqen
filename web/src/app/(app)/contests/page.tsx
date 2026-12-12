import type { Metadata } from "next";
import Link from "next/link";

import { Reveal } from "@/components";
import type { ContestPhase, ContestSummary } from "@/lib/api/types";
import { gateway } from "@/lib/server/gateway";

import styles from "./page.module.css";

export const metadata: Metadata = { title: "contests" };

const ORDER: Record<ContestPhase, number> = { running: 0, upcoming: 1, ended: 2 };

const when = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
  });

/** Published contests: running first, then upcoming, then past. Times are UTC. */
export default async function ContestsPage() {
  const contests = await gateway<ContestSummary[]>("/v1/contests");
  const sorted = [...contests].sort((a, b) => ORDER[a.phase] - ORDER[b.phase]);
  return (
    <div className={styles.page}>
      <section className={styles.hero}>
        <div className={styles.kicker}>ranked ICPC-style</div>
        <h1 className={styles.h1}>Contests</h1>
      </section>
      <div role="table" aria-label="contests">
        <div className={styles.head} role="row">
          <span role="columnheader">contest</span>
          <span role="columnheader">phase</span>
          <span role="columnheader">starts (utc)</span>
          <span role="columnheader">ends (utc)</span>
          <span role="columnheader" className={styles.right}>problems</span>
        </div>
        {sorted.map((c, i) => (
          <Reveal key={c.contest_id} delayMs={i * 40}>
            <Link href={`/c/${c.contest_id}/standings`} className={styles.row} role="row">
              <span role="cell">
                <span className={styles.title}>{c.title}</span> <span className={styles.dim}>{c.slug}</span>
              </span>
              <span role="cell" className={styles[c.phase]}>{c.phase}</span>
              <span role="cell" className={styles.dim}>{when(c.starts_at)}</span>
              <span role="cell" className={styles.dim}>{when(c.ends_at)}</span>
              <span role="cell" className={styles.right}>{c.phase === "upcoming" ? "—" : c.problems}</span>
            </Link>
          </Reveal>
        ))}
      </div>
      <div className={styles.foot}>
        {contests.length === 0 ? "No contests yet." : "Open a contest for its problems and standings."}
      </div>
    </div>
  );
}
