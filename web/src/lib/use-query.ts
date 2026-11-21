"use client";

import { useCallback, useSyncExternalStore } from "react";

/**
 * Query-string state for the match page (`?tab=replay&round=6&t=34`).
 *
 * The page is a client component and every tab must be linkable, so we read `window.location`
 * and update it with `history.replaceState` — no server round trip, and back/forward still works
 * (`popstate`). `replaceState` does not fire an event, so the hooks share a module-level
 * subscriber list (`useSyncExternalStore`, which also keeps them in sync with each other).
 */
const EVENT = "ia-query";
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) listener();
}

function subscribe(onChange: () => void): () => void {
  const notify = () => onChange();
  listeners.add(notify);
  window.addEventListener("popstate", notify);
  window.addEventListener(EVENT, notify);
  return () => {
    listeners.delete(notify);
    window.removeEventListener("popstate", notify);
    window.removeEventListener(EVENT, notify);
  };
}

export function readQuery(name: string): string | null {
  if (typeof window === "undefined") return null;
  return new URLSearchParams(window.location.search).get(name);
}

export function writeQuery(patch: Record<string, string | null>): void {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  let changed = false;
  for (const [key, value] of Object.entries(patch)) {
    if (value === null || value === "") {
      if (url.searchParams.has(key)) {
        url.searchParams.delete(key);
        changed = true;
      }
    } else if (url.searchParams.get(key) !== value) {
      url.searchParams.set(key, value);
      changed = true;
    }
  }
  if (!changed) return;
  window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
  emit();
}

export function useQueryParam(name: string): [string | null, (value: string | null) => void] {
  const value = useSyncExternalStore(subscribe, () => readQuery(name), () => null);
  const set = useCallback((next: string | null) => writeQuery({ [name]: next }), [name]);
  return [value, set];
}
