import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { ContestBoard } from "@/features/contest/ContestBoard";
import type { Contest, Standings } from "@/lib/api/types";
import { gateway, GatewayError } from "@/lib/server/gateway";
import { isUuid } from "@/lib/uuid";

export const metadata: Metadata = { title: "standings" };

type Props = { params: Promise<{ contestId: string }> };

/** A contest's scoreboard. Both reads run as the signed-in user, so row-level security
 * decides what they see; a contest they can't see is a 404 like one that doesn't exist. */
export default async function StandingsPage({ params }: Props) {
  const { contestId } = await params;
  if (!isUuid(contestId)) notFound();
  const [contest, standings] = await Promise.all([
    gateway<Contest>(`/v1/contests/${contestId}`),
    gateway<Standings>(`/v1/contests/${contestId}/standings`),
  ]).catch((err: unknown) => {
    if (err instanceof GatewayError && err.status === 404) notFound();
    throw err;
  });
  return <ContestBoard contest={contest} standings={standings} />;
}
