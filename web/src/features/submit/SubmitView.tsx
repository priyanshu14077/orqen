"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  Button,
  CodeEditor,
  Handle,
  Kbd,
  LimitsHeader,
  Notice,
  Reveal,
  SectionHeading,
  SegmentedToggle,
  Statement,
} from "@/components";
import { api } from "@/lib/client/api";
import { local } from "@/lib/client/storage";
import type { ContestPhase, Problem, Snapshot, Standing, SubmissionAccepted, SubmissionIn } from "@/lib/api/types";
import { score100 } from "@/lib/format";

import { SampleRun } from "./SampleRun";
import styles from "./SubmitView.module.css";

type Mode = "prompt" | "code";
type Draft = { prompt: string; code: string; model: string; temperature: number };

const STARTER: Pick<Draft, "prompt" | "code"> = {
  prompt:
    "# system prompt\nEach message is one task input, as JSON.\nFollow the task statement exactly.\n\nReply with only the JSON object the statement asks for:\nno prose and no code fence.\n",
  code: 'import json\n\n\ndef solve(task, llm, tools):\n    reply = llm.chat(\n        json.dumps(task),\n        system="Reply with valid JSON matching the problem statement.",\n    )\n    return reply\n',
};

const REFUSAL: Record<number, [string, string]> = {
  402: ["402", "plan limit or credit reached"],
  429: ["429", "rate limit reached"],
  403: ["403", "your account isn't set up yet; sign out and in again"],
  404: ["404", "this problem isn't open for submissions; a problem in a running contest takes submits from its contest page"],
};

/** The contest a problem was opened from (`?contest=`); its submits carry the contest id. */
export type ContestEntry = { contestId: string; title: string; label: string; phase: ContestPhase };

type Props = { problem: Problem; leaderboard: Standing[]; contest?: ContestEntry | null };

