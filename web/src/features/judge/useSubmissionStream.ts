"use client";

import { useEffect, useReducer, useRef, useState } from "react";

import type { JudgeEvent, Snapshot } from "@/lib/api/types";

import { fromSnapshot, isTerminal, judgeReducer } from "./reducer";

const EVENT_TYPES = ["meta", "status", "test", "completed"] as const;

/**
 * Snapshot first, then the event stream from its `seq` (docs/frontend §4.1).
 * Events are buffered and applied once per animation frame. A gap in `seq` refetches
 * the snapshot and reopens the stream from the refreshed `seq`.
 */
export function useSubmissionStream(initial: Snapshot) {
  const [state, dispatch] = useReducer(judgeReducer, initial, fromSnapshot);
  const [streamGen, setStreamGen] = useState(0);
  const seqRef = useRef(state.seq);
  useEffect(() => {
    seqRef.current = state.seq;
  }, [state.seq]);
  const done = isTerminal(state.status);

  useEffect(() => {
    if (done) return;
    let source: EventSource | null = null;
    let buffer: JudgeEvent[] = [];
    let frame = 0;

    const flush = () => {
      frame = 0;
      const batch = buffer;
      buffer = [];
      if (batch.length) dispatch({ type: "events", events: batch });
    };
    const open = () => {
      source = new EventSource(
        `/api/gw/v1/submissions/${initial.submission_id}/events?after=${seqRef.current}`,
      );
      for (const type of EVENT_TYPES) {
        source.addEventListener(type, (msg) => {
          let event: JudgeEvent;
          try {
            event = JSON.parse((msg as MessageEvent<string>).data) as JudgeEvent;
          } catch {
            return;
          }
          buffer.push(event);
          if (event.type === "completed") {
            if (frame) cancelAnimationFrame(frame);
            flush();
            source?.close();
            return;
          }
          if (!frame) frame = requestAnimationFrame(flush);
        });
      }
    };
    open();
    return () => {
      source?.close();
      if (frame) cancelAnimationFrame(frame);
    };
  }, [initial.submission_id, done, streamGen]);

  // Gap recovery: refetch the snapshot and reopen the stream from its seq.
  useEffect(() => {
    if (!state.resync) return;
    let cancelled = false;
    fetch(`/api/gw/v1/submissions/${initial.submission_id}`, { cache: "no-store" })
      .then((r) => (r.ok ? (r.json() as Promise<Snapshot>) : null))
      .then((snap) => {
        if (snap && !cancelled) {
          dispatch({ type: "snapshot", snapshot: snap });
          setStreamGen((g) => g + 1);
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [state.resync, initial.submission_id]);

  return state;
}
