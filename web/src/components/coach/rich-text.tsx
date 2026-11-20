import { Fragment } from "react";

/** Render the coach's plain text: paragraphs, `- ` bullets, **bold** and `code`, never HTML. */
export function RichText({ text }: { text: string }) {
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
    <div className="space-y-2">
      {blocks.map((block, index) =>
        block.kind === "ul" ? (
          <ul key={index} className="list-disc space-y-1 pl-4">
            {block.lines.map((line, lineIndex) => (
              <li key={lineIndex}>{inline(line)}</li>
            ))}
          </ul>
        ) : (
          <p key={index}>{block.lines.map((line, lineIndex) => (
            <Fragment key={lineIndex}>
              {lineIndex > 0 ? " " : null}
              {inline(line)}
            </Fragment>
          ))}</p>
        ),
      )}
    </div>
  );
}

function inline(text: string) {
  // split on **bold** and `code`; plain runs stay text nodes (no dangerouslySetInnerHTML)
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, index) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return (
        <strong key={index} className="font-semibold text-ink">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("`") && part.endsWith("`")) {
      return (
        <code key={index} className="rounded bg-white/[0.06] px-1 py-0.5 text-[0.92em] text-accent-2">
          {part.slice(1, -1)}
        </code>
      );
    }
    return <Fragment key={index}>{part}</Fragment>;
  });
}
