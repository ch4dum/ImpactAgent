"use client";

import { useCallback, useSyncExternalStore } from "react";

/**
 * Query-string state for the match page (`?tab=replay&round=6&t=34`).
 *
 * The page is a client component and every tab must be linkable, so we read `window.location`
 * and update it through the History API — no server round trip. A tab or round change pushes a
 * history entry (back/forward walks them); a seek (the `t` second) replaces the current entry so
 * scrubbing does not flood the history. `replaceState` does not fire an event, so the hooks share
 * a module-level subscriber list (`useSyncExternalStore`), which also keeps them in sync.
 */
const EVENT = "ia-query";
const listeners = new Set<() => void>();

/** Other client state (the coach drawer) can subscribe to the same query updates. */
export function subscribeQuery(onChange: () => void): () => void {
  listeners.add(onChange);
  return () => {
    listeners.delete(onChange);
  };
}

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

export function writeQuery(patch: Record<string, string | null>, options: { push?: boolean } = {}): void {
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
  const next = `${url.pathname}${url.search}${url.hash}`;
  // a tab or round change is a place you may want to go back to; a seek (t) is not
  if (options.push) window.history.pushState(null, "", next);
  else window.history.replaceState(null, "", next);
  emit();
}

export function useQueryParam(name: string, options: { push?: boolean } = {}): [string | null, (value: string | null) => void] {
  const value = useSyncExternalStore(subscribe, () => readQuery(name), () => null);
  const push = Boolean(options.push);
  const set = useCallback((next: string | null) => writeQuery({ [name]: next }, { push }), [name, push]);
  return [value, set];
}
