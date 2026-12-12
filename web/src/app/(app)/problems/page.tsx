import type { Metadata } from "next";
import Link from "next/link";

import { Reveal } from "@/components";
import type { Category, Difficulty, ProblemSummary } from "@/lib/api/types";
import { int, score100 } from "@/lib/format";
import { gateway } from "@/lib/server/gateway";
import { getMe } from "@/lib/server/viewer";

import styles from "./page.module.css";

export const metadata: Metadata = { title: "problems" };

const DIFFICULTIES: Difficulty[] = ["easy", "medium", "hard"];

/** What a category waits on before it can hold problems. */
const COMING: Record<Category["grading"], string | null> = {
  deterministic: null,
  tools: "needs tool calls",
  judge: "needs the LLM judge",
  sandbox: "needs the sandbox",
};

type Props = { searchParams: Promise<{ category?: string; difficulty?: string }> };

export default async function ProblemsPage({ searchParams }: Props) {
  const q = await searchParams;
  const difficulty = DIFFICULTIES.find((d) => d === q.difficulty);
  const [me, categories, all] = await Promise.all([
    getMe(),
    gateway<Category[]>("/v1/categories"),
    gateway<ProblemSummary[]>("/v1/problems"),
  ]);
  const category = categories.find((c) => c.slug === q.category);
  const problems = all.filter(
    (p) => (!category || p.category === category.slug) && (!difficulty || p.difficulty === difficulty),
  );
  const names = new Map(categories.map((c) => [c.slug, c.name]));
  const solved = all.filter((p) => (p.my_best ?? 0) >= 100).length;

  const href = (next: { category?: string; difficulty?: string }) => {
    const params = new URLSearchParams();
    const c = "category" in next ? next.category : category?.slug;
    const d = "difficulty" in next ? next.difficulty : difficulty;
    if (c) params.set("category", c);
    if (d) params.set("difficulty", d);
    const s = params.toString();
    return s ? `/problems?${s}` : "/problems";
  };

  return (
    <div className={styles.page}>
      <section className={styles.hero}>
        <div>
          <div className={styles.kicker}>practice archive</div>
          <h1 className={styles.h1}>Problems</h1>
          <div className={styles.dim}>
            signed in as {me.handle} · {me.plan_id?.replace("_", " ") ?? "no plan"} ·{" "}
            {me.subscription_status ?? "inactive"}
          </div>
        </div>
        <span className={styles.fill} />
        <div className={styles.stat}>
          <div className={styles.kicker}>solved</div>
          <div className={styles.statN}>
            {solved}
            <span className={styles.dim}>/{all.length}</span>
          </div>
        </div>
      </section>

      <nav className={styles.filters} aria-label="filter problems">
        <div className={styles.chips}>
          <Link href={href({ category: undefined })} className={styles.chip} aria-current={!category ? "true" : undefined}>
            all <span className={styles.count}>{all.length}</span>
          </Link>
          {categories.map((c) =>
            c.problems > 0 ? (
              <Link
                key={c.slug}
                href={href({ category: c.slug })}
                className={styles.chip}
                aria-current={category?.slug === c.slug ? "true" : undefined}
                title={c.description}
              >
                {c.name.toLowerCase()} <span className={styles.count}>{c.problems}</span>
              </Link>
            ) : (
              <span key={c.slug} className={`${styles.chip} ${styles.coming}`} title={c.description}>
                {c.name.toLowerCase()} <span className={styles.count}>{COMING[c.grading] ?? "none yet"}</span>
              </span>
            ),
          )}
        </div>
        <div className={styles.chips}>
          {[undefined, ...DIFFICULTIES].map((d) => (
            <Link
              key={d ?? "any"}
              href={href({ difficulty: d })}
              className={styles.chip}
              aria-current={difficulty === d ? "true" : undefined}
            >
              {d ?? "any level"}
            </Link>
          ))}
        </div>
      </nav>
      {category && <p className={styles.lede}>{category.description}</p>}

      <div role="table" aria-label="problems">
        <div className={styles.head} role="row">
          <span role="columnheader">#</span>
          <span role="columnheader">problem</span>
          <span role="columnheader" className={styles.wide}>category</span>
          <span role="columnheader" className={`${styles.right} ${styles.wide}`}>budget</span>
          <span role="columnheader" className={`${styles.right} ${styles.wide}`}>time</span>
          <span role="columnheader" className={styles.right}>best</span>
          <span role="columnheader" className={styles.right}>solved by</span>
        </div>
        {problems.map((p, i) => (
          <Reveal key={p.problem_id} delayMs={i * 40}>
            <Link href={`/p/${p.problem_id}/submit`} className={styles.row} role="row">
              <span className={styles.dim} role="cell">{String(i + 1).padStart(2, "0")}</span>
              <span role="cell">
                <span className={styles.title}>{p.title}</span>
                <span className={`${styles.level} ${styles[p.difficulty]}`}>{p.difficulty}</span>
                <span className={styles.skills}>{p.skills.join(" · ")}</span>
              </span>
              <span role="cell" className={`${styles.dim} ${styles.wide}`}>{names.get(p.category) ?? p.category}</span>
              <span role="cell" className={`${styles.right} ${styles.wide}`}>{int(p.limits.token_budget)}</span>
              <span role="cell" className={`${styles.right} ${styles.wide}`}>{p.limits.time_ms / 1000}s</span>
              <span role="cell" className={`${styles.best} ${(p.my_best ?? 0) >= 100 ? styles.solved : ""}`}>
                {score100(p.my_best)}
              </span>
              <span role="cell" className={`${styles.right} ${styles.dim}`}>{p.solved_by}</span>
            </Link>
          </Reveal>
        ))}
      </div>
      <div className={styles.foot}>
        {all.length === 0
          ? "No problems are open yet."
          : problems.length === 0
            ? "Nothing matches these filters."
            : "Pick a problem, write a prompt, run the samples, then submit."}
      </div>
    </div>
  );
}
