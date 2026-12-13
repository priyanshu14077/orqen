import styles from "./NeonGrid.module.css";

/**
 * Neon Grid's backdrop: a starfield, a wireframe mountain ridge on a glowing horizon,
 * and a perspective grid floor that rolls toward the viewer. Original CSS and SVG.
 */
export function NeonGrid() {
  return (
    <>
      <div className={styles.sky} />
      <div className={styles.stars} />
      <svg className={styles.ridge} viewBox="0 0 1600 120" preserveAspectRatio="none">
        <polyline
          points="0,120 90,84 160,102 260,40 330,90 420,62 520,108 640,70 700,88 820,22 900,80 980,58 1080,104 1180,48 1260,92 1360,66 1450,100 1530,74 1600,120"
          fill="#0a0522"
          stroke="#ff4fd8"
          strokeWidth="1.5"
          strokeLinejoin="bevel"
        />
        <path
          d="M260 40 L300 120 M820 22 L790 120 M820 22 L860 120 M1180 48 L1150 120"
          fill="none"
          stroke="#34e7ff"
          strokeWidth="0.8"
          opacity="0.6"
        />
      </svg>
      <div className={styles.horizon} />
      <div className={styles.floor}>
        <div className={styles.plane} />
      </div>
    </>
  );
}
