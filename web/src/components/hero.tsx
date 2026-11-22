import Link from "next/link";

import { LandingSample } from "@/components/landing-sample";
import { SteamSignIn } from "@/components/steam-sign-in";

/**
 * Public landing hero (next-phase §A): one short sentence, the Steam sign-in as the primary
 * action, and a real match that opens without an account right below it.
 */
export function Hero() {
  return (
    <section className="pt-6 sm:pt-10">
      <h1 className="display max-w-[15ch] text-hero text-ink">
        Every round has a reason.
      </h1>

      <div className="mt-7 flex flex-col gap-block border-b border-line pb-8 sm:flex-row sm:items-end sm:justify-between">
        <p className="max-w-[46ch] text-title-lg leading-relaxed text-muted sm:text-title-lg">
          Sign in with Steam, upload one demo, and see the three things that decided your match.
        </p>
        <div className="flex shrink-0 flex-wrap items-center gap-3">
          <SteamSignIn />
          <Link href="/upload" className="btn-line">
            Upload a demo
          </Link>
        </div>
      </div>

      <LandingSample />
    </section>
  );
}
