import styles from "./EmberForge.module.css";

// Fixed positions and timings, so the server and client render the same sparks.
const SPARKS = [
  { x: 44, dx: -40, t: 5.5, d: 0 },
  { x: 47, dx: 30, t: 6.5, d: 1.2 },
  { x: 50, dx: -10, t: 4.8, d: 2.6 },
  { x: 52, dx: 55, t: 7, d: 0.6 },
  { x: 55, dx: 15, t: 5.2, d: 3.4 },
  { x: 58, dx: -25, t: 6, d: 1.9 },
  { x: 49, dx: 70, t: 7.5, d: 4.1 },
  { x: 53, dx: -60, t: 6.8, d: 2.2 },
  { x: 18, dx: 20, t: 9, d: 3 },
  { x: 84, dx: -20, t: 8.5, d: 5 },
];

/**
 * Ember Forge's backdrop: soot-dark air, a breathing forge glow, an anvil and tongs
 * in silhouette with a hot seam of metal, and sparks rising from the anvil. Original
 * CSS and SVG.
 */
export function EmberForge() {
  return (
    <>
      <div className={styles.soot} />
      <div className={styles.heat} />
      <svg className={styles.forge} viewBox="0 0 1600 300" preserveAspectRatio="xMidYMax slice">
        <defs>
          <linearGradient id="forge-hot" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0" stopColor="#ff4f2e" stopOpacity="0" />
            <stop offset="0.5" stopColor="#ffb347" />
            <stop offset="1" stopColor="#ff4f2e" stopOpacity="0" />
          </linearGradient>
        </defs>
        {/* Anvil: horn, face, waist and foot. */}
        <path
          d="M640 170 C 690 168, 720 160, 740 150 L 980 150 L 980 180 L 920 186 C 905 196, 900 214, 906 236 L 950 250 L 950 268 L 690 268 L 690 250 L 734 236 C 740 214, 735 196, 720 186 L 700 182 C 680 180, 656 176, 640 170 Z"
          fill="#1f1511"
        />
        <rect x="780" y="146" width="160" height="3" fill="url(#forge-hot)" opacity="0.45" />
        {/* Tongs leaning on the anvil. */}
        <path d="M1010 268 L 1060 120 M1024 268 L 1068 124" stroke="#1f1511" strokeWidth="6" strokeLinecap="round" />
        <path d="M0 268 H1600 V300 H0 Z" fill="#160f0c" />
        <path d="M0 268 H1600" stroke="#ff6a3a" strokeOpacity="0.12" />
      </svg>
      {SPARKS.map((s, i) => (
        <span
          key={i}
          className={styles.spark}
          style={{
            left: `${s.x}%`,
            ["--dx" as string]: `${s.dx}px`,
            ["--t" as string]: `${s.t}s`,
            ["--d" as string]: `-${s.d}s`,
          }}
        />
      ))}
    </>
  );
}
