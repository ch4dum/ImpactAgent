"use client";

import { Gamepad2, Star, Upload } from "lucide-react";

export type MatchSource = "upload" | "mm" | "faceit";

const SOURCE = {
  upload: { label: "Upload", Icon: Upload, hint: "demo you uploaded" },
  mm: { label: "Matchmaking", Icon: Gamepad2, hint: "Valve matchmaking" },
  faceit: { label: "FACEIT", Icon: Star, hint: "FACEIT" },
} as const;

export function sourceLabel(source: string | null | undefined): string {
  const entry = SOURCE[(source as MatchSource) ?? "upload"] ?? SOURCE.upload;
  return entry.label;
}

/** One icon per source (`upload` / Valve matchmaking / FACEIT), with the name for a screen reader. */
export function SourceIcon({ source }: { source: string | null | undefined }) {
  const entry = SOURCE[(source as MatchSource) ?? "upload"] ?? SOURCE.upload;
  const { Icon } = entry;
  return (
    <span className="inline-flex items-center text-dim" title={entry.hint} aria-label={entry.label}>
      <Icon size={13} aria-hidden />
      <span className="sr-only">{entry.label}</span>
    </span>
  );
}
