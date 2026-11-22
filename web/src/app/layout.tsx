import type { Metadata } from "next";
import {
  Bricolage_Grotesque,
  IBM_Plex_Sans_Thai,
  Instrument_Sans,
  JetBrains_Mono,
  Saira_Semi_Condensed,
} from "next/font/google";

import { AppShell } from "@/components/app-shell";
import { AuthProvider } from "@/components/auth-provider";
import { PRODUCT_NAME } from "@/lib/env";

import "./globals.css";

const display = Bricolage_Grotesque({
  subsets: ["latin"],
  variable: "--font-bricolage",
  display: "swap",
});
const body = Instrument_Sans({
  subsets: ["latin"],
  variable: "--font-instrument",
  display: "swap",
});
// Thai text (the coach answers, Thai UI strings) falls back to a face drawn for Thai: Plex Thai
// shares Plex's x-height and stroke with JetBrains/Instrument, so a mixed line stays even. Every
// Thai glyph in the product comes from here; the Latin faces above handle the rest.
const thai = IBM_Plex_Sans_Thai({
  weight: ["400", "500", "600"],
  subsets: ["thai", "latin"],
  variable: "--font-thai",
  display: "swap",
});
const mono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-jetbrains",
  display: "swap",
});
// Replay / Map Zones labels: a condensed face keeps a player name readable over the radar at
// 11-12 px (replay-standard §8.3). Saira Semi Condensed is OFL, self-hosted by next/font.
const condensed = Saira_Semi_Condensed({
  weight: ["500", "600", "700"],
  subsets: ["latin"],
  variable: "--font-condensed",
  display: "swap",
});

export const metadata: Metadata = {
  title: `${PRODUCT_NAME} — match review`,
  description: "Upload a match demo. See the rounds that decided it, replay them, and ask why.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html
      lang="en"
      className={`${display.variable} ${body.variable} ${thai.variable} ${mono.variable} ${condensed.variable}`}
    >
      <body className="min-h-screen">
        <AuthProvider>
          <AppShell>{children}</AppShell>
        </AuthProvider>
      </body>
    </html>
  );
}
