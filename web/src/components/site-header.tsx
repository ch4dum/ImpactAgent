import Link from "next/link";

import { AuthButtons } from "@/components/auth-buttons";
import { BrandMark } from "@/components/brand-mark";
import { PRODUCT_NAME } from "@/lib/env";

export function SiteHeader() {
  return (
    <header className="sticky top-0 z-40 border-b border-line bg-paper">
      <div className="shell relative flex h-16 items-center justify-between gap-4">
        <Link href="/" className="flex min-w-0 items-center gap-2.5" aria-label={PRODUCT_NAME}>
          <BrandMark />
          <span className="display truncate text-title-lg font-semibold">{PRODUCT_NAME}</span>
        </Link>

        <nav
          aria-label="Main"
          className="absolute left-1/2 hidden -translate-x-1/2 md:block"
        >
          <div className="flex items-center gap-0.5 rounded-full border border-line px-1.5 py-1.5">
            <Link
              href="/#how"
              className="rounded-full px-3.5 py-1 text-body text-muted transition-colors hover:bg-white/[0.06] hover:text-ink"
            >
              How it works
            </Link>
            <Link
              href="/upload"
              className="rounded-full px-3.5 py-1 text-body text-muted transition-colors hover:bg-white/[0.06] hover:text-ink"
            >
              Upload
            </Link>
          </div>
        </nav>

        <div className="flex items-center gap-3">
          <Link
            href="/upload"
            className="hidden text-body text-muted transition-colors hover:text-ink sm:block md:hidden"
          >
            Upload
          </Link>
          <AuthButtons />
        </div>
      </div>
    </header>
  );
}
