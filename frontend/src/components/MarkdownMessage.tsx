import React from "react";
import { cn } from "@/utils/cn";

type MarkdownBlock =
  | { type: "heading"; level: number; text: string }
  | { type: "paragraph"; lines: string[] }
  | { type: "unordered_list"; items: string[] }
  | { type: "ordered_list"; start: number; items: string[] };

const HEADING_RE = /^(#{1,4})\s+(.*)$/;
const UL_ITEM_RE = /^\s{0,3}[-*+]\s+(.*)$/;
const OL_ITEM_RE = /^\s{0,3}(\d+)\.\s+(.*)$/;
const STANDALONE_BOLD_RE = /^\*\*([\s\S]+?)\*\*$/;

function isSafeHttpUrl(rawUrl: string): boolean {
  const trimmed = rawUrl.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

function normalizeEscapedMarkdownOutsideCode(text: string): string {
  // Process inline code segments separately so literal escaped characters inside `code` stay intact.
  const segments = text.split(/(`[^`\n]+`)/g);
  return segments
    .map((segment, index) => {
      if (index % 2 === 1) {
        return segment;
      }
      return segment.replace(/\\\*/g, "*").replace(/\\_/g, "_");
    })
    .join("");
}

function stripOrphanAsterisks(text: string): string {
  return text.replace(/\*\*/g, "");
}

function renderInlineFormatted(text: string, keyPrefix: string): React.ReactNode[] {
  const cleaned = normalizeEscapedMarkdownOutsideCode(text);
  const nodes: React.ReactNode[] = [];
  // Matches: `code`, [label](url), **bold**, *italic* (without eating math expressions like 2 * 3)
  const tokenRe =
    /(`[^`\n]+`|\[[^\]]+\]\([^)\s]+\)|\*\*[^*][\s\S]*?\*\*|\*(?!\s)[^*\n]+?(?<!\s)\*)/g;

  let lastIndex = 0;
  let tokenIdx = 0;
  let match: RegExpExecArray | null;

  while ((match = tokenRe.exec(cleaned)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(stripOrphanAsterisks(cleaned.slice(lastIndex, match.index)));
    }

    const token = match[0];
    const key = `${keyPrefix}-t${tokenIdx++}`;

    if (token.startsWith("`") && token.endsWith("`")) {
      nodes.push(
        <code
          key={key}
          className="rounded bg-muted px-1.5 py-0.5 font-mono text-[0.85em] text-foreground"
        >
          {token.slice(1, -1)}
        </code>,
      );
    } else if (token.startsWith("[")) {
      const linkMatch = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(token);
      if (linkMatch) {
        const label = linkMatch[1];
        const href = linkMatch[2];
        if (isSafeHttpUrl(href)) {
          nodes.push(
            <a
              key={key}
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-primary underline underline-offset-2 hover:text-primary/80"
            >
              {stripOrphanAsterisks(label)}
            </a>,
          );
        } else {
          nodes.push(stripOrphanAsterisks(label));
        }
      } else {
        nodes.push(stripOrphanAsterisks(token));
      }
    } else if (token.startsWith("**") && token.endsWith("**")) {
      const inner = token.slice(2, -2);
      nodes.push(
        <strong key={key} className="font-semibold text-foreground">
          {renderInlineFormatted(inner, key)}
        </strong>,
      );
    } else if (token.startsWith("*") && token.endsWith("*")) {
      const inner = token.slice(1, -1);
      nodes.push(
        <em key={key} className="italic">
          {stripOrphanAsterisks(inner)}
        </em>,
      );
    } else {
      nodes.push(stripOrphanAsterisks(token));
    }

    lastIndex = tokenRe.lastIndex;
  }

  if (lastIndex < cleaned.length) {
    nodes.push(stripOrphanAsterisks(cleaned.slice(lastIndex)));
  }

  return nodes.length > 0 ? nodes : [stripOrphanAsterisks(cleaned)];
}

function parseMarkdownBlocks(rawContent: string): MarkdownBlock[] {
  const normalized = rawContent.replace(/\r\n?/g, "\n").trim();
  if (!normalized) return [];

  const lines = normalized.split("\n");
  const blocks: MarkdownBlock[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }

    const headingMatch = HEADING_RE.exec(line.trim());
    if (headingMatch) {
      blocks.push({
        type: "heading",
        level: headingMatch[1].length,
        text: headingMatch[2].trim(),
      });
      i += 1;
      continue;
    }

    if (UL_ITEM_RE.test(line)) {
      const items: string[] = [];
      while (i < lines.length) {
        const m = UL_ITEM_RE.exec(lines[i]);
        if (!m) break;
        items.push(m[1].trim());
        i += 1;
      }
      blocks.push({ type: "unordered_list", items });
      continue;
    }

    const firstOlMatch = OL_ITEM_RE.exec(line);
    if (firstOlMatch) {
      const start = Number.parseInt(firstOlMatch[1], 10) || 1;
      const items: string[] = [];
      while (i < lines.length) {
        const m = OL_ITEM_RE.exec(lines[i]);
        if (!m) break;
        items.push(m[2].trim());
        i += 1;
      }
      blocks.push({ type: "ordered_list", start, items });
      continue;
    }

    const paragraphLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !HEADING_RE.test(lines[i].trim()) &&
      !UL_ITEM_RE.test(lines[i]) &&
      !OL_ITEM_RE.test(lines[i])
    ) {
      paragraphLines.push(lines[i].trimEnd());
      i += 1;
    }
    if (paragraphLines.length > 0) {
      blocks.push({ type: "paragraph", lines: paragraphLines });
    }
  }

  return blocks;
}

