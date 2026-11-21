import Link from "next/link";

import { LandingSample } from "@/components/landing-sample";

/**
 * Public landing hero (next-phase §A): one short sentence, one primary action and, right below,
 * a real match that opens without an account. The primary button becomes "Sign in with Steam"
 * once the flow lands; Upload stays available as the secondary action.
 */
export function Hero() {
  return (
    <section className="pt-6 sm:pt-10">
      <h1 className="display max-w-[15ch] text-[clamp(3.4rem,9.2vw,7rem)] text-ink">
        Every round has a reason.
      </h1>

      <div className="mt-7 flex flex-col gap-6 border-b border-line pb-8 sm:flex-row sm:items-end sm:justify-between">
        <p className="max-w-[46ch] text-[18px] leading-relaxed text-muted sm:text-[19px]">
          Upload one demo. See the three things that decided your match, then ask why.
        </p>
        <div className="flex shrink-0 flex-wrap items-center gap-3">
          <Link href="/upload" className="btn-primary">
            Upload a demo
          </Link>
          <Link href="#how" className="btn-line">
            See what you get
          </Link>
        </div>
      </div>

      <LandingSample />
    </section>
  );
}
