import styles from "./ThemeDecor.module.css";

// Fixed positions, sizes and timings, so the server and client render the same petals.
const PETALS = [
  { x: 6, d: 0, s: 1, t: 19 },
  { x: 17, d: 7, s: 0.7, t: 23 },
  { x: 29, d: 3, s: 0.9, t: 21 },
  { x: 41, d: 11, s: 0.6, t: 26 },
  { x: 54, d: 5, s: 1.1, t: 18 },
  { x: 66, d: 14, s: 0.8, t: 24 },
  { x: 77, d: 2, s: 0.65, t: 22 },
  { x: 88, d: 9, s: 0.95, t: 20 },
  { x: 95, d: 16, s: 0.75, t: 25 },
];

/**
 * Studio Dusk's backdrop: a dusk sky, a striped low sun, layered hills, a halftone
 * wash and drifting petals. Original CSS and SVG; decorative only, so it is hidden
 * from assistive tech and from every other theme, and never takes pointer events.
 */
export function ThemeDecor() {
  return (
    <div className={styles.decor} aria-hidden="true">
      <div className={styles.sky} />
      <div className={styles.halftone} />
      <svg className={styles.horizon} viewBox="0 0 1600 420" preserveAspectRatio="xMidYMax slice">
        <defs>
          <linearGradient id="dusk-sun" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#ffd39a" />
            <stop offset="0.55" stopColor="#ff9a8a" />
            <stop offset="1" stopColor="#ff6fae" />
          </linearGradient>
          <mask id="dusk-sun-cuts">
            <rect width="1600" height="420" fill="white" />
            {[0, 1, 2, 3, 4, 5].map((i) => (
              <rect key={i} x="0" y={250 + i * 22} width="1600" height={3 + i * 2} fill="black" />
            ))}
          </mask>
        </defs>
        {/* Faint enough that dim text over it keeps 4.5:1. */}
        <circle cx="1180" cy="330" r="190" fill="url(#dusk-sun)" mask="url(#dusk-sun-cuts)" opacity="0.22" />
        <path
          d="M0 330 C 180 270, 320 300, 470 280 S 760 230, 900 285 S 1180 300, 1320 262 S 1520 250, 1600 275 V420 H0 Z"
          fill="#24163a"
        />
        <path
          d="M0 372 C 220 340, 390 360, 560 345 S 880 320, 1060 352 S 1400 350, 1600 336 V420 H0 Z"
          fill="#1d1230"
        />
        <path d="M0 400 C 300 386, 600 396, 900 390 S 1400 384, 1600 392 V420 H0 Z" fill="#150d24" />
      </svg>
      <div className={styles.petals}>
        {PETALS.map((p, i) => (
          <svg
            key={i}
            className={styles.petal}
            viewBox="0 0 20 20"
            style={{
              left: `${p.x}%`,
              animationDelay: `-${p.d}s`,
              animationDuration: `${p.t}s`,
              ["--petal-scale" as string]: p.s,
            }}
          >
            <path d="M10 1 C 15 5, 17 11, 10 19 C 3 11, 5 5, 10 1 Z M10 1 L 10 6" fill="#ffb3d4" stroke="#ff8fc1" strokeWidth="0.6" />
          </svg>
        ))}
      </div>
    </div>
  );
}
