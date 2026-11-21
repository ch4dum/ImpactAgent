"use client";

import { Home, LogOut, Search, Settings, Upload, User, Video } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { SiteFooter } from "@/components/site-footer";
import { SiteHeader } from "@/components/site-header";
import { api } from "@/lib/api";
import { PRODUCT_NAME } from "@/lib/env";
import type { Me } from "@/lib/types";

type PlayerMatch = {
  match_id: string;
  map: string;
  played_at: string;
  score_a: number;
  score_b: number;
  winner: string;
  team: "a" | "b";
  kills: number;
  deaths: number;
  assists: number;
  impact: number | null;
};

const NAV = [
  { href: "/", label: "Home", icon: Home },
  { href: "/matches", label: "Matches", icon: Video },
  { href: "/coach", label: "Ask Coach", icon: Search },
];

/**
 * The signed-in frame (sidebar + top bar + mobile bottom bar) and the public frame (marketing
 * header). The account is read once here; a page never repeats the chrome.
 */
export function AppShell({ children }: { children: React.ReactNode }) {
  const { me, loading } = useAuth();
  if (loading || !me) {
    return (
      <>
        <SiteHeader />
        <main className="shell pb-28 pt-8 sm:pt-12">{children}</main>
        <SiteFooter />
      </>
    );
  }
  return (
    <div className="min-h-screen lg:pl-[212px]">
      <Sidebar me={me} />
      <TopBar me={me} />
      <main className="px-4 pb-28 pt-4 sm:px-7 sm:pb-12 lg:pb-12">{children}</main>
      <MobileBar me={me} />
    </div>
  );
}

function useActive(href: string): boolean {
  const path = usePathname() ?? "/";
  if (href === "/") return path === "/";
  return path === href || path.startsWith(`${href}/`);
}

function Sidebar({ me }: { me: Me }) {
  return (
    <aside className="fixed inset-y-0 left-0 z-40 hidden w-[212px] flex-col border-r border-line bg-paper lg:flex">
      <Link href="/" className="flex h-16 items-center gap-2.5 px-5">
        <span className="display text-[16px] font-semibold text-ink">{PRODUCT_NAME}</span>
      </Link>
      <nav aria-label="Main" className="flex flex-1 flex-col gap-0.5 px-3">
        {NAV.map((item) => (
          <NavLink key={item.href} href={item.href} label={item.label} icon={item.icon} />
        ))}
        <div className="mt-2 border-t border-line pt-2">
          <NavLink href={`/players/${me.steam_id}`} label="Profile" icon={User} />
          <NavLink href="/settings" label="Settings" icon={Settings} />
        </div>
      </nav>
      <div className="px-5 py-4 text-[10px] text-dim">{PRODUCT_NAME}</div>
    </aside>
  );
}

function NavLink({ href, label, icon: Icon }: { href: string; label: string; icon: typeof Home }) {
  const active = useActive(href);
  return (
    <Link href={href} aria-current={active ? "page" : undefined}
      className={`flex items-center gap-2.5 rounded-[3px] px-2.5 py-2 text-[13px] transition-colors ${
        active ? "bg-white/[0.07] text-ink" : "text-muted hover:bg-white/[0.04] hover:text-ink"}`}>
      <Icon size={15} strokeWidth={1.7} />
      {label}
    </Link>
  );
}

function TopBar({ me }: { me: Me }) {
  return (
    <header className="sticky top-0 z-30 flex h-16 items-center gap-3 border-b border-line bg-paper/95 px-4 backdrop-blur sm:px-7">
      <Link href="/" className="display mr-1 text-[15px] font-semibold text-ink lg:hidden">
        {PRODUCT_NAME}
      </Link>
      <div className="mr-auto hidden w-full max-w-[420px] sm:block">
        <SearchBox steamId={me.steam_id} />
      </div>
      <Link href="/matches" aria-label="Search matches" className="flex h-9 items-center px-1 text-muted sm:hidden">
        <Search size={17} />
      </Link>
      <Link href="/upload" className="ml-auto btn-primary !px-3 !py-2 text-[12px] sm:ml-0">
        <Upload size={13} /> <span className="hidden sm:inline">Upload</span>
      </Link>
      <AccountMenu me={me} />
    </header>
  );
}

