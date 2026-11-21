"use client";

import { useState, useSyncExternalStore } from "react";

import { useAuth } from "@/components/auth-provider";
import { api } from "@/lib/api";
import { devLoginAllowed } from "@/lib/devLogin";
import { API_URL } from "@/lib/env";

const noSubscription = () => () => {};

export function AuthButtons({ showDev = true }: { showDev?: boolean }) {
  const { me, loading, refresh, signOut } = useAuth();
  const hostname = useSyncExternalStore(
    noSubscription,
    () => window.location.hostname,
    () => "",
  );
  const devAllowed = devLoginAllowed(process.env.NODE_ENV, hostname);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const steamLogin = () => {
    const next = `${window.location.origin}/`;
    // the destination is the API origin (a cross-origin URL), not an internal Next.js page
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign(`${API_URL}/auth/steam/login?next=${encodeURIComponent(next)}`);
  };

  const devLogin = async () => {
    setBusy(true);
    setError(null);
    try {
      await api("/auth/dev-login", { method: "POST" });
      await refresh();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "sign-in failed");
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return <span className="h-8 w-24 animate-pulse rounded bg-white/5" aria-hidden />;
  }

  if (me) {
    return (
      <div className="relative flex items-center gap-3">
        <span className="hidden max-w-36 truncate text-[13px] text-muted sm:inline">
          {me.persona_name ?? "signed in"}
        </span>
        <button
          type="button"
          onClick={() => void signOut()}
          className="text-[13px] text-dim underline-offset-4 transition-colors hover:text-ink hover:underline"
        >
          Sign out
        </button>
      </div>
    );
  }

  return (
    <div className="relative flex shrink-0 items-center gap-2">
      {showDev && devAllowed && (
        <button
          type="button"
          onClick={() => void devLogin()}
          disabled={busy}
          className="text-[11px] text-dim underline-offset-4 hover:text-ink hover:underline sm:text-[12px]"
          title="Local development sign-in (never available in production)"
          aria-label="Dev sign-in"
        >
          <span className="hidden sm:inline">Dev sign-in</span>
          <span className="sm:hidden">Dev</span>
        </button>
      )}
      <button type="button" onClick={steamLogin} className="btn-line !px-3.5 !py-1.5 text-[13px]">
        <span className="hidden sm:inline">Sign in with Steam</span>
        <span className="sm:hidden">Sign in</span>
      </button>
      {error && (
        <span className="absolute right-0 top-10 z-50 max-w-56 rounded border border-bad/40 bg-paper px-3 py-2 text-[12px] text-bad">
          {error}
        </span>
      )}
    </div>
  );
}
