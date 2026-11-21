import { Fragment } from "react";

/** Every explicit round reference in an answer, e.g. "round 9", "รอบ 9". */
export function citedRounds(text: string): number[] {
  const out = new Set<number>();
  const pattern = /(?:round|Round|รอบ)\s*(\d{1,2})/g;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    const value = Number(match[1]);
    if (Number.isFinite(value) && value > 0) out.add(value);
  }
  return [...out].sort((a, b) => a - b);
}

/**
 * Render the coach's plain text: paragraphs, `- ` bullets, **bold**, `code`, and every round
 * reference as a link that opens that round. Never HTML.
 */
export function RichText({ text, onRound }: { text: string; onRound?: (round: number) => void }) {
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
              <li key={lineIndex}>{inline(line, onRound)}</li>
            ))}
          </ul>
        ) : (
          <p key={index}>
            {block.lines.map((line, lineIndex) => (
              <Fragment key={lineIndex}>
                {lineIndex > 0 ? " " : null}
                {inline(line, onRound)}
              </Fragment>
            ))}
          </p>
        ),
      )}
    </>
  );
}

function inline(text: string, onRound?: (round: number) => void) {
  // split on **bold** and `code`; plain runs stay text nodes (no dangerouslySetInnerHTML)
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, index) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return <strong key={index}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`")) {
      return <code key={index}>{part.slice(1, -1)}</code>;
    }
    return <RoundText key={index} text={part} onRound={onRound} />;
  });
}

function RoundText({ text, onRound }: { text: string; onRound?: (round: number) => void }) {
  if (!onRound) return <>{text}</>;
  const pieces = text.split(/((?:round|Round|รอบ)\s*\d{1,2})/g);
  return (
    <>
      {pieces.map((piece, index) => {
        const match = /^(?:round|Round|รอบ)\s*(\d{1,2})$/.exec(piece);
        if (!match) return <Fragment key={index}>{piece}</Fragment>;
        const round = Number(match[1]);
        return (
          <button
            key={index}
            type="button"
            className="round-link"
            onClick={() => onRound(round)}
          >
            {piece}
          </button>
        );
      })}
    </>
  );
}