function SearchBox({ steamId }: { steamId: string }) {
  const router = useRouter();
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<PlayerMatch[]>([]);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    api<{ matches: PlayerMatch[] }>(`/players/${steamId}/matches?limit=100`)
      .then((body) => {
        if (!cancelled) setMatches(body.matches);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [steamId]);

  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false);
    };
    window.addEventListener("mousedown", onClick);
    return () => window.removeEventListener("mousedown", onClick);
  }, []);

  const results = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return [];
    return matches
      .filter((match) => match.map.replace(/^de_/, "").includes(needle)
        || `${match.score_a}:${match.score_b}`.includes(needle))
      .slice(0, 6);
  }, [matches, query]);

  const submit = () => {
    const needle = query.trim();
    if (/^\d{17}$/.test(needle)) {
      router.push(`/players/${needle}`);
      setOpen(false);
      return;
    }
    if (results.length) {
      router.push(`/matches/${results[0].match_id}`);
      setOpen(false);
      return;
    }
    router.push(`/matches?q=${encodeURIComponent(needle)}`);
  };

  return (
    <div ref={box} className="relative mr-auto w-full max-w-[420px]">
      <form onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}>
        <Search size={13} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-dim" />
        <input value={query}
          onChange={(event) => {
            setQuery(event.target.value);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          placeholder="Search your matches (map, score) or paste a Steam id"
          aria-label="Search matches"
          className="h-9 w-full border border-line bg-transparent pl-8 pr-3 text-[12px] text-ink outline-none placeholder:text-dim focus:border-line-strong" />
      </form>
      {open && results.length ? (
        <ul className="absolute inset-x-0 top-10 z-40 border border-line bg-raise p-1 shadow-xl">
          {results.map((match) => (
            <li key={match.match_id}>
              <Link href={`/matches/${match.match_id}`} onClick={() => setOpen(false)}
                className="flex items-baseline justify-between gap-3 px-2 py-1.5 text-[12px] text-muted hover:bg-white/[0.06] hover:text-ink">
                <span className="capitalize">{match.map.replace(/^de_/, "")}</span>
                <span className="num">{match.score_a} : {match.score_b}</span>
                <span className="text-[10px] text-dim">
                  {new Date(match.played_at).toLocaleDateString("en-GB", { day: "2-digit", month: "short" })}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function AccountMenu({ me }: { me: Me }) {
  const { signOut } = useAuth();
  const [open, setOpen] = useState(false);
  const router = useRouter();
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false);
    };
    window.addEventListener("mousedown", onClick);
    return () => window.removeEventListener("mousedown", onClick);
  }, []);

  return (
    <div ref={box} className="relative">
      <button type="button" onClick={() => setOpen((value) => !value)}
        aria-expanded={open} aria-label="Account menu"
        className="flex items-center gap-2 border border-line px-2 py-1.5 text-[12px] text-muted hover:text-ink">
        <span className="flex h-5 w-5 items-center justify-center rounded-full bg-white/[0.08] text-[10px] text-ink">
          {(me.persona_name ?? "?").slice(0, 1).toUpperCase()}
        </span>
        <span className="hidden max-w-[110px] truncate sm:inline">{me.persona_name ?? "Player"}</span>
        <span aria-hidden className="text-[9px]">▾</span>
      </button>
      {open ? (
        <div className="absolute right-0 z-40 mt-2 w-44 border border-line bg-paper p-1">
          <Link href={`/players/${me.steam_id}`} onClick={() => setOpen(false)}
            className="flex items-center gap-2 px-2 py-1.5 text-[12px] text-muted hover:bg-white/5 hover:text-ink">
            <User size={12} /> Profile
          </Link>
          <Link href="/settings" onClick={() => setOpen(false)}
            className="flex items-center gap-2 px-2 py-1.5 text-[12px] text-muted hover:bg-white/5 hover:text-ink">
            <Settings size={12} /> Settings
          </Link>
          <button type="button"
            onClick={async () => {
              await signOut();
              setOpen(false);
              router.push("/");
            }}
            className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-[12px] text-muted hover:bg-white/5 hover:text-ink">
            <LogOut size={12} /> Log out
          </button>
        </div>
      ) : null}
    </div>
  );
}

function MobileBar({ me }: { me: Me }) {
  const items = [NAV[0], NAV[1], NAV[2], { href: `/players/${me.steam_id}`, label: "Profile", icon: User }];
  return (
    <nav aria-label="Main" className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-4 border-t border-line bg-paper lg:hidden"
      style={{ paddingBottom: "env(safe-area-inset-bottom)" }}>
      {items.map((item) => (
        <MobileLink key={item.href} href={item.href} label={item.label} icon={item.icon} />
      ))}
    </nav>
  );
}

function MobileLink({ href, label, icon: Icon }: { href: string; label: string; icon: typeof Home }) {
  const active = useActive(href);
  return (
    <Link href={href} aria-current={active ? "page" : undefined}
      className={`flex flex-col items-center gap-0.5 py-2.5 text-[10px] ${active ? "text-ink" : "text-dim"}`}>
      <Icon size={17} strokeWidth={1.7} />
      {label}
    </Link>
  );
}
