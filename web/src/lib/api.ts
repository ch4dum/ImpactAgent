import { API_URL } from "./env";

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(status: number, detail: unknown) {
    super(typeof detail === "string" ? detail : `request failed (${status})`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function errorDetail(body: unknown): unknown {
  if (body && typeof body === "object" && "detail" in body) {
    return (body as { detail: unknown }).detail;
  }
  return body;
}

/**
 * GET responses are cached for the session, so switching a match tab (Overview → Replay → Team)
 * does not refetch the scoreboard / findings / registry, and one in-flight request is shared by
 * two components asking for the same URL. Writes never read or fill the cache and empty it once
 * they finish (R205); a failed GET is dropped immediately; `clearApiCache()` (sign-in / sign-out) empties it.
 */
const TTL_MS = 5 * 60_000;
const MAX_ENTRIES = 80;
const cache = new Map<string, { at: number; value: Promise<unknown> }>();

/** Endpoints whose answer changes on its own (polling, quota, job progress) are never cached. */
const NO_CACHE = ["/uploads", "/me/uploads", "/me/coach/usage", "/jobs"];

function cacheablePath(path: string): boolean {
  return !NO_CACHE.some((prefix) => path === prefix || path.startsWith(`${prefix}/`)
    || path.startsWith(`${prefix}?`));
}

export function clearApiCache(): void {
  cache.clear();
}

/** Only for tests / diagnostics: how many GET responses are cached right now. */
export function apiCacheSize(): number {
  return cache.size;
}

async function request<T>(path: string, init: RequestInit): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body && typeof init.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (method !== "GET" && method !== "HEAD") headers.set("X-IA-CSRF", "1");
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    method,
    headers,
    credentials: "include",
    cache: "no-store",
  });
  if (!response.ok) {
    let body: unknown = null;
    try {
      body = await response.json();
    } catch {
      body = null;
    }
    throw new ApiError(response.status, errorDetail(body));
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/**
 * JSON call to the coach API. Cookies are sent on every request (session or nothing).
 * `init.cache === "reload"` bypasses the in-memory cache (a manual refresh).
 */
export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const cacheable = method === "GET" && init.signal === undefined
    && init.cache !== "reload" && cacheablePath(path);
  if (method !== "GET" && method !== "HEAD") {
    // a write (privacy, upload, settings, redaction…) can change any page's data: the cached GETs
    // must not keep showing the old answer for up to TTL_MS (review R205)
    const result = request<T>(path, init);
    void result.then(() => cache.clear(), () => cache.clear());
    return result;
  }
  if (!cacheable) return request<T>(path, init);

  const hit = cache.get(path);
  if (hit && Date.now() - hit.at < TTL_MS) {
    cache.delete(path);              // refresh the LRU order
    cache.set(path, hit);
    return hit.value as Promise<T>;
  }
  const value = request<T>(path, init);
  cache.set(path, { at: Date.now(), value });
  while (cache.size > MAX_ENTRIES) {
    const oldest = cache.keys().next().value;
    if (oldest === undefined) break;
    cache.delete(oldest);
  }
  value.catch(() => {
    // never cache a failure: the next caller retries
    if (cache.get(path)?.value === value) cache.delete(path);
  });
  return value;
}

export function wsUrl(path: string): string {
  return `${API_URL}${path}`;
}
