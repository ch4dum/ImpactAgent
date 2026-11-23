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

  it("a finished write empties the GET cache (R205)", async () => {
    const fetchMock = vi.fn(async () => json({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);
    await api("/me/privacy");
    expect(apiCacheSize()).toBe(1);
    await api("/me/privacy", { method: "PATCH", body: "{}" });
    await Promise.resolve();
    expect(apiCacheSize()).toBe(0);
    await api("/me/privacy");
    expect(fetchMock).toHaveBeenCalledTimes(3);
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

describe("api cache exclusions", () => {
  beforeEach(() => {
    clearApiCache();
    vi.unstubAllGlobals();
  });

  it("never caches polling / quota endpoints", async () => {
    const fetchMock = vi.fn(async () => json({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);
    await api("/uploads/abc");
    await api("/uploads/abc");
    await api("/me/uploads");
    await api("/me/uploads");
    await api("/me/coach/usage");
    await api("/me/coach/usage");
    expect(fetchMock).toHaveBeenCalledTimes(6);
    // a match endpoint stays cacheable
    await api("/matches/x/findings");
    await api("/matches/x/findings");
    expect(fetchMock).toHaveBeenCalledTimes(7);
  });
});