/** The submission screen (route /p/:id/submit): statement on the left, editor on the right. */
export function SubmitView({ problem, leaderboard, contest = null }: Props) {
  const router = useRouter();
  const key = `orqen:draft:${problem.problem_id}`;
  const [mode, setMode] = useState<Mode>(() => (problem.kinds.includes("prompt") ? "prompt" : "code"));
  const { models, max_temperature: maxTemperature } = problem.limits;
  const [draft, setDraft] = useState<Draft>({ ...STARTER, model: models[0], temperature: 0 });
  const [busy, setBusy] = useState<"run" | "submit" | null>(null);
  const [error, setError] = useState<[string, string] | null>(null);
  const [run, setRun] = useState<Snapshot | null>(null);
  const [progress, setProgress] = useState(0);
  const leftRef = useRef<HTMLDivElement>(null);
  const idem = useRef<string | null>(null);
  const hydrated = useRef(false);

  // Restore, then autosave the draft locally (the server has no drafts yet).
  useEffect(() => {
    hydrated.current = true;
    const saved = local.get<Draft>(key);
    if (!saved) return;
    // The problem's limits may have changed since the draft was saved.
    const restored = {
      ...saved,
      model: models.includes(saved.model) ? saved.model : models[0],
      temperature: Math.min(Math.max(Number(saved.temperature) || 0, 0), maxTemperature),
    };
    // Local storage exists only in the browser, so the saved draft loads after hydration.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setDraft((d) => ({ ...d, ...restored }));
  }, [key, models, maxTemperature]);
  useEffect(() => {
    if (!hydrated.current) return;
    const t = setTimeout(() => local.set(key, draft), 400);
    idem.current = null; // an edited draft is a new submission
    return () => clearTimeout(t);
  }, [key, draft]);

  const text = draft[mode];
  const lines = text.split("\n").length;
  const kindAllowed = problem.kinds.includes(mode);

  const send = useCallback(
    async (kind: "run" | "submit") => {
      if (busy || !kindAllowed || !draft[mode].trim()) return;
      setBusy(kind);
      setError(null);
      idem.current ??= crypto.randomUUID();
      const body: SubmissionIn = {
        problem_id: problem.problem_id,
        mode: kind,
        kind: mode,
        ...(mode === "code" ? { code: draft.code } : { prompt: draft.prompt }),
        model: draft.model,
        temperature: draft.temperature,
        // Only a running contest takes submits; after it ends the problem is practice again.
        contest_id: contest?.phase === "running" ? contest.contestId : null,
      };
      const res = await api<SubmissionAccepted>("v1/submissions", {
        method: "POST",
        idempotencyKey: kind === "submit" ? idem.current : undefined,
        body,
      });
      if (!res.ok) {
        setError(REFUSAL[res.status] ? [REFUSAL[res.status][0], `${REFUSAL[res.status][1]} · ${res.detail}`] : [String(res.status || "net"), res.detail]);
        setBusy(null);
        return;
      }
      if (kind === "submit") {
        router.push(`/s/${res.data.submission_id}`);
        return;
      }
      const snap = await api<Snapshot>(`v1/submissions/${res.data.submission_id}`);
      if (snap.ok) setRun(snap.data);
      setBusy(null);
    },
    [busy, kindAllowed, mode, draft, problem.problem_id, contest, router],
  );

  return (
    <div className={styles.view}>
      <div
        ref={leftRef}
        className={styles.left}
        onScroll={(e) => {
          const el = e.currentTarget;
          setProgress(el.scrollTop / Math.max(1, el.scrollHeight - el.clientHeight));
        }}
      >
        <div className={styles.progress} style={{ transform: `scaleX(${progress})` }} aria-hidden="true" />
        {contest && (
          <div className={styles.contest}>
            <Notice tone="info" tag={contest.label}>
              {contest.phase === "running" ? "submitting to " : "from "}
              <Link href={`/c/${contest.contestId}/standings`}>{contest.title}</Link>
              {contest.phase === "running"
                ? ": submits are ranked on its standings"
                : `, which has ${contest.phase === "ended" ? "ended: this is a practice submit" : "not started"}`}
            </Notice>
          </div>
        )}
        <div className={styles.head}>
          <span className={styles.code}>{problem.slug}</span>
          <h1 className={styles.title}>{problem.title}</h1>
          <span className={styles.fill} />
          <span className={styles.dim}>
            {problem.kinds.join(" · ")} · best {score100(problem.my_best)}
          </span>
        </div>
        <LimitsHeader
          timeMs={problem.limits.time_ms}
          memoryMb={problem.limits.memory_mb}
          tokenBudget={problem.limits.token_budget}
          maxSteps={problem.limits.max_steps}
          models={problem.limits.models}
          temperature={maxTemperature > 0 ? `0 – ${maxTemperature}` : "0 fixed"}
        />
        <div className={styles.body}>
          <Reveal as="section">
            <SectionHeading>Task</SectionHeading>
            <Statement markdown={problem.statement_md} />
          </Reveal>
          <Reveal as="section">
            <SectionHeading>Scoring</SectionHeading>
            <p style={{ margin: 0 }}>
              Each test scores the share of the eval rule&apos;s checks it passes. The submission
              score is the weighted average, 0 to 100; a test is accepted at {Math.round(problem.pass_mark * 100)}%.
              Exceeding the token budget ends the test with <span style={{ color: "var(--verdict-budget)" }}>BUDGET</span>.
            </p>
          </Reveal>
          {problem.tools && problem.tools.length > 0 && (
            <Reveal as="section">
              <SectionHeading>Tools</SectionHeading>
              <div className={styles.box}>
                {problem.tools.map((t) => (
                  <div key={t.name}>
                    <div className={styles.boxHead}>
                      <span>{t.name}</span>
                    </div>
                    <pre className={styles.pre}>{t.description}</pre>
                  </div>
                ))}
              </div>
            </Reveal>
          )}
          {problem.samples.map((s, i) => (
            <Reveal as="section" key={s.ordinal} delayMs={i * 40}>
              <SectionHeading>Sample {s.ordinal}</SectionHeading>
              <div className={styles.box}>
                <div className={styles.boxHead}>
                  <span>input</span>
                </div>
                <pre className={styles.pre}>{JSON.stringify(s.input, null, 2)}</pre>
                <div className={styles.boxHead}>
                  <span>expected</span>
                </div>
                <pre className={styles.pre}>{JSON.stringify(s.expected, null, 2)}</pre>
              </div>
            </Reveal>
          ))}
          <Reveal as="section">
            <SectionHeading>Leaderboard</SectionHeading>
            {leaderboard.length === 0 ? (
              <p style={{ margin: 0 }} className={styles.dim}>
                No accepted submissions yet. Be the first.
              </p>
            ) : (
              <div className={styles.board}>
                {leaderboard.map((r) => (
                  <Row key={r.handle} r={r} />
                ))}
              </div>
            )}
          </Reveal>
        </div>
      </div>

      <div className={styles.right}>
        <div className={styles.toolbar}>
          <SegmentedToggle
            label="editor"
            value={mode}
            onChange={setMode}
            options={[
              { value: "prompt", label: "prompt", disabled: !problem.kinds.includes("prompt") },
              { value: "code", label: "code", disabled: !problem.kinds.includes("code") },
            ]}
          />
          <span className={styles.dim}>{mode === "prompt" ? "system.md" : "agent.py"}</span>
          <span className={styles.fill} />
          <label className={styles.dim}>
            model{" "}
            <select
              className={styles.model}
              value={draft.model}
              onChange={(e) => setDraft((d) => ({ ...d, model: e.target.value }))}
            >
              {models.map((m) => (
                <option key={m}>{m}</option>
              ))}
            </select>
          </label>
          {maxTemperature > 0 && (
            <label className={styles.dim}>
              temp{" "}
              <input
                className={styles.temperature}
                type="number"
                min={0}
                max={maxTemperature}
                step={0.1}
                value={draft.temperature}
                onChange={(e) => {
                  const t = Math.min(Math.max(Number(e.target.value) || 0, 0), maxTemperature);
                  setDraft((d) => ({ ...d, temperature: t }));
                }}
              />
            </label>
          )}
        </div>
        <div className={styles.editor}>
          <CodeEditor
            label={mode === "prompt" ? "system prompt" : "agent code"}
            value={text}
            onChange={(v) => setDraft((d) => ({ ...d, [mode]: v }))}
            onSubmit={() => void send("submit")}
          />
        </div>
        {(error || !kindAllowed) && (
          <div className={styles.notices}>
            {!kindAllowed && (
              <Notice tone="warn" tag="kind">
                this problem accepts {problem.kinds.join(" / ")} submissions only. Switch the editor tab above.
              </Notice>
            )}
            {error && (
              <Notice tone="error" tag={error[0]}>
                {error[1]}
              </Notice>
            )}
          </div>
        )}
        {run && <SampleRun key={run.submission_id} snapshot={run} />}
        <div className={styles.footer}>
          <span className={styles.dim}>
            {lines} lines · ≈ {Math.round(text.length / 3.8)} tok
          </span>
          <span className={styles.fill} />
          <Kbd>ctrl+⏎ submit</Kbd>
          <Button variant="outline" size="md" onClick={() => void send("run")} disabled={busy !== null || !kindAllowed}>
            {busy === "run" ? "Running…" : "Run samples"}
          </Button>
          <Button variant="primary" size="md" onClick={() => void send("submit")} disabled={busy !== null || !kindAllowed}>
            {busy === "submit" ? "Submitting…" : "Submit"}
          </Button>
        </div>
      </div>
    </div>
  );
}

function Row({ r }: { r: Standing }) {
  return (
    <>
      <span className={styles.dim}>{r.rank}</span>
      <span>
        <Handle handle={r.handle} you={r.you} />
      </span>
      <span style={{ color: "var(--fg-bright)" }}>{r.best_score.toFixed(1)}</span>
      <span className={styles.dim}>{new Date(r.reached_at).toLocaleDateString("en-GB")}</span>
    </>
  );
}
