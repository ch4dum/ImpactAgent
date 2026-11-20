import { describe, expect, it, vi } from "vitest";

import { buildHistory, ChatError, MAX_HISTORY_CHARS, streamChat } from "./chat";

describe("buildHistory", () => {
  const turns = [
    { role: "user" as const, text: "first" },
    { role: "assistant" as const, text: "answer one" },
    { role: "user" as const, text: "second" },
    { role: "assistant" as const, text: "answer two" },
  ];

  it("keeps complete user → assistant pairs in order", () => {
    expect(buildHistory(turns)).toEqual([
      { role: "user", text: "first" },
      { role: "assistant", text: "answer one" },
      { role: "user", text: "second" },
      { role: "assistant", text: "answer two" },
    ]);
  });

  it("skips turns with an error (a stopped answer) together with their question", () => {
    const withError = [...turns, { role: "user" as const, text: "third" }, {
      role: "assistant" as const, text: "half", error: "stopped",
    }];
    expect(buildHistory(withError)).toHaveLength(4);
    expect(buildHistory(withError).at(-1)).toEqual({ role: "assistant", text: "answer two" });
  });

  it("caps every item at the API's history limit (it rejects, it does not truncate)", () => {
    const long = "x".repeat(MAX_HISTORY_CHARS + 500);
    const history = buildHistory([{ role: "user", text: long }, { role: "assistant", text: long }]);
    expect(history).toHaveLength(2);
    expect(history[0].text).toHaveLength(MAX_HISTORY_CHARS);
    expect(history[1].text).toHaveLength(MAX_HISTORY_CHARS);
  });

  it("never leaves half a surrogate pair when it clips an emoji", () => {
    const emoji = "😀".repeat(MAX_HISTORY_CHARS);
    const [user] = buildHistory([{ role: "user", text: emoji }, { role: "assistant", text: "ok" }]);
    expect(Array.from(user.text)).toHaveLength(MAX_HISTORY_CHARS);
    expect(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])/.test(user.text)).toBe(false);
  });

  it("keeps at most 12 items (6 turns)", () => {
    const many = Array.from({ length: 10 }, (_, index) => [
      { role: "user" as const, text: `q${index}` },
      { role: "assistant" as const, text: `a${index}` },
    ]).flat();
    const history = buildHistory(many);
    expect(history).toHaveLength(12);
    expect(history[0].text).toBe("q4");
    expect(history[11].text).toBe("a9");
  });

  it("ignores an incomplete trailing pair", () => {
    expect(buildHistory([{ role: "user", text: "only" }])).toEqual([]);
  });
});

describe("streamChat error handling", () => {
  it("surfaces the quota body (used/limit/resets_at) from a 429", async () => {
    vi.stubGlobal("fetch", async () => new Response(
      JSON.stringify({ detail: "daily coach limit reached", code: "quota_exceeded", used: 30, limit: 30, resets_at: "2026-11-22T00:00:00Z" }),
      { status: 429, headers: { "Content-Type": "application/json" } },
    ));
    await expect(streamChat({ matchId: "m", message: "hi", history: [], handlers: {} }))
      .rejects.toMatchObject({ status: 429, code: "quota_exceeded", used: 30, limit: 30 });
    vi.unstubAllGlobals();
  });

  it("keeps the HTTP status when the body is not JSON (422 with a list detail)", async () => {
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ detail: [{ msg: "too long" }] }), {
      status: 422,
      headers: { "Content-Type": "application/json" },
    }));
    const error = await streamChat({ matchId: "m", message: "hi", history: [], handlers: {} })
      .catch((exc: unknown) => exc);
    expect(error).toBeInstanceOf(ChatError);
    expect((error as ChatError).status).toBe(422);
    expect((error as ChatError).message).toBe("coach request failed (422)");
    vi.unstubAllGlobals();
  });
});
