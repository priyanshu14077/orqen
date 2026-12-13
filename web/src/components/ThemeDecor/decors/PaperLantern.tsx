import styles from "./PaperLantern.module.css";

/** One paper lantern on its cord: caps, a ribbed body and a soft inner glow. */
function Lantern({ cord }: { cord: number }) {
  return (
    <svg className={styles.lantern} viewBox={`0 0 40 ${cord + 64}`}>
      <defs>
        <radialGradient id={`lantern-glow-${cord}`} cx="0.5" cy="0.55" r="0.55">
          <stop offset="0" stopColor="#ffd9a8" stopOpacity="0.55" />
          <stop offset="1" stopColor="#c8401f" stopOpacity="0.3" />
        </radialGradient>
      </defs>
      <line x1="20" y1="0" x2="20" y2={cord} stroke="#4a3a2a" strokeWidth="0.8" opacity="0.35" />
      <g transform={`translate(0 ${cord})`}>
        <rect x="13" y="0" width="14" height="4" rx="1" fill="#2a2018" opacity="0.35" />
        <ellipse cx="20" cy="28" rx="17" ry="24" fill={`url(#lantern-glow-${cord})`} />
        {[-10, -4, 2, 8].map((dy) => (
          <path key={dy} d={`M5 ${28 + dy} Q20 ${31 + dy} 35 ${28 + dy}`} stroke="#8a2a14" strokeWidth="0.6" fill="none" opacity="0.3" />
        ))}
        <rect x="13" y="51" width="14" height="4" rx="1" fill="#2a2018" opacity="0.35" />
        <line x1="20" y1="55" x2="20" y2="63" stroke="#8a2a14" strokeWidth="1.4" opacity="0.3" />
      </g>
    </svg>
  );
}

/**
 * Paper Lantern's backdrop: rice paper, ink-wash hills under a seal-red sun, and three
 * lanterns that sway on their cords. Original CSS and SVG.
 */
export function PaperLantern() {
  return (
    <>
      <div className={styles.paper} />
      <svg className={styles.hills} viewBox="0 0 1600 400" preserveAspectRatio="xMidYMax slice">
        <circle cx="1220" cy="150" r="70" fill="#b0351d" opacity="0.1" />
        <path
          d="M0 260 C 120 200, 220 230, 330 170 C 420 120, 470 180, 560 210 S 760 160, 860 200 S 1060 250, 1200 210 S 1450 180, 1600 230 V400 H0 Z"
          fill="#1a140e"
          opacity="0.035"
        />
        <path
          d="M0 320 C 160 280, 300 310, 420 270 S 640 250, 760 300 S 1000 320, 1140 280 S 1420 270, 1600 300 V400 H0 Z"
          fill="#1a140e"
          opacity="0.05"
        />
        <path d="M0 370 C 300 350, 520 372, 800 360 S 1300 352, 1600 366 V400 H0 Z" fill="#1a140e" opacity="0.06" />
      </svg>
      <div className={styles.lanterns}>
        <Lantern cord={30} />
        <Lantern cord={70} />
        <Lantern cord={44} />
      </div>
    </>
  );
}
