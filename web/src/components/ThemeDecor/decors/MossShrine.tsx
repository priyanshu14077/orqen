import styles from "./MossShrine.module.css";

// Fixed positions and timings, so the server and client render the same fireflies.
const FIREFLIES = [
  { x: 6, y: 70, t: 9, d: 0 },
  { x: 14, y: 46, t: 12, d: 3 },
  { x: 23, y: 82, t: 10, d: 6 },
  { x: 38, y: 64, t: 14, d: 2 },
  { x: 52, y: 88, t: 11, d: 8 },
  { x: 63, y: 58, t: 13, d: 4 },
  { x: 74, y: 78, t: 9, d: 7 },
  { x: 84, y: 40, t: 12, d: 1 },
  { x: 92, y: 66, t: 10, d: 5 },
  { x: 97, y: 86, t: 15, d: 9 },
];

/** A tall cedar: a trunk and stacked, drooping tiers. */
function cedar(x: number, base: number, h: number) {
  const w = h * 0.22;
  const tiers = [0, 1, 2, 3, 4].map((i) => {
    const top = base - h + (i * h) / 5.5;
    const spread = w * (0.45 + i * 0.16);
    return `M${x} ${top} Q${x + spread * 0.4} ${top + h / 10} ${x + spread} ${top + h / 4.2} L${x - spread} ${top + h / 4.2} Q${x - spread * 0.4} ${top + h / 10} ${x} ${top} Z`;
  });
  return `M${x - 4} ${base} L${x - 3} ${base - h * 0.3} L${x + 3} ${base - h * 0.3} L${x + 4} ${base} Z ${tiers.join(" ")}`;
}

/**
 * Moss Shrine's backdrop: cedar silhouettes framing the page, a stone lantern on a
 * mossy step, drifting mist and slow fireflies. Original CSS and SVG.
 */
export function MossShrine() {
  return (
    <>
      <div className={styles.forest} />
      <svg className={styles.trees} viewBox="0 0 1600 1000" preserveAspectRatio="xMidYMax slice">
        <g fill="#0f1c13">
          <path d={cedar(60, 1000, 820)} />
          <path d={cedar(190, 1000, 640)} />
          <path d={cedar(1420, 1000, 700)} />
          <path d={cedar(1550, 1000, 880)} />
        </g>
        <g fill="#122117">
          <path d={cedar(300, 1000, 420)} />
          <path d={cedar(1300, 1000, 460)} />
        </g>
        {/* A stone lantern on a mossy step, faintly lit. */}
        <g transform="translate(1180 860)" opacity="0.8">
          <rect x="-70" y="110" width="140" height="30" rx="6" fill="#16271a" />
          <rect x="-60" y="104" width="120" height="10" rx="5" fill="#25401f" />
          <rect x="-10" y="40" width="20" height="64" fill="#172419" />
          <rect x="-26" y="10" width="52" height="34" rx="3" fill="#172419" />
          <rect x="-11" y="18" width="22" height="18" fill="#e4c15e" opacity="0.18" />
          <path d="M-40 12 L0 -14 L40 12 Z" fill="#1a2a1c" />
          <circle cx="0" cy="-18" r="5" fill="#1a2a1c" />
        </g>
      </svg>
      <div className={styles.mist} />
      {FIREFLIES.map((f, i) => (
        <span
          key={i}
          className={styles.firefly}
          style={{
            left: `${f.x}%`,
            top: `${f.y}%`,
            ["--t" as string]: `${f.t}s`,
            ["--d" as string]: `-${f.d}s`,
          }}
        />
      ))}
    </>
  );
}
