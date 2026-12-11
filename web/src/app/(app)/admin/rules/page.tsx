import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import type { Category, ProblemSummary } from "@/lib/api/types";
import { gateway } from "@/lib/server/gateway";
import { getMe } from "@/lib/server/viewer";

import styles from "./page.module.css";

export const metadata: Metadata = { title: "eval rules" };

/** Every problem's eval rules, by category. Setters and admins; the API checks too. */
export default async function RulesIndex() {
  const me = await getMe();
  if (me.role !== "admin" && me.role !== "setter") notFound();
  const [categories, problems] = await Promise.all([
    gateway<Category[]>("/v1/categories"),
    gateway<ProblemSummary[]>("/v1/problems"),
  ]);
  return (
    <div className={styles.page}>
      <div className={styles.dim}>admin / eval rules</div>
      <h1 className={styles.title}>Eval rules</h1>
      <p className={styles.dim}>
        Each problem is judged by one active rule. Editing saves a new version; a version is
        activated only after calibration against the problem&apos;s own tests.
      </p>
      {categories
        .filter((c) => c.problems > 0)
        .map((c) => (
          <section key={c.slug} className={styles.group}>
            <h2 className={styles.h2}>{c.name.toLowerCase()}</h2>
            {problems
              .filter((p) => p.category === c.slug)
              .map((p) => (
                <Link key={p.problem_id} href={`/admin/rules/${p.slug}`} className={styles.row}>
                  <span>{p.title}</span>
                  <span className={styles.dim}>er/{p.slug}</span>
                </Link>
              ))}
          </section>
        ))}
    </div>
  );
}
