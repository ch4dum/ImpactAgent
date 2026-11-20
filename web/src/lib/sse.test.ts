import { describe, expect, it } from "vitest";

import { SseParser } from "./sse";

describe("SseParser", () => {
  it("parses complete frames and JSON payloads", () => {
    const parser = new SseParser();
    const events = parser.push('event: meta\ndata: {"coach":"Agent"}\n\nevent: delta\ndata: {"text":"hi"}\n\n');
    expect(events).toEqual([
      { event: "meta", data: { coach: "Agent" } },
      { event: "delta", data: { text: "hi" } },
    ]);
  });

  it("waits for the frame to be complete across chunk boundaries", () => {
    const parser = new SseParser();
    expect(parser.push("event: delta\nda")).toEqual([]);
    expect(parser.push('ta: {"text":"a"}\n')).toEqual([]);
    expect(parser.push("\n")).toEqual([{ event: "delta", data: { text: "a" } }]);
  });

  it("handles CRLF and multi-line data", () => {
    const parser = new SseParser();
    const events = parser.push('event: delta\r\ndata: {"text":\r\ndata: "x"}\r\n\r\n');
    expect(events).toEqual([{ event: "delta", data: { text: "x" } }]);
  });

  it("ignores frames without an event name and flushes a tail", () => {
    const parser = new SseParser();
    expect(parser.push('data: {"n":1}\n\n')).toEqual([]);
    expect(parser.flush()).toEqual([]);
    const tail = parser.push('event: done\ndata: {"usage":{}}');
    expect(tail).toEqual([]);
    expect(parser.flush()).toEqual([{ event: "done", data: { usage: {} } }]);
  });
});
