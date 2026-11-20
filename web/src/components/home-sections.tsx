import { Activity, MessagesSquare, Timer } from "lucide-react";

import { COACH_NAME, PRODUCT_NAME } from "@/lib/env";

const FEATURES = [
  {
    icon: Activity,
    title: "Impact, in win probability",
    body: "Every kill, plant and clutch is priced in win-probability points, so the scoreboard says who actually moved the round — not only who tapped heads.",
  },
  {
    icon: Timer,
    title: "The round, unpacked",
    body: "A timeline per round with the win-probability curve, who died where, how far the nearest teammate was, and whether anyone could trade.",
  },
  {
    icon: MessagesSquare,
    title: `Ask ${COACH_NAME}`,
    body: "The coach reads this match only, cites its own numbers, and answers in your language. No cross-match guessing, no invented stats.",
  },
];

export function Features() {
  return (
    <section id="coach" className="scroll-mt-24">
      <span className="eyebrow">why it is different</span>
      <h2 className="mt-3 max-w-2xl text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
        A stat sheet tells you what happened. {PRODUCT_NAME} tells you what to fix.
      </h2>
      <div className="mt-8 grid gap-4 sm:grid-cols-3">
        {FEATURES.map(({ icon: Icon, title, body }) => (
          <article key={title} className="card-surface rounded-3xl p-6">
            <span className="flex h-10 w-10 items-center justify-center rounded-xl border border-line bg-white/[0.03] text-accent-2">
              <Icon size={18} />
            </span>
            <h3 className="mt-5 text-[15px] font-semibold text-ink">{title}</h3>
            <p className="mt-2 text-[13px] leading-relaxed text-muted">{body}</p>
          </article>
        ))}
      </div>
    </section>
  );
}

export function HowItWorks() {
  const steps = [
    ["01", "Upload", "One demo file. We hash it, parse it on the worker and store the derived tables."],
    ["02", "Read the match", "Scoreboard, per-player metrics and a round-by-round win-probability timeline."],
    ["03", `Ask ${COACH_NAME}`, "One or two concrete problems, explained with the round, the time and the numbers."],
  ];
  return (
    <section className="grid gap-6 lg:grid-cols-[0.9fr_1.1fr] lg:items-center">
      <div>
        <span className="eyebrow">how it works</span>
        <h2 className="mt-3 text-2xl font-semibold tracking-tight text-ink">
          Built from the demo, down to the tick.
        </h2>
        <p className="mt-3 max-w-md text-sm leading-relaxed text-muted">
          The parser keeps events, an 8 Hz position track and the win-probability model output. The
          coach sees only this match, with player identities replaced by labels.
        </p>
      </div>
      <ol className="card-surface divide-y divide-line rounded-3xl">
        {steps.map(([number, title, body]) => (
          <li key={number} className="flex gap-5 px-6 py-5">
            <span className="text-xs font-semibold text-accent">{number}</span>
            <div>
              <p className="text-sm font-medium text-ink">{title}</p>
              <p className="mt-1 text-[13px] leading-relaxed text-muted">{body}</p>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

export function SiteFooter() {
  return (
    <footer className="border-t border-line pt-8 text-xs text-dim">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <p>
          {PRODUCT_NAME} · beta · your demo is used to build this match only.
        </p>
        <p>Independent project. Not affiliated with any game or platform vendor.</p>
      </div>
    </footer>
  );
}
