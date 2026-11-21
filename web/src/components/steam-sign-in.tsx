"use client";

import { API_URL } from "@/lib/env";

/**
 * The landing's primary action (next-phase §A): the whole Steam OpenID flow happens on the API
 * (`/auth/steam/login` -> steamcommunity.com -> `/auth/steam/callback`), so this is a full-page
 * navigation, not a fetch. `next` only accepts the current web origin.
 */
export function SteamSignIn({ className = "btn-primary", label = "Sign in with Steam",
                              next = "/" }: { className?: string; label?: string; next?: string }) {
  const start = () => {
    const target = `${window.location.origin}${next}`;
    // the destination is the API origin (a cross-origin URL), not an internal Next.js page
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign(`${API_URL}/auth/steam/login?next=${encodeURIComponent(target)}`);
  };
  return (
    <button type="button" onClick={start} className={className}>
      {label}
    </button>
  );
}
