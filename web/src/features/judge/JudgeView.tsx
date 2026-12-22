"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import {
  Button,
  CountUp,
  Kbd,
  LiveRegion,
  LogHeader,
  LogRow,
  MetaRow,
  PipelineBreadcrumb,
  StatusBar,
  VerdictLabel,
} from "@/components";
import type { ToolCall } from "@/components/LogRow/LogRow";
import { useInterval } from "@/hooks/useInterval";
import { useStickToBottom } from "@/hooks/useStickToBottom";
import { api } from "@/lib/client/api";
import type { Snapshot, TestEvent, TestStep, Verdict } from "@/lib/api/types";
import { compactTokens, int, VERDICTS } from "@/lib/format";

import styles from "./JudgeView.module.css";
import { isTerminal, summarize } from "./reducer";
import { useSubmissionStream } from "./useSubmissionStream";

type Props = { snapshot: Snapshot; handle: string };

const REPLAY_MS = 140;

function toToolCall(step: TestStep): ToolCall {
  const d = step.detail as Record<string, unknown>;
  if (step.kind === "tool_call") {
    const input = d.input !== undefined ? JSON.stringify(d.input) : "";
    const result = step.ok
      ? d.output !== undefined
        ? JSON.stringify(d.output)
        : "ok"
      : String(d.error ?? "error");
    return {
      step: step.seq,
      tMs: step.latency_ms,
      call: `${step.tool_name ?? "tool"}(${input})`,
      result,
      tokens: 0,
      failed: !step.ok,
    };
  }
  if (step.kind === "program") {
    const stdout = typeof d.stdout === "string" ? d.stdout.trim() : "";
    const result = step.ok
      ? stdout
        ? `stdout: ${stdout}`
        : "ok"
      : String(d.error ?? "error");
    return {
      step: step.seq,
      tMs: step.latency_ms,
      call: "solve()",
      result,
      tokens: 0,
      failed: !step.ok,
    };
  }
  const tokens = Number(d.input_tokens ?? 0) + Number(d.output_tokens ?? 0);
  const toolCalls = Array.isArray(d.tool_calls) && d.tool_calls.length > 0 ? ` → ${d.tool_calls.join(", ")}` : "";
  const result = step.ok ? `${String(d.stop_reason ?? "ok")}${toolCalls}` : String(d.error ?? "error");
  return {
    step: step.seq,
    tMs: step.latency_ms,
    call: "model_call",
    result,
    tokens: Number.isFinite(tokens) ? tokens : 0,
    failed: !step.ok,
  };
}

