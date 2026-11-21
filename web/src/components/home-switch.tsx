"use client";

import { useAuth } from "@/components/auth-provider";
import { Hero } from "@/components/hero";
import { HomeFeed } from "@/components/home-feed";
import { HomeSections } from "@/components/home-sections";

/**
 * `/` has two faces: the public landing (sign in with Steam + a real sample match, §A) and, once
 * signed in, the match feed. The marketing page renders while `/me` is still loading so an
 * anonymous first paint is not blank.
 */
export function HomeSwitch() {
  const { me } = useAuth();
  if (me) return <HomeFeed />;
  return (
    <div>
      <Hero />
      <HomeSections />
    </div>
  );
}
