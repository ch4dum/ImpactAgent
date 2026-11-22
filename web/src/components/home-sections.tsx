import Image from "next/image";
import Link from "next/link";

import { SteamSignIn } from "@/components/steam-sign-in";

type Section = {
  id: string;
  title: string;
  intro: string;
  bullets: string[];
  image: string;
  alt: string;
  caption: string;
};

const SECTIONS: Section[] = [
  {
    id: "replay",
    title: "Watch the round, second by second.",
    intro:
      "A top-down replay built from the demo itself, not a highlight clip. The side panel keeps the health, armour and weapon of all ten players.",
    bullets: [
      "8 Hz positions for every player, playable at 0.5–4×.",
      "Smokes, molotov footprints, flashes, the bomb path and every kill on the timeline.",
      "Every round link in the app opens the replay at that round and second.",
    ],
    image: "/landing/replay.png",
    alt: "The 2D replay tab: top-down map, player dots, kill feed and the coach beside it",
    caption: "Replay of a mirage match: positions, utility and the kill feed at second 11.",
  },
  {
    id: "team",
    title: "See how the other team played you.",
    intro:
      "Zone control, entries and rotations are measured from the same replay. The page states the rounds and the second behind each claim, so nothing is a vibe.",
    bullets: [
      "Where each team held the map, in 5 second steps.",
      "The zones you lose, the entries the opponent repeats, and who rotates first.",
      "Every sentence lists the rounds it came from and opens them.",
    ],
    image: "/landing/team.png",
    alt: "The Team tab: map heatmap, zone table and the list of rounds",
    caption: "Team tab: our deaths by zone, with a round-by-round control table.",
  },
  {
    id: "coach",
    title: "A coach that cites the round.",
    intro:
      "Ask why the match went the way it did. The answer starts at team level, then names the player and the round, and every round in it is a link.",
    bullets: [
      "A short answer first: the two things that decided the match.",
      "Every round it cites opens the replay at that moment.",
      "Reads this match only — never your other games, never the internet.",
    ],
    image: "/landing/coach.png",
    alt: "A coach answer with round citations beside the replay",
    caption: "A real answer about a mirage match, with round links into the replay.",
  },
];

/** The three product sections (§A): each one heading, a real screenshot and two or three bullets. */
export function HomeSections() {
  return (
    <>
      <div id="how" className="scroll-mt-24" />
      {SECTIONS.map((section, index) => (
        <section
          key={section.id}
          id={section.id}
          className={`mt-24 grid gap-x-14 gap-y-stack-lg border-t border-line pt-12 sm:mt-32 lg:grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)] ${
            index === 0 ? "scroll-mt-24" : ""
          }`}
        >
          <div className="lg:sticky lg:top-24 lg:self-start">
            <h2 className="display text-display leading-[1.04] text-ink sm:text-display-md">
              {section.title}
            </h2>
            <p className="mt-4 max-w-[40ch] text-title leading-relaxed text-muted">{section.intro}</p>
            <ul className="mt-5 space-y-2.5">
              {section.bullets.map((bullet) => (
                <li key={bullet} className="flex gap-3 text-body-lg leading-snug text-muted">
                  <span aria-hidden className="mt-[7px] h-px w-3 shrink-0 bg-muted" />
                  <span>{bullet}</span>
                </li>
              ))}
            </ul>
            <Link href="#sample" className="btn-line mt-stack !px-3.5 !py-1.5 text-caption">
              See it in the sample match
            </Link>
          </div>
          <figure>
            <div className="border border-line bg-raise p-1.5">
              <Image
                src={section.image}
                alt={section.alt}
                width={1440}
                height={900}
                sizes="(max-width: 1024px) 100vw, 58vw"
                className="h-auto w-full border border-line/60"
              />
            </div>
            <figcaption className="mt-3 text-caption text-dim">{section.caption}</figcaption>
          </figure>
        </section>
      ))}

      <section className="mt-24 border-t border-line pt-12 sm:mt-32">
        <div className="flex flex-wrap items-end justify-between gap-x-section-lg gap-y-stack">
          <div>
            <h2 className="display max-w-[18ch] text-display leading-[1.04] text-ink sm:text-display-md">
              Start with the demo you already have.
            </h2>
            <p className="mt-3 max-w-[46ch] text-lead leading-relaxed text-muted">
              In the game: scoreboard → watch → download. Drop the file and the match page,
              replay, team analysis and coach are waiting on the other side.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <SteamSignIn />
            <Link href="/upload" className="btn-line">
              Upload a demo
            </Link>
            <Link href="#sample" className="btn-line">
              Open the sample match
            </Link>
          </div>
        </div>
      </section>
    </>
  );
}
