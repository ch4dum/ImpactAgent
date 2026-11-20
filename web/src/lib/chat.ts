import { API_URL } from "./env";
import { SseParser } from "./sse";
import type { ChatHistoryItem } from "./types";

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
  onMeta?: (meta: { coach: string; model: string; you: string | null }) => void;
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

function dispatch(event: string, data: unknown, handlers: ChatHandlers) {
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
}

/** POST the message and feed the SSE stream to the handlers. Throws ChatError before streaming. */
export async function streamChat({ matchId, message, history, signal, handlers }: Options): Promise<void> {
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
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    for (const event of parser.push(decoder.decode(value, { stream: true }))) {
      dispatch(event.event, event.data, handlers);
    }
  }
  for (const event of parser.flush()) dispatch(event.event, event.data, handlers);
}