/** Live judging (route /s/:id): breadcrumb, append-only log, summary, status bar. */
export function JudgeView({ snapshot, handle }: Props) {
  const state = useSubmissionStream(snapshot);
  const [open, setOpen] = useState<Record<number, boolean>>({});
  const [replay, setReplay] = useState<number | null>(null);
  const [steps, setSteps] = useState<TestStep[] | null>(null);
  const logRef = useRef<HTMLDivElement>(null);

  const events = replay === null ? state.events : state.events.slice(0, replay);
  const stick = useStickToBottom(logRef, events.length);
  useInterval(
    () => setReplay((n) => (n === null || n >= state.events.length ? null : n + 1)),
    replay === null ? null : REPLAY_MS,
  );

  const sum = summarize({ ...state, events });
  const status = replay === null ? state.status : events.reduce((s, e) => (e.type === "status" ? e.status : s), "QUEUED");
  const done = replay === null && isTerminal(state.status);
  const completed = replay === null ? state.completed : null;

  const tests = events.filter((e): e is TestEvent => e.type === "test");
  const meta = events.filter((e) => e.type === "meta");
  const sampleTestCount = tests.filter((t) => t.kind === "sample" && t.steps > 0).length;
  const expandable = tests.filter((t) => t.steps > 0);
  const allOpen = expandable.length > 0 && expandable.every((t) => open[t.seq]);

  useEffect(() => {
    if (sampleTestCount === 0 && !done) return;
    let cancelled = false;
    void api<TestStep[]>(`v1/submissions/${snapshot.submission_id}/steps`).then((res) => {
      if (!cancelled && res.ok) setSteps(res.data);
    });
    return () => {
      cancelled = true;
    };
  }, [snapshot.submission_id, sampleTestCount, done]);

  const callsByAttempt = new Map<string, ToolCall[]>();
  const callsLatest = new Map<string, ToolCall[]>();
  const latestAttempt = new Map<string, number>();
  for (const s of steps ?? []) {
    const tc = toToolCall(s);
    const key = `${s.test_case_id}:${s.attempt}`;
    const list = callsByAttempt.get(key) ?? [];
    list.push(tc);
    callsByAttempt.set(key, list);

    const prev = latestAttempt.get(s.test_case_id) ?? 0;
    if (s.attempt > prev) {
      latestAttempt.set(s.test_case_id, s.attempt);
      callsLatest.set(s.test_case_id, [tc]);
    } else if (s.attempt === prev) {
      callsLatest.get(s.test_case_id)!.push(tc);
    }
  }

  const toggleAll = () => {
    stick.release();
    setOpen(Object.fromEntries(expandable.map((t) => [t.seq, !allOpen])));
  };
  const startReplay = () => {
    setOpen({});
    setReplay(0);
    stick.stick();
  };

  // [e] expand all, [r] replay. The listener reads the latest handlers through a ref.
  const keys = useRef({ toggleAll, startReplay, done });
  useEffect(() => {
    keys.current = { toggleAll, startReplay, done };
  });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName) || e.metaKey || e.ctrlKey) return;
      if (e.key === "e") keys.current.toggleAll();
      if (e.key === "r" && keys.current.done) keys.current.startReplay();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const first = events[0]?.ts;
  const last = completed?.ts ?? events.at(-1)?.ts;
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    if (done || !first) return;
    const t = setTimeout(() => setNow(Date.now()), 0);
    return () => clearTimeout(t);
  }, [done, first]);
  useInterval(() => setNow(Date.now()), done || !first ? null : 1000);
  const elapsedEnd = done && last ? new Date(last).getTime() : now;
  const elapsedS = first && elapsedEnd !== null ? Math.max(0, (elapsedEnd - new Date(first).getTime()) / 1000) : 0;

  const tone = status === "COMPLETED" ? "done" : status === "FAILED" || status === "TIMED_OUT" ? "failed" : status === "RUNNING" ? "running" : "idle";
  const total = state.total ?? snapshot.total_tests ?? 0;
  const score = completed?.score ?? snapshot.score ?? 0;
  const finalScore = completed?.score ?? (status === "COMPLETED" ? snapshot.score : null);
  const finalTokens = completed?.tokens ?? (status === "COMPLETED" ? snapshot.total_tokens : null);

  return (
    <div className={styles.view}>
      <LiveRegion message={done ? `judging ${status.toLowerCase()}, score ${score.toFixed(1)} of 100` : `stage ${status.toLowerCase()}`} />
      <div className={styles.meta}>
        <h1 className={styles.title}>submission {snapshot.submission_id.slice(0, 8)}</h1>
        <span>
          <Link href={`/p/${snapshot.problem_id}/submit`}>{snapshot.problem_title}</Link>
        </span>
        <span>
          by <span style={{ color: "var(--accent)" }}>{handle}</span>
        </span>
        <span>
          mode <span className={styles.v}>{snapshot.mode}</span>
        </span>
        {snapshot.model && (
          <span>
            model <span className={styles.v}>{snapshot.model}</span>
          </span>
        )}
        <span>
          {snapshot.kind === "code" ? "code" : "prompt"}{" "}
          <span className={styles.v}>
            {((snapshot.kind === "code" ? snapshot.code_chars : snapshot.prompt_chars) / 1000).toFixed(1)} kB
          </span>
        </span>
        <span className={styles.fill} />
        <div className={styles.actions}>
          <Button onClick={toggleAll} disabled={expandable.length === 0}>
            <Kbd>[e]</Kbd> {allOpen ? "collapse all" : "expand all"}
          </Button>
          <Button onClick={startReplay} disabled={!done}>
            <Kbd>[r]</Kbd> replay
          </Button>
        </div>
      </div>

      <div className={styles.pipeline}>
        <PipelineBreadcrumb status={status} done={sum.done} total={total} />
        <span className={styles.fill} />
        <span style={{ color: "var(--fg-dim)" }}>
          elapsed <span className={styles.v}>{String(Math.floor(elapsedS / 60)).padStart(2, "0")}:{String(Math.floor(elapsedS % 60)).padStart(2, "0")}</span>
        </span>
      </div>

      <LogHeader />
      <div className={styles.logWrap} data-live={!done}>
        <div
          ref={logRef}
          className={styles.log}
          onScroll={stick.onScroll}
          role="log"
          aria-label="judging log"
          aria-busy={!done}
        >
          {meta.map((m) => m.type === "meta" && <MetaRow key={m.seq} ts={m.ts} text={m.text} />)}
          {tests.length === 0 && !done && <div className={styles.empty}>waiting for the first test…</div>}
          {tests.map((t) => {
            const sampleCalls =
              t.kind === "sample"
                ? steps === null
                  ? undefined
                  : (t.attempt !== undefined
                      ? callsByAttempt.get(`${t.test_case_id}:${t.attempt}`)
                      : callsLatest.get(t.test_case_id)) ?? []
                : undefined;
            return (
              <LogRow
                key={t.seq}
                event={t}
                calls={sampleCalls}
                expanded={Boolean(open[t.seq])}
                onToggle={() => {
                  stick.release();
                  setOpen((o) => ({ ...o, [t.seq]: !o[t.seq] }));
                }}
              />
            );
          })}
          {(completed || (done && status === "COMPLETED")) && (
            <div className={styles.summary}>
              <span className={styles.final} data-final={finalScore === 100 ? "pass" : "done"}>
                {finalScore == null ? (
                  <>{(completed?.status ?? status).replace("_", " ")}{completed?.detail ? ` · ${completed.detail}` : ""}</>
                ) : (
                  <>
                    FINAL <CountUp value={finalScore} decimals={1} /> / 100
                  </>
                )}
              </span>
              <span>
                {VERDICTS.filter((v) => sum.counts[v]).map((v, i) => (
                  <span key={v}>
                    {i > 0 && " · "}
                    {sum.counts[v]} <VerdictLabel verdict={v as Verdict} />
                  </span>
                ))}
              </span>
              <span>
                tokens <span className={styles.v}>{finalTokens == null ? "—" : int(finalTokens)}</span>
              </span>
              <span>
                sys retries <span className={styles.v}>{sum.retries}</span>
              </span>
            </div>
          )}
          {done && !completed && state.status !== "COMPLETED" && (
            <div className={styles.empty}>judging ended: {state.status.toLowerCase()}</div>
          )}
        </div>
        {!stick.following && stick.unseen > 0 && (
          <button type="button" className={styles.jump} onClick={stick.stick}>
            ↓ {stick.unseen} new
          </button>
        )}
      </div>

      <StatusBar
        mode={replay !== null ? "REPLAY" : status}
        tone={replay !== null ? "idle" : tone}
        left={[
          { content: `sub/${snapshot.submission_id.slice(0, 8)}`, strong: true },
          { content: snapshot.problem_slug },
        ]}
        right={[
          {
            content: (
              <>
                <span>
                  score <span style={{ color: "var(--fg-bright)" }}>{finalScore != null ? finalScore.toFixed(1) : "—"}</span>/100
                </span>
                <span>
                  passed <span style={{ color: "var(--verdict-pass)" }}>{sum.passed}</span>/{total || "—"}
                </span>
                <span>
                  tok <span style={{ color: "var(--fg)" }}>{compactTokens(sum.tokens)}</span>
                </span>
              </>
            ),
          },
          { content: `seq ${String(state.seq).padStart(6, "0")}`, strong: true },
          { content: `ln ${tests.length}/${total || "—"}` },
        ]}
      />
    </div>
  );
}
