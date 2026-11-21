/** Round references in coach answers: "round 9", "Round 9", "รอบ 9" — never "around 30 seconds". */

const SOURCE = String.raw`(?<![A-Za-z])(?:round|Round|รอบ)\s*\d{1,2}(?!\d)`;
const REF = new RegExp(SOURCE, "g");
const ONE = new RegExp(SOURCE);

function numberIn(token: string): number | null {
  const match = /(\d{1,2})$/.exec(token);
  return match ? Number(match[1]) : null;
}

/** Every explicit round reference inside `1..maxRound`, sorted and de-duplicated. */
export function citedRounds(text: string, maxRound = 99): number[] {
  const out = new Set<number>();
  for (const match of text.matchAll(REF)) {
    const round = numberIn(match[0]);
    if (round !== null && round >= 1 && round <= maxRound) out.add(round);
  }
  return [...out].sort((a, b) => a - b);
}

/** Split text into plain runs and round-reference runs for inline rendering. */
export function splitRoundRefs(text: string): string[] {
  return text.split(new RegExp(`(${SOURCE})`, "g"));
}

/** The round number of one token from `splitRoundRefs`, or null when it is not a valid one. */
export function roundFromToken(token: string, maxRound = 99): number | null {
  if (!ONE.test(token)) return null;
  const round = numberIn(token);
  if (round === null || !Number.isInteger(round) || round < 1 || round > maxRound) return null;
  return round;
}
