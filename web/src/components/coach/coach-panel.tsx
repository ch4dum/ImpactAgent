"use client";

import { Loader2, Send, Square, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { AuthButtons } from "@/components/auth-buttons";
import { RichText } from "@/components/coach/rich-text";
import { api } from "@/lib/api";
import { buildHistory, ChatError, streamChat } from "@/lib/chat";
import { COACH_NAME } from "@/lib/env";
import { citedRounds } from "@/lib/rounds";
import type { CoachUsage } from "@/lib/types";

type Turn = {
  role: "user" | "assistant";
  text: string;
  error?: string;
};

const MAX_MESSAGE = 2000;

type Props = {
  matchId: string;
  roundsPlayed: number;
  suggestions: string[];
  open: boolean;
  onClose: () => void;
  draft: string;
  onDraft: (value: string) => void;
  onRound: (round: number) => void;
};

export function CoachPanel({ matchId, roundsPlayed, suggestions, open, onClose, draft, onDraft, onRound }: Props) {
  const { me, loading } = useAuth();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [usage, setUsage] = useState<CoachUsage | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [anonymousSample, setAnonymousSample] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  // Escape closes the drawer; when it opens, the cursor is already in the question box. The page
  // behind stops scrolling, so the map / table does not move under the drawer on a phone.
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const timer = window.setTimeout(() => input.current?.focus(), 40);
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = previous;
      window.clearTimeout(timer);
    };
  }, [open, onClose]);

  useEffect(() => {
    if (!me) return;
    api<CoachUsage>("/me/coach/usage")
      .then(setUsage)
      .catch(() => setUsage(null));
  }, [me]);

  // The landing's sample match is open to anonymous readers (next-phase §A). Ask the API which
  // match that is instead of hardcoding an id: no sample configured -> the sign-in note stays.
  useEffect(() => {
    if (me) {
      setAnonymousSample(false);
      return;
    }
    let cancelled = false;
    api<{ match: { match_id: string } }>("/sample")
      .then((body) => {
        if (!cancelled) setAnonymousSample(body.match.match_id === matchId);
      })
      .catch(() => {
        if (!cancelled) setAnonymousSample(false);
      });
    return () => {
      cancelled = true;
    };
  }, [me, matchId]);

  useEffect(() => {
    const node = scroller.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [turns, busy]);

  const refreshUsage = useCallback(() => {
    if (!me) return;
    api<CoachUsage>("/me/coach/usage")
      .then(setUsage)
      .catch(() => undefined);
  }, [me]);

  const send = useCallback(
    async (text: string) => {
      const message = text.trim();
      if (!message || busy) return;
      const history = buildHistory(turns);
      setTurns((prev) => [...prev, { role: "user", text: message }, { role: "assistant", text: "" }]);
      onDraft("");
      setNotice(null);
      setBusy(true);
      const controller = new AbortController();
      abort.current = controller;
      const updateLast = (patch: (turn: Turn) => Turn) => {
        setTurns((prev) => {
          if (prev.length === 0) return prev;
          const next = [...prev];
          next[next.length - 1] = patch(next[next.length - 1]);
          return next;
        });
      };
      try {
        const result = await streamChat({
          matchId,
          message,
          history,
          signal: controller.signal,
          handlers: {
            onDelta: (delta) => updateLast((turn) => ({ ...turn, text: turn.text + delta })),
            onError: (code, errorMessage) => {
              void code;
              updateLast((turn) => ({ ...turn, error: errorMessage }));
            },
          },
        });
        if (!result.sawDone && !result.sawError) {
          updateLast((turn) =>
            turn.error
              ? turn
              : {
                  ...turn,
                  error: turn.text ? "the answer stopped early" : "the coach returned an empty answer",
                },
          );
        }
      } catch (exc) {
        if (exc instanceof DOMException && exc.name === "AbortError") {
          updateLast((turn) => ({ ...turn, error: "stopped" }));
        } else if (exc instanceof ChatError) {
          setNotice(exc.message);
          if (exc.code === "quota_exceeded" && exc.limit !== undefined) {
            setUsage({ used: exc.used ?? exc.limit, limit: exc.limit, resets_at: exc.resets_at ?? null });
          }
          updateLast((turn) => ({ ...turn, error: exc.message }));
        } else {
          setNotice("The coach did not answer. Try again.");
          updateLast((turn) => ({ ...turn, error: "no answer" }));
        }
      } finally {
        setBusy(false);
        abort.current = null;
        refreshUsage();
      }
    },
    [busy, matchId, onDraft, refreshUsage, turns],
  );

  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void send(draft);
    }
  };

  const body = loading ? (
    <div className="px-1 py-8">
      <div className="h-16 animate-pulse bg-white/[0.03]" />
    </div>
  ) : !me && !anonymousSample ? (
    <div className="py-6">
      <p className="text-body leading-relaxed text-muted">
        Sign in to ask about this match. The coach answers the uploader, a player in the match, or
        an admin.
      </p>
      <div className="mt-3">
        <AuthButtons showDev={false} />
      </div>
    </div>
  ) : (
    <div className="flex min-h-0 flex-1 flex-col">
      <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto" aria-live="polite">
        {turns.length === 0 ? (
          <div>
            <p className="text-body leading-relaxed text-muted">
              Ask about a round, a death or a buy. Start here:
            </p>
            {!me ? (
              <p className="mt-1 text-caption leading-relaxed text-dim">
                Public sample match: a few questions per day work without signing in.
              </p>
            ) : null}
            <div className="mt-2">
              {suggestions.map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  onClick={() => void send(suggestion)}
                  className="flex w-full items-start justify-between gap-3 border-t border-line py-2.5 text-left text-body text-ink transition-colors hover:text-signal"
                >
                  <span>{suggestion}</span>
                  <span aria-hidden className="text-dim">→</span>
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="space-y-4 py-1">
            {turns.map((turn, index) =>
              turn.role === "user" ? (
                <p key={index} className="border-l-2 border-line-strong pl-3 text-body leading-relaxed text-muted">
                  {turn.text}
                </p>
              ) : (
                <div key={index} className="text-body leading-relaxed text-ink/90">
                  {turn.text ? (
                    <>
                      <div className="answer">
                        <RichText text={turn.text} onRound={onRound} maxRound={roundsPlayed} />
                      </div>
                      <Sources text={turn.text} maxRound={roundsPlayed} />
                    </>
                  ) : turn.error ? null : busy ? (
                    <span className="flex items-center gap-2 text-caption text-dim">
                      <Loader2 size={12} className="animate-spin" /> reading the match…
                    </span>
                  ) : null}
                  {turn.error ? <p className="mt-1 text-caption text-bad">{turn.error}</p> : null}
                </div>
              ),
            )}
          </div>
        )}
      </div>

      <div className="mt-3 border-t border-line pt-3">
        {notice ? <p className="mb-2 text-caption text-bad">{notice}</p> : null}
        <div className="flex items-end gap-2">
          <textarea
            ref={input}
            value={draft}
            onChange={(event) => onDraft(event.target.value.slice(0, MAX_MESSAGE))}
            onKeyDown={onKeyDown}
            rows={2}
            placeholder="Ask about a round, a death, a buy…"
            className="min-h-[46px] w-full resize-none border border-line bg-transparent px-2.5 py-2 text-body text-ink outline-none transition-colors placeholder:text-dim focus:border-line-strong"
            disabled={busy}
            aria-label="Ask the coach"
          />
          {busy ? (
            <button
              type="button"
              onClick={() => abort.current?.abort()}
              className="btn-line mb-0.5 !px-3 !py-2 text-caption"
              title="Stop the answer"
            >
              <Square size={12} /> Stop
            </button>
          ) : (
            <button
              type="button"
              onClick={() => void send(draft)}
              disabled={!draft.trim()}
              className="btn-primary mb-0.5 !px-3.5 !py-2 text-caption"
            >
              <Send size={12} /> Ask
            </button>
          )}
        </div>
        <p className="mt-1.5 flex justify-between text-micro text-dim">
          <span>Enter sends · Shift+Enter for a new line</span>
          <span>{draft.length}/{MAX_MESSAGE}</span>
        </p>
      </div>
    </div>
  );

  const quota = usage ? `${Math.max(0, usage.limit - usage.used)} left today` : null;

  return (
    <>
      {open ? (
        <>
          <div
            className="fixed inset-0 z-40 bg-black/50 backdrop-blur-[1px] lg:hidden"
            onClick={onClose}
            aria-hidden
          />
          <aside
            id="coach-drawer"
            aria-label={`Ask ${COACH_NAME}`}
            className="drawer-in fixed inset-y-0 right-0 z-50 flex w-full flex-col border-l border-line bg-paper shadow-[-24px_0_60px_rgba(0,0,0,0.55)] sm:max-w-[440px]"
          >
            <div className="flex items-baseline gap-3 border-b border-line px-5 py-4">
              <div className="min-w-0">
                <h2 className="text-title font-medium text-ink">Ask {COACH_NAME}</h2>
                <p className="mt-0.5 text-micro text-dim">
                  {quota ?? "one match · the replay and the numbers"}
                </p>
              </div>
              <button
                type="button"
                onClick={onClose}
                className="ml-auto flex items-center gap-1 text-caption text-muted transition-colors hover:text-ink"
                aria-label="Close the coach"
              >
                <X size={15} /> close
              </button>
            </div>
            <div className="flex min-h-0 flex-1 flex-col overflow-hidden px-5 pb-4 pt-4">{body}</div>
          </aside>
        </>
      ) : null}
    </>
  );
}

function Sources({ text, maxRound }: { text: string; maxRound: number }) {
  const rounds = citedRounds(text, maxRound);
  if (!rounds.length) return null;
  return (
    <p className="mt-1.5 text-caption text-dim">
      from {rounds.length === 1 ? "round" : "rounds"} {rounds.join(", ")}
    </p>
  );
}