export function MarkdownMessage({
  content,
  className,
}: {
  content: string;
  className?: string;
}) {
  const blocks = React.useMemo(() => parseMarkdownBlocks(content), [content]);

  if (blocks.length === 0) {
    return null;
  }

  return (
    <div className={cn("space-y-3 text-sm leading-relaxed text-foreground", className)}>
      {blocks.map((block, blockIdx) => {
        const blockKey = `b-${blockIdx}`;

        if (block.type === "heading") {
          const Tag = block.level <= 2 ? "h3" : "h4";
          const sizeClass =
            block.level <= 2
              ? "text-base font-semibold tracking-tight text-foreground"
              : "text-sm font-semibold text-foreground";
          return (
            <Tag key={blockKey} className={cn(blockIdx > 0 && "pt-1", sizeClass)}>
              {renderInlineFormatted(block.text, blockKey)}
            </Tag>
          );
        }

        if (block.type === "unordered_list") {
          return (
            <ul key={blockKey} className="list-disc space-y-1.5 pl-5 marker:text-muted-foreground">
              {block.items.map((item, itemIdx) => (
                <li key={`${blockKey}-ul-${itemIdx}`}>
                  {renderInlineFormatted(item, `${blockKey}-ul-${itemIdx}`)}
                </li>
              ))}
            </ul>
          );
        }

        if (block.type === "ordered_list") {
          return (
            <ol
              key={blockKey}
              start={block.start}
              className="list-decimal space-y-1.5 pl-5 marker:font-medium marker:text-muted-foreground"
            >
              {block.items.map((item, itemIdx) => (
                <li key={`${blockKey}-ol-${itemIdx}`}>
                  {renderInlineFormatted(item, `${blockKey}-ol-${itemIdx}`)}
                </li>
              ))}
            </ol>
          );
        }

        const joined = block.lines.join("\n");
        const normalizedSingle = normalizeEscapedMarkdownOutsideCode(joined).trim();
        const standaloneBold =
          block.lines.length === 1 ? STANDALONE_BOLD_RE.exec(normalizedSingle) : null;

        if (standaloneBold && blockIdx === 0 && standaloneBold[1].length <= 160 && blocks.length > 1) {
          return (
            <p
              key={blockKey}
              className="text-[15px] font-semibold leading-snug text-foreground"
            >
              <strong className="font-semibold text-foreground">
                {renderInlineFormatted(standaloneBold[1], blockKey)}
              </strong>
            </p>
          );
        }

        if (standaloneBold && blockIdx > 0 && standaloneBold[1].length <= 120) {
          return (
            <p key={blockKey} className="pt-1 text-sm font-semibold text-foreground">
              <strong className="font-semibold text-foreground">
                {renderInlineFormatted(standaloneBold[1], blockKey)}
              </strong>
            </p>
          );
        }

        return (
          <p key={blockKey} className="leading-relaxed text-foreground">
            {block.lines.map((line, lineIdx) => (
              <React.Fragment key={`${blockKey}-l-${lineIdx}`}>
                {lineIdx > 0 && <br />}
                {renderInlineFormatted(line, `${blockKey}-l-${lineIdx}`)}
              </React.Fragment>
            ))}
          </p>
        );
      })}
    </div>
  );
}
