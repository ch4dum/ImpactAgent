"use client";

import { ArrowUpRight, Clock3, Inbox } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { api } from "@/lib/api";
import { fileSize, relativeTime } from "@/lib/format";
import type { UploadRequest } from "@/lib/types";

const PILL: Record<string, string> = {
  awaiting_upload: "text-dim border-line bg-white/[0.02]",
  processing: "text-accent-2 border-accent/30 bg-accent/[0.08]",
  done: "text-good border-good/30 bg-good/[0.07]",
  failed: "text-bad border-bad/30 bg-bad/[0.07]",
  canceled: "text-dim border-line",
  expired: "text-dim border-line",
};

const LABEL: Record<string, string> = {
  awaiting_upload: "waiting for file",
  processing: "processing",
  done: "ready",
  failed: "failed",
  canceled: "canceled",
  expired: "expired",
};

const ACTIVE = new Set(["awaiting_upload", "processing"]);

export function RecentUploads() {
  const { me, loading } = useAuth();
  const [uploads, setUploads] = useState<UploadRequest[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    const onFinished = () => setRefreshKey((value) => value + 1);
    window.addEventListener("ia:upload-finished", onFinished);
    return () => window.removeEventListener("ia:upload-finished", onFinished);
  }, []);

  useEffect(() => {
    if (!me) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    async function tick() {
      try {
        const body = await api<{ uploads: UploadRequest[] }>("/me/uploads");
        if (cancelled) return;
        setUploads(body.uploads);
        setError(null);
        if (body.uploads.some((item) => ACTIVE.has(item.status))) {
          timer = setTimeout(() => void tick(), 4000);
        }
      } catch (exc) {
        if (!cancelled) setError(exc instanceof Error ? exc.message : "cannot load your uploads");
      }
    }

    void tick();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [me, refreshKey]);

  return (
    <section id="matches" className="scroll-mt-24">
      <div className="flex items-end justify-between gap-4">
        <div>
          <span className="eyebrow">your library</span>
          <h2 className="mt-3 text-2xl font-semibold tracking-tight text-ink">Recent uploads</h2>
        </div>
        <span className="hidden text-xs text-dim sm:block">unlisted · only you see this list</span>
      </div>

      <div className="card-surface mt-5 overflow-hidden rounded-3xl">
        {loading ? (
          <div className="space-y-3 p-6">
            {[0, 1, 2].map((row) => (
              <div key={row} className="h-10 animate-pulse rounded-xl bg-white/[0.03]" />
            ))}
          </div>
        ) : !me ? (
          <div className="flex flex-col items-center gap-2 px-6 py-14 text-center">
            <Inbox size={22} className="text-dim" />
            <p className="text-sm text-muted">Sign in to see your matches and uploads.</p>
          </div>
        ) : uploads.length === 0 ? (
          <div className="flex flex-col items-center gap-2 px-6 py-14 text-center">
            <Inbox size={22} className="text-dim" />
            <p className="text-sm text-muted">No uploads yet — drop a demo above.</p>
          </div>
        ) : (
          <ul className="divide-y divide-line">
            {uploads.map((item) => (
              <li key={item.request_id} className="flex items-center gap-4 px-5 py-4 sm:px-6">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm text-ink">{item.filename}</p>
                  <p className="mt-1 flex items-center gap-2 text-[11px] text-dim">
                    <Clock3 size={11} /> {relativeTime(item.created_at)} ·{" "}
                    {fileSize(item.declared_size)}
                    {item.stage ? ` · ${item.stage}` : ""}
                  </p>
                </div>
                <span
                  className={`rounded-full border px-2.5 py-1 text-[10px] uppercase tracking-[0.14em] ${
                    PILL[item.status] ?? "border-line text-dim"
                  }`}
                >
                  {LABEL[item.status] ?? item.status}
                </span>
                {item.match_id ? (
                  <Link
                    href={`/matches/${item.match_id}`}
                    className="flex items-center gap-1 text-xs text-accent-2 transition-colors hover:text-accent"
                  >
                    open <ArrowUpRight size={13} />
                  </Link>
                ) : (
                  <span className="w-12 text-right text-[11px] text-dim">
                    {item.status === "failed" ? "—" : "…"}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
      {error && <p className="mt-3 text-xs text-bad">{error}</p>}
    </section>
  );
}
