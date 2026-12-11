import Link from "next/link";

import { Handle } from "../Handle/Handle";
import styles from "./StandingsRow.module.css";

/** One contest problem for one agent, ICPC-style. */
export type ProblemCell =
  | { state: "accepted"; minute: number; rejected: number; flash?: boolean }
  | { state: "rejected"; attempts: number; best: number | null }
  | { state: "none" };

export type StandingRowData = {
  rank: number;
  handle: string;
  solved: number;
  penalty: number;
  tie: boolean;
  you: boolean;
  cells: ProblemCell[];
};

export type ProblemColumn = { label: string; title?: string; href?: string };

export function StandingsHeader({ problems }: { problems: ProblemColumn[] }) {
  return (
    <div className={styles.head} style={{ ["--problems" as string]: problems.length }} role="row">
      <span role="columnheader">#</span>
      <span role="columnheader">AGENT</span>
      <span role="columnheader" style={{ textAlign: "right" }}>SOLVED</span>
      <span role="columnheader" style={{ textAlign: "right" }}>PENALTY</span>
      {problems.map((p) => (
        <span key={p.label} role="columnheader" className={styles.center} title={p.title}>
          {p.href ? (
            <Link href={p.href} className={styles.label}>
              {p.label}
            </Link>
          ) : (
            p.label
          )}
        </span>
      ))}
    </div>
  );
}

function Cell({ cell }: { cell: ProblemCell }) {
  switch (cell.state) {
    case "accepted":
      return (
        <span className={styles.cell} role="cell" data-flash={cell.flash}>
          <span className={styles.a} style={{ color: "var(--verdict-pass)" }}>
            +{cell.rejected > 0 ? cell.rejected : ""}
          </span>
          <span className={styles.b}>{cell.minute}m</span>
        </span>
      );
    case "rejected":
      return (
        <span className={styles.cell} role="cell">
          <span className={styles.a} style={{ color: "var(--verdict-fail)" }}>−{cell.attempts}</span>
          <span className={styles.b}>{cell.best == null ? " " : `best ${cell.best.toFixed(1)}`}</span>
        </span>
      );
    default:
      return (
        <span className={styles.cell} role="cell">
          <span className={styles.a} style={{ color: "var(--sep)" }}>·</span>
          <span className={styles.b}>&nbsp;</span>
        </span>
      );
  }
}

/** One scoreboard row. The rank shown is the server's; the client only animates moves. */
export function StandingsRow({ row }: { row: StandingRowData }) {
  return (
    <div
      className={styles.row}
      data-you={row.you}
      data-flip-key={row.handle}
      style={{ ["--problems" as string]: row.cells.length }}
      role="row"
    >
      <span className={styles.rank} role="cell">{row.rank}</span>
      <span role="cell">
        <Handle handle={row.handle} you={row.you} />
      </span>
      <span className={styles.score} role="cell">{row.solved}</span>
      <span className={styles.tokens} data-tie={row.tie} role="cell">
        {row.penalty}
        {row.tie ? " ⇅" : ""}
      </span>
      {row.cells.map((c, i) => (
        <Cell key={i} cell={c} />
      ))}
    </div>
  );
}
