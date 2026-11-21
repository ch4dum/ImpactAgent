import { Fragment } from "react";

import { roundFromToken, splitRoundRefs } from "@/lib/rounds";

/**
 * Render the coach's plain text: paragraphs, `- ` bullets, **bold**, `code`, and every explicit
 * round reference (inside this match) as a link that opens that round. Never HTML.
 */
export function RichText({
  text,
  onRound,
  maxRound = 99,
}: {
  text: string;
  onRound?: (round: number) => void;
  maxRound?: number;
}) {
  const blocks: { kind: "p" | "ul"; lines: string[] }[] = [];
  for (const line of text.split("\n")) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    if (/^[-*]\s+/.test(trimmed)) {
      const last = blocks[blocks.length - 1];
      const item = trimmed.replace(/^[-*]\s+/, "");
      if (last && last.kind === "ul") last.lines.push(item);
      else blocks.push({ kind: "ul", lines: [item] });
    } else {
      const last = blocks[blocks.length - 1];
      if (last && last.kind === "p") last.lines.push(trimmed);
      else blocks.push({ kind: "p", lines: [trimmed] });
    }
  }
  return (
    <>
      {blocks.map((block, index) =>
        block.kind === "ul" ? (
          <ul key={index}>
            {block.lines.map((line, lineIndex) => (
              <li key={lineIndex}>{inline(line, onRound, maxRound)}</li>
            ))}
          </ul>
        ) : (
          <p key={index}>
            {block.lines.map((line, lineIndex) => (
              <Fragment key={lineIndex}>
                {lineIndex > 0 ? " " : null}
                {inline(line, onRound, maxRound)}
              </Fragment>
            ))}
          </p>
        ),
      )}
    </>
  );
}

function inline(text: string, onRound?: (round: number) => void, maxRound = 99) {
  // split on **bold** and `code`; plain runs stay text nodes (no dangerouslySetInnerHTML)
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, index) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return <strong key={index}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`")) {
      return <code key={index}>{part.slice(1, -1)}</code>;
    }
    return <RoundText key={index} text={part} onRound={onRound} maxRound={maxRound} />;
  });
}

function RoundText({
  text,
  onRound,
  maxRound,
}: {
  text: string;
  onRound?: (round: number) => void;
  maxRound: number;
}) {
  if (!onRound) return <>{text}</>;
  return (
    <>
      {splitRoundRefs(text).map((piece, index) => {
        const round = roundFromToken(piece, maxRound);
        if (round === null) return <Fragment key={index}>{piece}</Fragment>;
        return (
          <button key={index} type="button" className="round-link" onClick={() => onRound(round)}>
            {piece}
          </button>
        );
      })}
    </>
  );
}
