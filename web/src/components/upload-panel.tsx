"use client";

import { CloudUpload, Loader2 } from "lucide-react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { AuthButtons } from "@/components/auth-buttons";
import { useAuth } from "@/components/auth-provider";
import { api, ApiError } from "@/lib/api";
import { fileSize } from "@/lib/format";
import { hashFile, putToPresigned } from "@/lib/hash";
import type { UploadCreate, UploadRequest } from "@/lib/types";

type Phase = "idle" | "hashing" | "uploading" | "processing" | "done" | "error";

const STEPS: { key: Phase[]; label: string }[] = [
  { key: ["hashing"], label: "hash" },
  { key: ["uploading"], label: "upload" },
  { key: ["processing", "done"], label: "parse" },
];

const ACCEPT = ".dem,.dem.bz2,.dem.gz,.dem.zst";

function humanError(exc: unknown): string {
  if (exc instanceof ApiError) {
    if (exc.status === 401) return "Sign in first, then drop the file again.";
    if (exc.status === 413) return "That file is larger than the upload limit.";
    if (typeof exc.detail === "string") return exc.detail;
    return "The upload did not go through. Try again.";
  }
  if (exc instanceof Error && exc.message) {
    if (/cors|failed to fetch|network/i.test(exc.message)) {
      return "The browser could not reach storage. Try again in a moment.";
    }
    return exc.message;
  }
  return "The upload did not go through. Try again.";
}

