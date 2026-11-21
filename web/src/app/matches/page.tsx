import type { Metadata } from "next";

import { MatchesView } from "@/components/matches-view";

export const metadata: Metadata = { title: "Matches" };

export default async function MatchesPage({
  searchParams,
}: {
  searchParams: Promise<{ q?: string }>;
}) {
  const { q } = await searchParams;
  return <MatchesView initialQuery={q ?? ""} />;
}
