import type { Metadata } from "next";

import { AuthProvider } from "@/components/auth-provider";
import { SiteHeader } from "@/components/site-header";
import { PRODUCT_NAME } from "@/lib/env";

import "./globals.css";

export const metadata: Metadata = {
  title: `${PRODUCT_NAME} — round-by-round coach`,
  description: "Upload a match demo, see every round and every player, and ask the coach what to fix.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body className="relative min-h-screen overflow-x-hidden">
        <div aria-hidden className="pointer-events-none fixed inset-0 -z-10">
          <div className="absolute inset-0 bg-[#08080a]" />
          <div className="glow-orange absolute -top-40 left-1/2 h-[560px] w-[900px] -translate-x-1/2 opacity-80" />
          <div className="absolute -bottom-64 right-[-10%] h-[520px] w-[620px] opacity-40 [background:radial-gradient(closest-side,rgba(255,193,77,0.16),transparent)]" />
          <div className="grid-lines absolute inset-0 opacity-70" />
          <div className="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-white/20 to-transparent" />
        </div>
        <AuthProvider>
          <SiteHeader />
          <main className="mx-auto w-full max-w-6xl px-5 pb-24 pt-10 sm:px-8">{children}</main>
        </AuthProvider>
      </body>
    </html>
  );
}
