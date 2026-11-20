"use client";

import { CheckCircle2, CloudUpload, FileArchive, Loader2, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { AuthButtons } from "@/components/auth-buttons";
import { api, ApiError } from "@/lib/api";
import { hashFile, putToPresigned } from "@/lib/hash";
import type { UploadCreate, UploadRequest } from "@/lib/types";

type Phase = "idle" | "hashing" | "uploading" | "processing" | "done" | "error";

const PHASE_LABEL: Record<Phase, string> = {
  idle: "",
  hashing: "Hashing the file",
  uploading: "Uploading to storage",
  processing: "Parsing the demo",
  done: "Match ready",
  error: "",
};

const ACCEPT = ".dem,.dem.bz2,.dem.gz,.dem.zst,.bz2,.gz,.zst";

export function UploadPanel() {
  const { me, loading } = useAuth();
  const [phase, setPhase] = useState<Phase>("idle");
  const [progress, setProgress] = useState(0);
  const [fileName, setFileName] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [matchId, setMatchId] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const poll = useCallback(async (requestId: string) => {
    for (let attempt = 0; attempt < 240; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, attempt === 0 ? 800 : 2500));
      if (!mounted.current) return;
      try {
        const request = await api<UploadRequest>(`/uploads/${requestId}`);
        if (!mounted.current) return;
        if (request.status === "done" && request.match_id) {
          setMatchId(request.match_id);
          setProgress(1);
          setPhase("done");
          window.dispatchEvent(new Event("ia:upload-finished"));
          return;
        }
        if (["failed", "canceled", "expired"].includes(request.status)) {
          setPhase("error");
          setError(request.error ?? `upload ${request.status}`);
          return;
        }
        setPhase("processing");
      } catch (exc) {
        if (!mounted.current) return;
        if (exc instanceof ApiError && exc.status === 401) {
          setPhase("error");
          setError("your session expired; sign in again");
          return;
        }
      }
    }
    if (mounted.current) {
      setPhase("error");
      setError("the job is taking longer than expected; check back later");
    }
  }, []);

  const start = useCallback(
    async (file: File) => {
      setError(null);
      setMatchId(null);
      setFileName(file.name);
      setProgress(0);
      if (!/\.dem(\.bz2|\.gz|\.zst)?$/i.test(file.name)) {
        setPhase("error");
        setError("choose a .dem, .dem.bz2, .dem.gz or .dem.zst file");
        return;
      }
      try {
        setPhase("hashing");
        const sha256 = await hashFile(file, setProgress);
        const created = await api<UploadCreate>("/uploads", {
          method: "POST",
          body: JSON.stringify({ filename: file.name, size: file.size, sha256 }),
        });
        if (created.status === "done" && created.match_id) {
          setMatchId(created.match_id);
          setProgress(1);
          setPhase("done");
          window.dispatchEvent(new Event("ia:upload-finished"));
          return;
        }
        if (created.upload_url) {
          setPhase("uploading");
          setProgress(0);
          await putToPresigned(created.upload_url, file, created.headers ?? {}, setProgress);
          await api(`/uploads/${created.request_id}/complete`, { method: "POST" });
        }
        setProgress(0);
        setPhase("processing");
        void poll(created.request_id);
      } catch (exc) {
        if (!mounted.current) return;
        setPhase("error");
        if (exc instanceof ApiError) {
          const detail = typeof exc.detail === "string" ? exc.detail : `request failed (${exc.status})`;
          setError(exc.status === 401 ? "sign in to upload a demo" : detail);
        } else {
          setError(exc instanceof Error ? exc.message : "upload failed");
        }
      }
    },
    [poll],
  );

  const onDrop = (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    if (busy) return;
    const file = event.dataTransfer.files?.[0];
    if (file) void start(file);
  };

  const busy = phase === "hashing" || phase === "uploading" || phase === "processing";

  return (
    <section id="upload" className="scroll-mt-24">
      <div className="card-surface overflow-hidden rounded-4xl">
        <div className="grid gap-0 lg:grid-cols-[1.15fr_0.85fr]">
          <div className="p-7 sm:p-9">
            <span className="eyebrow">step 01</span>
            <h2 className="mt-3 text-2xl font-semibold tracking-tight text-ink">Upload a demo</h2>
            <p className="mt-2 max-w-md text-sm leading-relaxed text-muted">
              Drop one match file. We hash it, upload it once, and parse it on the worker; a duplicate
              upload links to the match that already exists.
            </p>

            <div
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
              className={`mt-6 flex flex-col items-center justify-center gap-3 rounded-3xl border border-dashed px-6 py-12 text-center transition-colors ${
                dragging ? "border-accent bg-accent/[0.06]" : "border-line-strong bg-white/[0.015]"
              }`}
            >
              <span className="flex h-12 w-12 items-center justify-center rounded-2xl border border-line bg-white/[0.03] text-accent">
                {busy ? <Loader2 size={22} className="animate-spin" /> : <CloudUpload size={22} />}
              </span>
              {fileName ? (
                <div>
                  <p className="text-sm font-medium text-ink">{fileName}</p>
                  <p className="mt-1 text-xs text-dim">
                    {PHASE_LABEL[phase]}
                    {busy && progress > 0 ? ` · ${Math.round(progress * 100)}%` : ""}
                  </p>
                </div>
              ) : (
                <div>
                  <p className="text-sm font-medium text-ink">Drop your .dem or .dem.bz2 here</p>
                  <p className="mt-1 text-xs text-dim">up to 512 MB · one file at a time</p>
                </div>
              )}

              {busy && (
                <div className="mt-1 h-1.5 w-56 overflow-hidden rounded-full bg-white/10">
                  <div
                    className="h-full rounded-full bg-[linear-gradient(90deg,#ffb020,#ff6a00)] transition-[width] duration-200"
                    style={{ width: `${phase === "processing" ? 100 : Math.max(2, progress * 100)}%` }}
                  />
                </div>
              )}

              {phase === "done" && matchId && (
                <div className="mt-1 flex items-center gap-2 text-xs text-good">
                  <CheckCircle2 size={15} /> parsed — open the match
                </div>
              )}
              {phase === "error" && error && (
                <p className="mt-1 flex max-w-sm items-center gap-2 text-xs text-bad">
                  <TriangleAlert size={14} /> {error}
                </p>
              )}

              {me ? (
                <label className="btn-ghost mt-2 cursor-pointer text-xs">
                  <FileArchive size={14} />
                  Choose a file
                  <input
                    type="file"
                    accept={ACCEPT}
                    className="sr-only"
                    disabled={busy}
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      if (file) void start(file);
                      event.target.value = "";
                    }}
                  />
                </label>
              ) : (
                <p className="mt-2 text-[11px] text-dim">
                  {loading ? "checking your session…" : "sign in first — the file is tied to your account"}
                </p>
              )}
            </div>

            {phase === "done" && matchId && (
              <Link href={`/matches/${matchId}`} className="btn-primary mt-5 text-sm">
                View the match
              </Link>
            )}
          </div>

          <aside className="border-t border-line bg-white/[0.015] p-7 sm:p-9 lg:border-l lg:border-t-0">
            <span className="eyebrow">before you start</span>
            <ul className="mt-4 space-y-3 text-sm text-muted">
              <li>One file per upload; the filename extension must be .dem, .dem.bz2, .dem.gz or .dem.zst.</li>
              <li>Parsing happens on our worker — you can close the tab, the job keeps running.</li>
              <li>Matches are unlisted: only people with the link can open one.</li>
            </ul>
            {!me && !loading && (
              <div className="mt-7 rounded-2xl border border-line bg-white/[0.02] p-4">
                <p className="text-xs text-dim">Sign in to upload and to talk to the coach.</p>
                <div className="mt-3">
                  <AuthButtons showDev={false} />
                </div>
              </div>
            )}
            {me && (
              <div className="mt-7 rounded-2xl border border-line bg-white/[0.02] p-4 text-xs text-dim">
                Signed in as <span className="text-ink">{me.persona_name ?? me.steam_id}</span>. Uploads are
                limited per day.
              </div>
            )}
            <p className="mt-4 text-[11px] text-dim">The API enforces its own per-file size limit.</p>
          </aside>
        </div>
      </div>
    </section>
  );
}
