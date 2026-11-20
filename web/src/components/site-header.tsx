import Link from "next/link";

import { AuthButtons } from "@/components/auth-buttons";
import { BrandMark } from "@/components/brand-mark";
import { PRODUCT_NAME } from "@/lib/env";

export function SiteHeader() {
  return (
    <header className="sticky top-0 z-30 border-b border-line/70 bg-[#08080a]/70 backdrop-blur-xl">
      <div className="mx-auto flex h-16 w-full max-w-6xl items-center justify-between gap-3 px-5 sm:px-8">
        <Link href="/" className="group flex min-w-0 items-center gap-3">
          <BrandMark />
          <span className="flex flex-col leading-none">
            <span className="text-[15px] font-semibold tracking-tight text-ink">{PRODUCT_NAME}</span>
            <span className="mt-1 text-[10px] uppercase tracking-[0.28em] text-dim">
              match intelligence
            </span>
          </span>
        </Link>
        <nav className="hidden items-center gap-7 text-sm text-muted sm:flex">
          <Link href="/#upload" className="transition-colors hover:text-ink">
            Upload
          </Link>
          <Link href="/#matches" className="transition-colors hover:text-ink">
            Matches
          </Link>
          <Link href="/#coach" className="transition-colors hover:text-ink">
            Coach
          </Link>
        </nav>
        <AuthButtons />
      </div>
    </header>
  );
}
