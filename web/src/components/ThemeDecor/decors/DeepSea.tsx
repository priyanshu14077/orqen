import type { CSSProperties } from "react";

import styles from "./DeepSea.module.css";

// Fixed positions and timings, so the server and client render the same bubbles.
const BUBBLES = [
  { x: 8, d: 0, s: 1, t: 16 },
  { x: 21, d: 6, s: 0.6, t: 21 },
  { x: 37, d: 11, s: 0.8, t: 18 },
  { x: 58, d: 3, s: 0.5, t: 23 },
  { x: 71, d: 9, s: 1.2, t: 17 },
  { x: 86, d: 14, s: 0.7, t: 20 },
  { x: 94, d: 5, s: 0.9, t: 19 },
];

/** A bell with trailing tendrils, lit from inside. */
function Jelly({ id, style }: { id: string; style: CSSProperties }) {
  return (
    <svg className={styles.jelly} style={style} viewBox="0 0 60 110">
      <defs>
        <radialGradient id={id} cx="0.5" cy="0.35" r="0.65">
          <stop offset="0" stopColor="#c8fbff" />
          <stop offset="0.6" stopColor="#3ad7ee" stopOpacity="0.6" />
          <stop offset="1" stopColor="#2fe3bf" stopOpacity="0.1" />
        </radialGradient>
      </defs>
      <path d="M4 34 C 4 10, 56 10, 56 34 C 48 30, 40 36, 30 32 C 20 36, 12 30, 4 34 Z" fill={`url(#${id})`} />
      {[12, 22, 30, 38, 48].map((x, i) => (
        <path
          key={x}
          d={`M${x} 33 C ${x - 5} 55, ${x + 6} 70, ${x - 2} ${88 + (i % 2) * 14}`}
          stroke="#7fe9f5"
          strokeWidth="0.9"
          fill="none"
          opacity="0.55"
        />
      ))}
    </svg>
  );
}

/**
 * Deep Sea's backdrop: dark water, faint light shafts, twinkling plankton, two
 * drifting jellyfish and rising bubbles. Original CSS and SVG.
 */
export function DeepSea() {
  return (
    <>
      <div className={styles.water} />
      <div className={styles.rays} />
      <div className={styles.plankton} />
      <Jelly id="sea-bell-a" style={{ left: "6%", top: "52%" }} />
      <Jelly id="sea-bell-b" style={{ right: "9%", top: "30%" }} />
      {BUBBLES.map((b, i) => (
        <span
          key={i}
          className={styles.bubble}
          style={{
            left: `${b.x}%`,
            animationDelay: `-${b.d}s`,
            animationDuration: `${b.t}s`,
            ["--s" as string]: b.s,
          }}
        />
      ))}
    </>
  );
}
