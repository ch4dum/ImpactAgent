import { API_URL } from "./env";
import { SseParser } from "./sse";
import type { ChatHistoryItem, CoachMeta } from "./types";

/** `service.MAX_HISTORY_CHARS` on the API: a longer item is rejected with 422, so cap it here. */
export const MAX_HISTORY_CHARS = 4000;
/** The coach looks at the last `COACH_MAX_HISTORY` (12) messages; the panel keeps 6 turns. */
export const MAX_HISTORY_ITEMS = 12;

/** `String.slice` counts UTF-16 units and can split a surrogate pair; slice by code point. */
function clip(text: string, limit = MAX_HISTORY_CHARS): string {
  const points = Array.from(text);
  return points.length <= limit ? text : points.slice(0, limit).join("");
}

export class ChatError extends Error {
  status: number;
  code: string | null;
  used?: number;
  limit?: number;
  resets_at?: string | null;

  constructor(status: number, message: string, code: string | null = null) {
    super(message);
    this.name = "ChatError";
    this.status = status;
    this.code = code;
  }
}

export type ChatHandlers = {
  onMeta?: (meta: CoachMeta) => void;
  onDelta?: (text: string) => void;
  onTool?: (name: string) => void;
  onDone?: (usage: { input_tokens: number; output_tokens: number }) => void;
  onError?: (code: string, message: string) => void;
};

type Options = {
  matchId: string;
  message: string;
  history: ChatHistoryItem[];
  signal?: AbortSignal;
  handlers: ChatHandlers;
};

export type ChatResult = { sawDone: boolean; sawError: boolean };

type HistoryTurn = { role: "user" | "assistant"; text: string; error?: string };

/**
 * The history sent with the next message: only complete user → assistant pairs, newest last,
 * at most 12 items, every item ≤ MAX_HISTORY_CHARS (the API rejects, it does not truncate).
 */
export function buildHistory(turns: HistoryTurn[]): ChatHistoryItem[] {
  const clean = turns.filter((turn) => !turn.error && turn.text.trim().length > 0);
  const pairs: ChatHistoryItem[] = [];
  for (let index = 0; index + 1 < clean.length; index += 1) {
    const user = clean[index];
    const assistant = clean[index + 1];
    if (user.role !== "user" || assistant.role !== "assistant") continue;
    pairs.push({ role: "user", text: clip(user.text) });
    pairs.push({ role: "assistant", text: clip(assistant.text) });
  }
  return pairs.slice(-MAX_HISTORY_ITEMS);
}

function dispatch(event: string, data: unknown, handlers: ChatHandlers): string | null {
  const payload = (data ?? {}) as Record<string, unknown>;
  if (event === "meta") {
    handlers.onMeta?.({
      coach: String(payload.coach ?? ""),
      model: String(payload.model ?? ""),
      you: payload.you === null || payload.you === undefined ? null : String(payload.you),
    });
  } else if (event === "delta") {
    handlers.onDelta?.(String(payload.text ?? ""));
  } else if (event === "tool") {
    handlers.onTool?.(String(payload.name ?? ""));
  } else if (event === "done") {
    const usage = (payload.usage ?? {}) as Record<string, unknown>;
    handlers.onDone?.({
      input_tokens: Number(usage.input_tokens ?? 0),
      output_tokens: Number(usage.output_tokens ?? 0),
    });
  } else if (event === "error") {
    handlers.onError?.(String(payload.code ?? "internal_error"), String(payload.message ?? "coach error"));
  }
  return event;
}

/** POST the message and feed the SSE stream to the handlers. Throws ChatError before streaming. */
export async function streamChat({
  matchId,
  message,
  history,
  signal,
  handlers,
}: Options): Promise<ChatResult> {
  const response = await fetch(`${API_URL}/matches/${matchId}/chat`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json", "X-IA-CSRF": "1" },
    body: JSON.stringify({ message, history }),
    signal,
  });
  if (!response.ok || !response.body) {
    let body: Record<string, unknown> = {};
    try {
      body = (await response.json()) as Record<string, unknown>;
    } catch {
      body = {};
    }
    const detail = typeof body.detail === "string" ? body.detail : `coach request failed (${response.status})`;
    const error = new ChatError(response.status, detail, typeof body.code === "string" ? body.code : null);
    if (typeof body.used === "number") error.used = body.used;
    if (typeof body.limit === "number") error.limit = body.limit;
    if (typeof body.resets_at === "string" || body.resets_at === null) {
      error.resets_at = body.resets_at as string | null;
    }
    throw error;
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  let sawDone = false;
  let sawError = false;
  const consume = (event: { event: string; data: unknown }) => {
    const name = dispatch(event.event, event.data, handlers);
    if (name === "done") sawDone = true;
    if (name === "error") sawError = true;
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    for (const event of parser.push(decoder.decode(value, { stream: true }))) consume(event);
  }
  for (const event of parser.flush()) consume(event);
  return { sawDone, sawError };
}
