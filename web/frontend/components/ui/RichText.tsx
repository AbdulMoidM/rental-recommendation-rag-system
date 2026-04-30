import React from "react";

type RichTextProps = {
  text: string;
  className?: string;
};

function renderInlineText(text: string) {
  const pattern = /(\*\*[^*]+\*\*|https?:\/\/[^\s<]+|www\.[^\s<]+)/gi;
  const parts: React.ReactNode[] = [];
  let cursor = 0;

  for (const match of text.matchAll(pattern)) {
    const index = match.index || 0;
    const matched = match[0];

    if (index > cursor) {
      parts.push(text.slice(cursor, index));
    }

    if (matched.startsWith("**") && matched.endsWith("**")) {
      parts.push(<strong key={`${index}-strong`}>{matched.slice(2, -2)}</strong>);
    } else {
      const href = matched.startsWith("www.") ? `https://${matched}` : matched;
      parts.push(
        <a key={`${index}-link`} href={href} target="_blank" rel="noreferrer">
          {matched}
        </a>
      );
    }

    cursor = index + matched.length;
  }

  if (cursor < text.length) {
    parts.push(text.slice(cursor));
  }

  return parts;
}

function renderBulletPrefix(line: string) {
  const bulletMatch = line.match(/^\s*([*\-•])\s+(.*)$/);
  if (bulletMatch) {
    return { type: "bullet" as const, content: bulletMatch[2] };
  }

  const numberedMatch = line.match(/^\s*(\d+)\.\s+(.*)$/);
  if (numberedMatch) {
    return { type: "numbered" as const, content: numberedMatch[2], number: numberedMatch[1] };
  }

  return { type: "text" as const, content: line.trim() };
}

export function RichText({ text, className }: RichTextProps) {
  const normalized = String(text || "").replace(/\r\n/g, "\n").trim();

  if (!normalized) {
    return null;
  }

  const lines = normalized.split("\n");

  return (
    <div className={className || "richtext"}>
      {lines.map((line, index) => {
        const trimmed = line.trim();

        if (!trimmed) {
          return <div key={`gap-${index}`} className="richtext-gap" />;
        }

        const parsed = renderBulletPrefix(line);

        if (parsed.type === "bullet") {
          return (
            <div key={`bullet-${index}`} className="richtext-line richtext-bullet-line">
              <span className="richtext-bullet-marker">•</span>
              <span className="richtext-line-content">{renderInlineText(parsed.content)}</span>
            </div>
          );
        }

        if (parsed.type === "numbered") {
          return (
            <div key={`numbered-${index}`} className="richtext-line richtext-numbered-line">
              <span className="richtext-bullet-marker">{parsed.number}.</span>
              <span className="richtext-line-content">{renderInlineText(parsed.content)}</span>
            </div>
          );
        }

        return (
          <div key={`text-${index}`} className="richtext-line">
            {renderInlineText(parsed.content)}
          </div>
        );
      })}
    </div>
  );
}