export function UploadPanel() {
  const { me, loading } = useAuth();
  const router = useRouter();
  const [phase, setPhase] = useState<Phase>("idle");
  const [progress, setProgress] = useState(0);
  const [fileName, setFileName] = useState<string | null>(null);
  const [size, setSize] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [matchId, setMatchId] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const mounted = useRef(true);
  const navigated = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    if (phase !== "done" || !matchId || navigated.current) return;
    navigated.current = true;
    const timer = window.setTimeout(() => router.push(`/matches/${matchId}`), 900);
    return () => window.clearTimeout(timer);
  }, [phase, matchId, router]);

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
          setError(request.error ? "The demo could not be parsed. Try another file." : `The upload ${request.status}.`);
          return;
        }
        setPhase("processing");
      } catch (exc) {
        if (!mounted.current) return;
        if (exc instanceof ApiError && exc.status === 401) {
          setPhase("error");
          setError("Your session expired. Sign in again, then drop the file.");
          return;
        }
      }
    }
    if (mounted.current) {
      setPhase("error");
      setError("Parsing is taking longer than usual. The match will appear in your list when it finishes.");
    }
  }, []);

  const start = useCallback(
    async (file: File) => {
      if (!me) {
        setError("Sign in first, then drop the file again.");
        return;
      }
      setError(null);
      setMatchId(null);
      navigated.current = false;
      setFileName(file.name);
      setSize(file.size);
      setProgress(0);
      if (!/\.dem(\.bz2|\.gz|\.zst)?$/i.test(file.name)) {
        setPhase("error");
        setError("Choose a .dem file. Compressed .dem.bz2, .dem.gz and .dem.zst also work.");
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
        setError(humanError(exc));
      }
    },
    [me, poll],
  );

  const busy = phase === "hashing" || phase === "uploading" || phase === "processing";
  const activeStep = STEPS.findIndex((step) => step.key.includes(phase));

  const onDrop = (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    if (busy) return;
    const file = event.dataTransfer.files?.[0];
    if (file) void start(file);
  };

  return (
    <section>
      <h1 className="display text-display text-ink sm:text-display-lg">Upload a demo</h1>
      <p className="mt-2 max-w-[52ch] text-title leading-relaxed text-muted">
        One match file. It is hashed in your browser, uploaded once, then parsed on the worker.
        When it is ready the match opens by itself.
      </p>

      <div className="mt-stack-lg grid gap-stack border-t border-line pt-5 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div>
          <p className="num text-caption text-dim">Step 1</p>
          <h2 className="mt-1 text-lead text-ink">Get the demo file</h2>
          <ul className="mt-2 space-y-1.5 text-body leading-relaxed text-muted">
            <li>
              <span className="text-ink">In the game:</span> open the scoreboard, choose{" "}
              <span className="text-ink">Watch</span> → <span className="text-ink">Download</span> for
              the match you just played. The file is saved to your game folder as{" "}
              <span className="num text-caption">.dem</span>.
            </li>
            <li>
              <span className="text-ink">FACEIT:</span> the match room has a{" "}
              <span className="text-ink">Download demo</span> link. The download is a{" "}
              <span className="num text-caption">.dem.gz</span> or <span className="num text-caption">.dem.bz2</span>;
              upload it as it is.
            </li>
            <li>Zipped archives are fine too (bzip2, gzip, zstd) — no need to unpack anything.</li>
          </ul>
          {/* owner: drop a screenshot of the in-game download step here */}
        </div>
        <div>
          <p className="num text-caption text-dim">Step 2</p>
          <h2 className="mt-1 text-lead text-ink">Drop it below</h2>
          <p className="mt-2 text-body leading-relaxed text-muted">
            One file per match, up to the upload limit. The same file uploaded twice opens the
            existing match instead of parsing it again. You do not need to keep the page open, but
            the match appears the moment the parse finishes.
          </p>
        </div>
      </div>

      <div
        onDragOver={(event) => {
          event.preventDefault();
          if (!busy) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className="mt-stack-lg flex min-h-[380px] flex-col items-center justify-center border border-dashed px-6 py-16 text-center transition-colors sm:min-h-[440px]"
        style={{
          borderColor: dragging ? "var(--color-signal)" : "var(--color-line-strong)",
          background: dragging ? "var(--color-signal-soft)" : "transparent",
        }}
      >
        {phase === "done" && matchId ? (
          <>
            <p className="text-heading-lg text-ink">Match ready</p>
            <p className="mt-1 text-body text-muted">Opening the match…</p>
            <Link href={`/matches/${matchId}`} className="btn-line mt-5 text-body">
              Open it now
            </Link>
          </>
        ) : loading ? (
          <Loader2 size={22} className="animate-spin text-dim" />
        ) : !me ? (
          <>
            <CloudUpload size={26} className="text-dim" />
            <p className="mt-4 text-heading text-ink">Sign in to upload</p>
            <p className="mt-1 max-w-[44ch] text-body leading-relaxed text-muted">
              The file is tied to your account. Sign in, then drop it here.
            </p>
            <div className="mt-5">
              <AuthButtons showDev={false} />
            </div>
          </>
        ) : (
          <>
            <span className="flex h-12 w-12 items-center justify-center border border-line-strong">
              {busy ? <Loader2 size={20} className="animate-spin text-signal" /> : <CloudUpload size={20} className="text-ink" />}
            </span>
            {busy ? (
              <>
                <p className="mt-5 max-w-[36ch] truncate text-title text-ink">{fileName}</p>
                <p className="mt-1 text-caption text-dim">
                  {phase === "hashing"
                    ? `hashing · ${Math.round(progress * 100)}%`
                    : phase === "uploading"
                      ? `uploading · ${Math.round(progress * 100)}%`
                      : "parsing on the worker"}
                  {size ? ` · ${fileSize(size)}` : ""}
                </p>
                <div className="mt-4 h-[3px] w-56 overflow-hidden bg-white/10">
                  <div
                    className="h-full bg-signal transition-[width] duration-200"
                    style={{
                      width: `${phase === "processing" ? 100 : Math.max(2, progress * 100)}%`,
                      opacity: phase === "processing" ? 0.4 : 1,
                    }}
                  />
                </div>
              </>
            ) : (
              <>
                <p className="mt-5 text-heading text-ink">Drop your demo here</p>
                <p className="mt-1 text-body text-muted">
                  .dem, .dem.bz2, .dem.gz or .dem.zst · one file at a time
                </p>
                <label className="btn-primary mt-stack cursor-pointer text-body">
                  Choose a file
                  <input
                    type="file"
                    accept={ACCEPT}
                    className="sr-only"
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      if (file) void start(file);
                      event.target.value = "";
                    }}
                  />
                </label>
              </>
            )}
          </>
        )}

        {phase === "error" && error ? (
          <p className="mt-4 max-w-[48ch] text-body leading-relaxed text-bad">{error}</p>
        ) : null}
      </div>

      <ol className="mt-4 flex flex-wrap items-center gap-x-stack gap-y-2 text-caption">
        {STEPS.map((step, index) => {
          const state = phase === "done" || index < activeStep
            ? "done"
            : index === activeStep
              ? "active"
              : "todo";
          return (
            <li
              key={step.label}
              className={
                state === "done"
                  ? "text-ink"
                  : state === "active"
                    ? "text-signal"
                    : "text-dim"
              }
            >
              <span className="num mr-1">{state === "done" ? "✓" : index + 1}</span>
              {step.label}
              {index < STEPS.length - 1 ? <span className="ml-6 text-dim" aria-hidden>→</span> : null}
            </li>
          );
        })}
      </ol>

      <p className="mt-3 max-w-[62ch] text-caption leading-relaxed text-dim">
        Parsing runs on the server. You can close this tab; the match stays in your list. A demo
        you already uploaded links to the same match instead of a second copy.
      </p>
    </section>
  );
}
