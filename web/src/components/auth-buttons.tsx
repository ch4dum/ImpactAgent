"use client";

import { LogIn, LogOut, ShieldCheck } from "lucide-react";
import { useState, useSyncExternalStore } from "react";

import { useAuth } from "@/components/auth-provider";
import { api } from "@/lib/api";
import { devLoginAllowed } from "@/lib/devLogin";
import { API_URL } from "@/lib/env";

const noSubscription = () => () => {};

export function AuthButtons({ showDev = true }: { showDev?: boolean }) {
  const { me, loading, refresh, signOut } = useAuth();
  // the hostname is read from the browser only (server snapshot = ""), so a production build
  // never renders the dev button and hydration stays consistent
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
      setError(exc instanceof Error ? exc.message : "dev sign-in failed");
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return <div className="h-9 w-32 animate-pulse rounded-full bg-white/5" aria-hidden />;
  }

  if (me) {
    const initials = (me.persona_name ?? "you").slice(0, 2).toUpperCase();
    return (
      <div className="flex items-center gap-2">
        <span className="flex items-center gap-2 rounded-full border border-line bg-white/[0.03] py-1 pl-1 pr-3">
          <span className="flex h-7 w-7 items-center justify-center rounded-full bg-[linear-gradient(145deg,#ffb020,#ff6a00)] text-[11px] font-bold text-[#160a02]">
            {initials}
          </span>
          <span className="hidden text-xs text-muted sm:inline">{me.persona_name ?? "player"}</span>
        </span>
        <button
          type="button"
          onClick={() => void signOut()}
          className="btn-ghost !px-3 !py-2 text-xs"
          title="Sign out"
        >
          <LogOut size={14} />
          <span className="hidden sm:inline">Sign out</span>
        </button>
      </div>
    );
  }

  return (
    <div className="relative flex shrink-0 items-center gap-1.5 sm:gap-2">
      {showDev && devAllowed && (
        <button
          type="button"
          onClick={() => void devLogin()}
          disabled={busy}
          className="btn-ghost !px-2.5 !py-2 text-xs whitespace-nowrap"
          title="Local development sign-in (never available in production)"
        >
          <ShieldCheck size={14} />
          <span className="hidden sm:inline">Dev sign-in</span>
        </button>
      )}
      <button type="button" onClick={steamLogin} className="btn-primary !px-3 !py-2 text-xs whitespace-nowrap">
        <LogIn size={14} />
        Steam
      </button>
      {error && (
        <span className="absolute right-0 top-11 max-w-56 rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-[11px] text-bad">
          {error}
        </span>
      )}
    </div>
  );
}
