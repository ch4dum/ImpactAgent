/**
 * Minimal SSE parser for `POST /matches/{id}/chat` (coach.md §7).
 *
 * Frames are `event: <name>\ndata: <json>\n\n`. The stream arrives in arbitrary chunks, so the
 * parser keeps a buffer and only emits complete frames; a frame with no `event:` is ignored.
 */
export type SseEvent = { event: string; data: unknown };

export class SseParser {
  private buffer = "";

  push(chunk: string): SseEvent[] {
    this.buffer += chunk.replace(/\r\n/g, "\n");
    const events: SseEvent[] = [];
    let index = this.buffer.indexOf("\n\n");
    while (index >= 0) {
      const frame = this.buffer.slice(0, index);
      this.buffer = this.buffer.slice(index + 2);
      const parsed = parseFrame(frame);
      if (parsed) events.push(parsed);
      index = this.buffer.indexOf("\n\n");
    }
    return events;
  }

  /** Anything left when the stream closed (normally empty). */
  flush(): SseEvent[] {
    const rest = this.buffer;
    this.buffer = "";
    const parsed = rest.trim() ? parseFrame(rest) : null;
    return parsed ? [parsed] : [];
  }
}

function parseFrame(frame: string): SseEvent | null {
  let event = "";
  const data: string[] = [];
  for (const line of frame.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  if (!event || data.length === 0) return null;
  const raw = data.join("\n");
  try {
    return { event, data: JSON.parse(raw) };
  } catch {
    return { event, data: raw };
  }
}
