import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { type ContestEntry, SubmitView } from "@/features/submit/SubmitView";
import type { Contest, Problem, Standing } from "@/lib/api/types";
import { gateway, GatewayError } from "@/lib/server/gateway";
import { isUuid } from "@/lib/uuid";

export const metadata: Metadata = { title: "submit" };

type Props = {
  params: Promise<{ problemId: string }>;
  searchParams: Promise<{ contest?: string | string[] }>;
};

/**
 * The problem in the contest named by `?contest=`, if that contest is visible and holds
 * it. Anything else falls back to practice: the gateway still decides what a submit may
 * target, so a hand-edited link can't do more than a practice submit.
 */
async function contestEntry(contestId: string | undefined, problemId: string): Promise<ContestEntry | null> {
  if (!contestId || !isUuid(contestId)) return null;
  const contest = await gateway<Contest>(`/v1/contests/${contestId}`).catch((err: unknown) => {
    if (err instanceof GatewayError && err.status === 404) return null;
    throw err;
  });
  const problem = contest?.problems.find((p) => p.problem_id === problemId);
  if (!contest || !problem) return null;
  return { contestId: contest.contest_id, title: contest.title, label: problem.label, phase: contest.phase };
}

export default async function SubmitPage({ params, searchParams }: Props) {
  const { problemId } = await params;
  const { contest } = await searchParams;
  if (!isUuid(problemId)) notFound();
  const [problem, board, entry] = await Promise.all([
    gateway<Problem>(`/v1/problems/${problemId}`),
    gateway<Standing[]>(`/v1/problems/${problemId}/leaderboard?limit=10`),
    contestEntry(typeof contest === "string" ? contest : undefined, problemId),
  ]).catch((err: unknown) => {
    if (err instanceof GatewayError && err.status === 404) notFound();
    throw err;
  });
  return <SubmitView problem={problem} leaderboard={board} contest={entry} />;
}
