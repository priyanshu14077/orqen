import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { RuleEditor } from "@/features/admin/RuleEditor";
import type { ProblemSummary, RulesPage } from "@/lib/api/types";
import { gateway, GatewayError } from "@/lib/server/gateway";
import { getMe } from "@/lib/server/viewer";

export const metadata: Metadata = { title: "eval rules" };

type Props = { params: Promise<{ ruleId: string }> };

/** One problem's eval rules (`ruleId` is the problem's slug). Setters and admins; the
 * hidden tab is not the control, this check and the API's are. */
export default async function RulePage({ params }: Props) {
  const me = await getMe();
  if (me.role !== "admin" && me.role !== "setter") notFound();
  const { ruleId } = await params;
  if (!/^[a-z0-9][a-z0-9-]{1,62}$/.test(ruleId)) notFound();
  const problem = (await gateway<ProblemSummary[]>("/v1/problems")).find((p) => p.slug === ruleId);
  if (!problem) notFound();
  const page = await gateway<RulesPage>(`/v1/problems/${problem.problem_id}/rules`).catch((e: unknown) => {
    // A setter who doesn't author this problem can't manage its rules.
    if (e instanceof GatewayError && (e.status === 403 || e.status === 404)) return null;
    throw e;
  });
  if (!page) notFound();
  return <RuleEditor initial={page} />;
}
