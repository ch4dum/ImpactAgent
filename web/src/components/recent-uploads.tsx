"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { api } from "@/lib/api";
import { fileSize, relativeTime } from "@/lib/format";
import type { UploadRequest } from "@/lib/types";

const STATUS: Record<string, { label: string; tone: string }> = {
  awaiting_upload: { label: "waiting for the file", tone: "text-dim" },
  processing: { label: "parsing", tone: "text-signal" },
  done: { label: "ready", tone: "text-good" },
  failed: { label: "failed", tone: "text-bad" },
  canceled: { label: "canceled", tone: "text-dim" },
  expired: { label: "expired", tone: "text-dim" },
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

  if (loading) return null;

  return (
    <section id="recent" className="mt-20 scroll-mt-24 border-t border-line pt-8">
      <div className="flex items-baseline justify-between gap-4">
        <h2 className="text-[16px] font-medium text-ink">Your uploads</h2>
        <span className="text-[11px] text-dim">unlisted</span>
      </div>

      {!me ? (
        <p className="mt-4 text-[13px] text-muted">Sign in to see your matches.</p>
      ) : uploads.length === 0 ? (
        <p className="mt-4 text-[13px] text-muted">Nothing here yet.</p>
      ) : (
        <ul className="mt-2">
          {uploads.map((item) => {
            const status = STATUS[item.status] ?? { label: item.status, tone: "text-dim" };
            return (
              <li
                key={item.request_id}
                className="flex items-center gap-4 border-t border-line py-3 text-[13px]"
              >
                <div className="min-w-0 flex-1">
                  <p className="truncate text-ink">{item.filename}</p>
                  <p className="mt-0.5 text-[11px] text-dim">
                    {relativeTime(item.created_at)} · {fileSize(item.declared_size)}
                  </p>
                </div>
                <span className={`text-[12px] ${status.tone}`}>{status.label}</span>
                {item.match_id ? (
                  <Link
                    href={`/matches/${item.match_id}`}
                    className="shrink-0 text-[12px] text-muted underline-offset-4 hover:text-ink hover:underline"
                  >
                    open
                  </Link>
                ) : (
                  <span className="w-8" aria-hidden />
                )}
              </li>
            );
          })}
        </ul>
      )}
      {error ? <p className="mt-3 text-[12px] text-bad">{error}</p> : null}
    </section>
  );
}
