import { redirect } from "next/navigation";

export default async function ContestPage({ params }: { params: Promise<{ contestId: string }> }) {
  redirect(`/c/${(await params).contestId}/standings`);
}
