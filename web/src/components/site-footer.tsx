import { PRODUCT_NAME } from "@/lib/env";

export function SiteFooter() {
  return (
    <footer className="shell pb-10">
      <div className="hairline flex flex-col gap-2 pt-5 text-caption text-dim sm:flex-row sm:items-center sm:justify-between">
        <span>
          {PRODUCT_NAME} · demo files stay private, matches are unlisted
        </span>
        <span>Independent project. Not affiliated with any game vendor.</span>
      </div>
    </footer>
  );
}
