"use client";

import { useMemo, useState } from "react";

import { AgreementMeter, Button, Field, Input, Notice, SegmentedToggle, TextArea, VersionList } from "@/components";
import type { RuleVersion } from "@/components/VersionList/VersionList";
import type { Calibration, RulesPage, RuleVersionOut } from "@/lib/api/types";
import { api } from "@/lib/client/api";

import styles from "./RuleEditor.module.css";

const STATUS: Record<RuleVersionOut["status"], RuleVersion["status"]> = {
  draft: "draft",
  active: "active",
  retired: "superseded",
};

const ANSWERS: Record<Calibration["misses"][number]["answer"], string> = {
  reference: "the expected answer",
  empty: "an empty object",
  text: "plain text",
  "all-wrong": "every field wrong",
};

function pretty(spec: unknown): string {
  return JSON.stringify(spec, null, 2);
}

/**
 * Eval-rule editor (route /admin/rules/:slug). Saved versions never change: editing
 * the JSON and saving creates version N+1 as a draft. A draft is activated only after
 * calibration against the problem's own tests reaches the threshold; the server checks
 * that again on activation, so this screen only explains the state.
 */
export function RuleEditor({ initial }: { initial: RulesPage }) {
  const [page, setPage] = useState(initial);
  const active = page.versions.find((v) => v.status === "active") ?? page.versions[0];
  const [selected, setSelected] = useState(active.version);
  const current = page.versions.find((v) => v.version === selected) ?? active;
  const [text, setText] = useState(pretty(current.spec));
  const [note, setNote] = useState("");
  const [calibration, setCalibration] = useState<Calibration | null>(null);
  const [busy, setBusy] = useState<"save" | "calibrate" | "activate" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const edited = text.trim() !== pretty(current.spec).trim();
  const parsed = useMemo(() => {
    try {
      return { ok: true as const, spec: JSON.parse(text) as unknown };
    } catch (e) {
      return { ok: false as const, error: (e as Error).message };
    }
  }, [text]);

  const base = `v1/problems/${page.problem_id}/rules`;
  const agreement = calibration?.version === current.version ? calibration.agreement : current.agreement;
  const canActivate =
    current.status === "draft" && !edited && agreement !== null && agreement >= page.threshold && busy === null;

  const pick = (v: RuleVersionOut) => {
    setSelected(v.version);
    setText(pretty(v.spec));
    setCalibration(null);
    setError(null);
  };

  const fail = (status: number, detail: string) => setError(`${status || "net"} · ${detail}`);

  const save = async () => {
    if (!parsed.ok) return;
    setBusy("save");
    setError(null);
    const res = await api<RuleVersionOut>(base, { method: "POST", body: { spec: parsed.spec, note } });
    setBusy(null);
    if (!res.ok) return fail(res.status, res.detail);
    setPage((p) => ({ ...p, versions: [res.data, ...p.versions] }));
    setSelected(res.data.version);
    setText(pretty(res.data.spec));
    setNote("");
    setCalibration(null);
  };

  const calibrate = async () => {
    setBusy("calibrate");
    setError(null);
    const res = await api<Calibration>(`${base}/${current.version}/calibrate`, { method: "POST", body: {} });
    setBusy(null);
    if (!res.ok) return fail(res.status, res.detail);
    setCalibration(res.data);
    setPage((p) => ({
      ...p,
      versions: p.versions.map((v) =>
        v.version === res.data.version ? { ...v, agreement: res.data.agreement, calibrated_at: new Date().toISOString() } : v,
      ),
    }));
  };

  const activate = async () => {
    setBusy("activate");
    setError(null);
    const res = await api<RulesPage>(`${base}/${current.version}/activate`, { method: "POST", body: {} });
    setBusy(null);
    if (!res.ok) return fail(res.status, res.detail);
    setPage(res.data);
  };

  const gate =
    current.status === "active"
      ? `v${current.version} is active`
      : current.status === "retired"
        ? `v${current.version} is retired · save it again to reuse it`
        : edited
          ? "edited · save a new draft to calibrate it"
          : agreement === null
            ? "locked · not calibrated yet"
            : agreement < page.threshold
              ? `locked · ${agreement.toFixed(2)} < ${page.threshold.toFixed(2)}`
              : "calibration passed";

  const cm = calibration?.version === current.version ? calibration.confusion : null;
  const history: RuleVersion[] = page.versions.map((v) => ({
    version: v.version,
    status: STATUS[v.status],
    kappa: v.agreement,
    author: v.author ?? "—",
    createdAt: v.created_at.slice(0, 16).replace("T", " "),
    note: v.note || "—",
  }));

  return (
    <div className={styles.view}>
      <div className={styles.grid}>
        <div className={styles.col}>
          <div>
            <div className={styles.dim}>admin / eval rules</div>
            <h1 className={styles.title}>
              er/{page.slug} <span className={styles.dim}>·</span> v{current.version}{" "}
              <span className={styles.dim}>{current.status}</span>
            </h1>
            <div className={styles.dim}>applies to every test of {page.title}</div>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <span className={styles.dim}>judge type</span>
            <SegmentedToggle
              label="judge type"
              tone="soft"
              size="lg"
              value="gates"
              onChange={() => undefined}
              options={[
                { value: "gates", label: "deterministic gates" },
                { value: "llm-rubric", label: "llm rubric · M6", disabled: true },
              ]}
            />
          </div>
          <Field
            label="rule (JSON)"
            hint="gates: json_schema · json_fields · numeric_tolerance · set_equal; pass_threshold from 0 to 1"
          >
            <TextArea rows={14} spellCheck={false} value={text} onChange={(e) => setText(e.target.value)} />
          </Field>
          {!parsed.ok && (
            <Notice tone="error" tag="json">
              {parsed.error}
            </Notice>
          )}
          <Field label="change note" hint="stored with the version, cannot be edited later">
            <Input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <div className={styles.actions}>
            <Button size="lg" onClick={() => void save()} disabled={!edited || !parsed.ok || busy !== null}>
              {busy === "save" ? "Saving…" : `Save as v${Math.max(...page.versions.map((v) => v.version)) + 1}`}
            </Button>
            <Button size="lg" variant={canActivate ? "success" : "ghost"} disabled={!canActivate} onClick={() => void activate()}>
              {busy === "activate" ? "Activating…" : `Activate v${current.version}`}
            </Button>
            <span style={{ color: canActivate || current.status === "active" ? "var(--verdict-pass)" : "var(--fg-dim)" }} aria-live="polite">
              {gate}
            </span>
          </div>
          {error && (
            <Notice tone="error" tag="api">
              {error}
            </Notice>
          )}
        </div>
        <div className={styles.colWide}>
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <AgreementMeter
              kappa={agreement ?? 0}
              threshold={page.threshold}
              stale={agreement === null || edited}
              symbol="agreement"
              against="vs reference answers and canaries"
              caption={
                busy === "calibrate"
                  ? "grading every test's reference answer and three canaries …"
                  : calibration?.version === current.version
                    ? `n = ${calibration.n} verdicts · ${calibration.misses.length} wrong`
                    : current.calibrated_at
                      ? `calibrated ${current.calibrated_at.slice(0, 16).replace("T", " ")}`
                      : "not calibrated"
              }
            />
            {cm && (
              <div className={styles.matrix} role="table" aria-label="confusion matrix">
                <span />
                <span className={`${styles.dim} ${styles.num}`}>should pass</span>
                <span className={`${styles.dim} ${styles.num}`}>should fail</span>
                <span className={styles.dim}>rule pass</span>
                <span className={styles.num}>{cm.pp}</span>
                <span className={styles.num} style={{ color: cm.pf ? "var(--verdict-fail)" : undefined }}>{cm.pf}</span>
                <span className={styles.dim}>rule fail</span>
                <span className={styles.num} style={{ color: cm.fp ? "var(--verdict-fail)" : undefined }}>{cm.fp}</span>
                <span className={styles.num}>{cm.ff}</span>
              </div>
            )}
            {calibration?.version === current.version && calibration.misses.length > 0 && (
              <ul className={styles.dim} style={{ margin: 0, paddingLeft: 18 }}>
                {calibration.misses.slice(0, 6).map((m, i) => (
                  <li key={i}>
                    test {m.test}: {ANSWERS[m.answer]} got {m.got}, should {m.expected === "PASS" ? "pass" : "fail"}
                  </li>
                ))}
              </ul>
            )}
            <div>
              <Button size="lg" onClick={() => void calibrate()} disabled={busy !== null || edited}>
                {busy === "calibrate" ? "Calibrating…" : `Calibrate v${current.version}`}
              </Button>
            </div>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div className={styles.versionsHead}>
              <span>version history · select one to view or build on</span>
              <span>saved versions are immutable</span>
            </div>
            <div className={styles.versionPicker}>
              {page.versions.map((v) => (
                <button
                  key={v.version}
                  type="button"
                  className={styles.versionButton}
                  aria-pressed={v.version === current.version}
                  onClick={() => pick(v)}
                >
                  v{v.version}
                </button>
              ))}
            </div>
            <VersionList versions={history} />
          </div>
        </div>
      </div>
    </div>
  );
}
