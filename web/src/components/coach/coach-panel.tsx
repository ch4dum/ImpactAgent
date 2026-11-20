"use client";

import { Loader2, Send, Sparkles, Square, Wrench } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { AuthButtons } from "@/components/auth-buttons";
import { RichText } from "@/components/coach/rich-text";
import { api } from "@/lib/api";
import { buildHistory, ChatError, streamChat } from "@/lib/chat";
import { COACH_NAME } from "@/lib/env";
import type { CoachMeta, CoachUsage } from "@/lib/types";

type Turn = {
  role: "user" | "assistant";
  text: string;
  tools?: string[];
  error?: string;
};

const MAX_MESSAGE = 2000;

const SUGGESTIONS = [
  "What cost us the most rounds?",
  "Were my deaths traded?",
  "How did our CT economy hold up?",
];

const TOOL_LABEL: Record<string, string> = {
  scoreboard: "the scoreboard",
  player_metrics: "the metrics",
  round_summary: "the rounds",
  kill_list: "the kills",
  metric_info: "the metric registry",
  death_context: "the deaths",
  sql: "the sandbox",
};

export function CoachPanel({ matchId }: { matchId: string }) {
  const { me, loading } = useAuth();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [usage, setUsage] = useState<CoachUsage | null>(null);
  const [meta, setMeta] = useState<CoachMeta | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const scroller = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!me) return;
    api<CoachUsage>("/me/coach/usage")
      .then(setUsage)
      .catch(() => setUsage(null));
  }, [me]);

  useEffect(() => {
    const node = scroller.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [turns, busy]);

  const refreshUsage = useCallback(() => {
    api<CoachUsage>("/me/coach/usage")
      .then(setUsage)
      .catch(() => undefined);
  }, []);

  const send = useCallback(
    async (text: string) => {
      const message = text.trim();
      if (!message || busy) return;
      const history = buildHistory(turns);
      setTurns((prev) => [...prev, { role: "user", text: message }, { role: "assistant", text: "", tools: [] }]);
      setInput("");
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
            onMeta: setMeta,
            onDelta: (delta) => updateLast((turn) => ({ ...turn, text: turn.text + delta })),
            onTool: (name) =>
              updateLast((turn) => ({ ...turn, tools: [...(turn.tools ?? []), name] })),
            onError: (code, errorMessage) =>
              updateLast((turn) => ({ ...turn, error: `${errorMessage} (${code})` })),
          },
        });
        if (!result.sawDone && !result.sawError) {
          updateLast((turn) =>
            turn.error
              ? turn
              : {
                  ...turn,
                  error: turn.text ? "the answer was cut off (connection closed)" : "the coach returned an empty answer",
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
          setNotice("The coach did not answer. Is the API running?");
          updateLast((turn) => ({ ...turn, error: "no answer" }));
        }
      } finally {
        setBusy(false);
        abort.current = null;
        refreshUsage();
      }
    },
    [busy, matchId, refreshUsage, turns],
  );

  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void send(input);
    }
  };

  return (
    <section id="coach" className="card-surface scroll-mt-24 overflow-hidden rounded-4xl">
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-line px-6 py-5">
        <div>
          <span className="eyebrow">the coach</span>
          <h2 className="mt-1 flex items-center gap-2 text-xl font-semibold text-ink">
            <Sparkles size={17} className="text-accent-2" />
            Ask {COACH_NAME}
          </h2>
          <p className="mt-1 max-w-xl text-[12px] leading-relaxed text-muted">
            It reads this match only — the same numbers as above — and answers with the round and the
            time it used. Player names become labels (P1…P10) inside the coach.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-[10px] text-dim">
          {meta?.you && (
            <span className="rounded-full border border-line bg-white/[0.03] px-2.5 py-1">
              you are {meta.you}
            </span>
          )}
          {meta?.model && (
            <span className="rounded-full border border-line bg-white/[0.03] px-2.5 py-1">{meta.model}</span>
          )}
          {usage && (
            <span className="rounded-full border border-line bg-white/[0.03] px-2.5 py-1">
              {usage.used} / {usage.limit} today
            </span>
          )}
        </div>
      </div>

      {loading ? (
        <div className="px-6 py-10">
          <div className="h-16 animate-pulse rounded-2xl bg-white/[0.03]" />
        </div>
      ) : !me ? (
        <div className="flex flex-col items-center gap-3 px-6 py-12 text-center">
          <Sparkles size={20} className="text-accent-2" />
          <p className="max-w-sm text-sm text-muted">
            Sign in to ask about this match. The coach only answers for the uploader, a player in the
            match, or an admin.
          </p>
          <AuthButtons />
        </div>
      ) : (
        <div className="grid gap-0 lg:grid-cols-[1.55fr_0.45fr]">
          <div className="flex min-h-[320px] flex-col">
            <div ref={scroller} className="max-h-[480px] min-h-[220px] flex-1 space-y-4 overflow-y-auto px-5 py-5 sm:px-6">
              {turns.length === 0 && (
                <div className="flex flex-col items-start gap-3">
                  <p className="text-sm text-muted">
                    Start with one of these, or ask your own question about a round, a death or a buy.
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {SUGGESTIONS.map((suggestion) => (
                      <button
                        key={suggestion}
                        type="button"
                        onClick={() => void send(suggestion)}
                        className="rounded-full border border-line bg-white/[0.02] px-3 py-1.5 text-[11px] text-muted transition-colors hover:border-accent/40 hover:text-ink"
                      >
                        {suggestion}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              {turns.map((turn, index) =>
                turn.role === "user" ? (
                  <div key={index} className="flex justify-end">
                    <p className="max-w-[85%] rounded-2xl rounded-br-md bg-[linear-gradient(180deg,rgba(255,176,32,0.16),rgba(255,106,0,0.12))] px-3.5 py-2.5 text-[13px] leading-relaxed text-ink">
                      {turn.text}
                    </p>
                  </div>
                ) : (
                  <div key={index} className="flex justify-start">
                    <div className="max-w-[92%] rounded-2xl rounded-bl-md border border-line bg-white/[0.02] px-3.5 py-2.5 text-[13px] leading-relaxed text-muted">
                      <p className="mb-1 text-[10px] uppercase tracking-[0.16em] text-dim">{COACH_NAME}</p>
                      {turn.tools && turn.tools.length > 0 && (
                        <div className="mb-2 flex flex-wrap gap-1.5">
                          {[...new Set(turn.tools)].map((tool) => (
                            <span
                              key={tool}
                              className="flex items-center gap-1 rounded-full border border-line bg-white/[0.03] px-2 py-0.5 text-[9px] text-dim"
                            >
                              <Wrench size={9} /> {TOOL_LABEL[tool] ?? tool}
                            </span>
                          ))}
                        </div>
                      )}
                      {turn.text ? (
                        <RichText text={turn.text} />
                      ) : turn.error ? null : busy ? (
                        <span className="flex items-center gap-2 text-[12px] text-dim">
                          <Loader2 size={12} className="animate-spin" /> thinking…
                        </span>
                      ) : (
                        <span className="text-[12px] text-dim">no answer</span>
                      )}
                      {turn.error && (
                        <p className="mt-1 text-[11px] text-bad">{turn.error}</p>
                      )}
                    </div>
                  </div>
                ),
              )}
            </div>

            <div className="border-t border-line px-4 py-3 sm:px-6">
              {notice && <p className="mb-2 text-[11px] text-bad">{notice}</p>}
              <div className="flex items-end gap-2">
                <textarea
                  value={input}
                  onChange={(event) => setInput(event.target.value.slice(0, MAX_MESSAGE))}
                  onKeyDown={onKeyDown}
                  rows={2}
                  placeholder={`Ask ${COACH_NAME} about a round, a death, a buy…`}
                  className="min-h-[44px] w-full resize-none rounded-2xl border border-line bg-white/[0.02] px-3 py-2.5 text-[13px] text-ink outline-none transition-colors placeholder:text-dim focus:border-accent/50"
                  disabled={busy}
                />
                {busy ? (
                  <button
                    type="button"
                    onClick={() => abort.current?.abort()}
                    className="btn-ghost mb-0.5 !px-3 !py-2 text-xs"
                    title="Stop the answer"
                  >
                    <Square size={13} /> Stop
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => void send(input)}
                    disabled={!input.trim()}
                    className="btn-primary mb-0.5 !px-3.5 !py-2 text-xs"
                  >
                    <Send size={13} /> Ask
                  </button>
                )}
              </div>
              <p className="mt-1.5 flex justify-between text-[10px] text-dim">
                <span>Enter sends · Shift+Enter for a new line</span>
                <span>{input.length}/{MAX_MESSAGE}</span>
              </p>
            </div>
          </div>

          <aside className="border-t border-line bg-white/[0.015] px-5 py-5 sm:px-6 lg:border-l lg:border-t-0">
            <span className="eyebrow">how it answers</span>
            <ul className="mt-3 space-y-2 text-[11px] leading-relaxed text-muted">
              <li>It diagnoses first, then explains one or two problems with real rounds and times.</li>
              <li>Every claim comes from a tool call you can see above the answer.</li>
              <li>Answers are in the language you ask in.</li>
            </ul>
            {usage?.resets_at && usage.used >= usage.limit && (
              <p className="mt-4 text-[10px] text-dim">
                Daily limit reached; it resets at {new Date(usage.resets_at).toLocaleTimeString("en-GB")}.
              </p>
            )}
          </aside>
        </div>
      )}
    </section>
  );
}
