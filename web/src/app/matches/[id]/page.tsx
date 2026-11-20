import type { Metadata } from "next";

import { MatchView } from "@/components/match-view";

export const metadata: Metadata = {
  title: "Match review",
};

export default async function MatchPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <MatchView matchId={id} />;
}
