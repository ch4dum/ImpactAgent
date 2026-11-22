import { beforeEach, describe, expect, it, vi } from "vitest";

import { api, apiCacheSize, clearApiCache } from "./api";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("api GET cache", () => {
  beforeEach(() => {
    clearApiCache();
    vi.unstubAllGlobals();
  });

  it("fetches a URL once and reuses it across tab switches", async () => {
    const fetchMock = vi.fn(async () => json({ players: [] }));
    vi.stubGlobal("fetch", fetchMock);
    const first = await api<{ players: unknown[] }>("/matches/x");
    const second = await api<{ players: unknown[] }>("/matches/x");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(second).toEqual(first);
    expect(apiCacheSize()).toBe(1);
  });

  it("shares one in-flight request between two callers", async () => {
    const fetchMock = vi.fn(async () => json({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);
    const [a, b] = await Promise.all([api("/same"), api("/same")]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(a).toEqual(b);
  });

  it("never caches a failure", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json({ detail: "nope" }, 404))
      .mockResolvedValueOnce(json({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api("/missing")).rejects.toMatchObject({ status: 404 });
    await expect(api("/missing")).resolves.toEqual({ ok: true });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("does not cache writes, and reload bypasses the cache", async () => {
    const fetchMock = vi.fn(async () => json({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);
    await api("/upload", { method: "POST", body: "{}" });
    await api("/upload", { method: "POST", body: "{}" });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    await api("/fresh");
    await api("/fresh", { cache: "reload" });
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("keys on the path", async () => {
    const fetchMock = vi.fn(async (url: string) => json({ url }));
    vi.stubGlobal("fetch", fetchMock);
    await api("/a");
    await api("/b");
    expect(fetchMock).toHaveBeenCalledTimes(2);
    clearApiCache();
    expect(apiCacheSize()).toBe(0);
  });
});
