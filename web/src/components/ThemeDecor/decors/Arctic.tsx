import styles from "./Arctic.module.css";

/**
 * Arctic's backdrop: a pale sky with a slow aurora, faceted ice peaks along the
 * bottom and light snowfall. Original CSS and SVG.
 */
export function Arctic() {
  return (
    <>
      <div className={styles.sky} />
      <div className={styles.aurora} />
      <svg className={styles.peaks} viewBox="0 0 1600 400" preserveAspectRatio="xMidYMax slice">
        {/* Back range, then lit and shadowed facets of the front peaks. */}
        <path d="M0 260 L140 170 L260 230 L420 110 L560 220 L700 150 L860 240 L1000 120 L1160 230 L1320 140 L1480 220 L1600 170 V400 H0 Z" fill="#dde8f1" />
        <path d="M0 400 L0 300 L200 200 L360 320 L520 230 L700 340 L900 210 L1080 330 L1260 220 L1460 320 L1600 260 V400 Z" fill="#d6e3ee" />
        <path d="M200 200 L260 400 L0 400 L0 300 Z M520 230 L560 400 L360 400 L360 320 Z M900 210 L940 400 L700 400 L700 340 Z M1260 220 L1300 400 L1080 400 L1080 330 Z" fill="#e5eef5" />
        <path d="M0 400 C 400 370, 800 388, 1200 372 S 1500 380, 1600 376 V400 Z" fill="#e8f0f6" />
      </svg>
      <div className={styles.snow} />
    </>
  );
}
