import { ArrowUpRight, LineChart } from "lucide-react";

import { COACH_NAME, PRODUCT_NAME } from "@/lib/env";

function PreviewCard() {
  return (
    <div className="card-surface relative overflow-hidden rounded-4xl p-6">
      <div className="flex items-center justify-between">
        <span className="eyebrow">round timeline · sample</span>
        <span className="flex items-center gap-1.5 rounded-full border border-line px-2.5 py-1 text-[10px] uppercase tracking-[0.16em] text-dim">
          <LineChart size={11} /> win probability
        </span>
      </div>
      <div className="mt-6 h-40 w-full">
        <svg viewBox="0 0 320 120" preserveAspectRatio="none" className="h-full w-full" aria-hidden>
          <defs>
            <linearGradient id="wp-fill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#ff7a1a" stopOpacity="0.38" />
              <stop offset="100%" stopColor="#ff7a1a" stopOpacity="0" />
            </linearGradient>
          </defs>
          {[30, 60, 90].map((y) => (
            <line key={y} x1="0" y1={y} x2="320" y2={y} stroke="rgba(255,255,255,0.06)" strokeWidth="1" />
          ))}
          <path
            d="M0 78 L18 72 L30 88 L46 66 L60 70 L76 44 L92 52 L110 38 L126 46 L140 30 L158 42 L172 34 L188 20 L204 30 L220 18 L236 28 L252 16 L268 24 L286 12 L302 20 L320 10 L320 120 L0 120 Z"
            fill="url(#wp-fill)"
          />
          <path
            d="M0 78 L18 72 L30 88 L46 66 L60 70 L76 44 L92 52 L110 38 L126 46 L140 30 L158 42 L172 34 L188 20 L204 30 L220 18 L236 28 L252 16 L268 24 L286 12 L302 20 L320 10"
            fill="none"
            stroke="#ff9a3c"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </div>
      <div className="mt-5 grid grid-cols-2 gap-2 text-[11px]">
        <div className="rounded-2xl border border-line bg-white/[0.02] p-3">
          <p className="text-dim">biggest swing</p>
          <p className="mt-1 text-ink">
            <span className="font-semibold text-accent-2">−34.8%</span> · round 5
          </p>
        </div>
        <div className="rounded-2xl border border-line bg-white/[0.02] p-3">
          <p className="text-dim">untraded deaths</p>
          <p className="mt-1 text-ink">
            <span className="font-semibold text-accent-2">16 / 19</span> · with distance
          </p>
        </div>
      </div>
      <div className="mt-4 flex gap-1.5">
        {Array.from({ length: 16 }).map((_, index) => (
          <span
            key={index}
            className="h-1.5 flex-1 rounded-full"
            style={{
              background:
                index % 5 === 3
                  ? "linear-gradient(90deg,#ff9a3c,#ffc14d)"
                  : "rgba(255,255,255,0.14)",
            }}
          />
        ))}
      </div>
    </div>
  );
}

export function Hero() {
  return (
    <section className="grid gap-14 lg:grid-cols-[1.05fr_0.95fr] lg:items-center">
      <div>
        <span className="eyebrow">AI match review</span>
        <h1 className="mt-5 text-[2.9rem] font-semibold leading-[1.02] tracking-[-0.035em] text-ink sm:text-6xl">
          Every round,
          <br />
          <span className="bg-gradient-to-r from-accent-2 via-accent to-[#ff5c00] bg-clip-text text-transparent">
            explained.
          </span>
        </h1>
        <p className="mt-6 max-w-xl text-[15px] leading-relaxed text-muted">
          Upload one demo and see the scoreboard, the win-probability timeline of every round, and
          what actually cost the round — {COACH_NAME} reads the replay and tells you with the numbers
          behind it.
        </p>
        <div className="mt-8 flex flex-wrap items-center gap-3">
          <a href="#upload" className="btn-primary">
            Upload a demo <ArrowUpRight size={16} />
          </a>
          <a href="#coach" className="btn-ghost">
            How it works
          </a>
        </div>
        <dl className="mt-10 grid max-w-lg grid-cols-3 gap-3 text-xs">
          {[
            ["Free during beta", "no card, no trial"],
            ["Round-level detail", "timestamps and positions"],
            ["Yours to export", "JSON + Markdown"],
          ].map(([title, sub]) => (
            <div key={title} className="rounded-2xl border border-line bg-white/[0.02] p-3">
              <dt className="font-medium text-ink">{title}</dt>
              <dd className="mt-1 text-dim">{sub}</dd>
            </div>
          ))}
        </dl>
      </div>
      <PreviewCard />
      <p className="col-span-full -mt-8 text-center text-[11px] text-dim lg:-mt-6 lg:text-right">
        {PRODUCT_NAME} analyses the demo file you upload; it does not fetch data from game services.
      </p>
    </section>
  );
}
