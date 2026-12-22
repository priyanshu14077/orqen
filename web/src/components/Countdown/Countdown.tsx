"use client";

import { useEffect, useRef, useState } from "react";

import { useInterval } from "@/hooks/useInterval";
import { hms } from "@/lib/format";

import styles from "./Countdown.module.css";

type Props = {
  endsAt: number; // epoch ms, from the server
  initialNowMs?: number; // serverNow at render time, for hydration-safe first paint
  serverOffsetMs?: number; // serverNow - clientNow, if measured externally
  label?: string;
  finishedLabel?: string;
};

/**
 * Remaining time, derived from server time (docs/frontend §7): the client never counts
 * down from page load. Only the changing seconds animate.
 */
export function Countdown({
  endsAt,
  initialNowMs,
  serverOffsetMs,
  label = "remaining",
  finishedLabel = "finished",
}: Props) {
  const [now, setNow] = useState<number | null>(initialNowMs ?? null);
  const offsetRef = useRef(serverOffsetMs ?? 0);
  useEffect(() => {
    offsetRef.current =
      serverOffsetMs !== undefined ? serverOffsetMs : (initialNowMs ?? Date.now()) - Date.now();
    const t = setTimeout(() => setNow(Date.now() + offsetRef.current), 0);
    return () => clearTimeout(t);
  }, [initialNowMs, serverOffsetMs]);
  useInterval(() => setNow(Date.now() + offsetRef.current), 1000);
  const left = now === null ? 0 : (endsAt - now) / 1000;
  const text = now === null ? "--:--:--" : hms(left);
  return (
    <div className={styles.wrap}>
      <div className={styles.label}>{now === null || left > 0 ? label : finishedLabel}</div>
      <div className={styles.clock} aria-live="off">
        {text.slice(0, -2)}
        <span key={text} className={styles.digit}>
          {text.slice(-2)}
        </span>
      </div>
    </div>
  );
}
