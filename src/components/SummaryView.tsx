import { Fragment } from "react";
import { motion } from "framer-motion";

interface SummaryViewProps {
  markdown: string;
}

/**
 * Focused renderer for the rich-summary markdown the sidecar now produces.
 *
 * Intentionally small: no markdown library, just the exact subset the backend
 * emits, styled with the design tokens to match the "editorial mono + dark
 * glass" aesthetic. Unknown lines degrade gracefully to plain prose.
 *
 * Supported subset:
 *   # Title            → large serif h1
 *   ### Section        → mono-caps accent section heading
 *   - text             → bullet (em-dash mark)
 *     - text           → nested sub-bullet (two-space indent)
 *   - [ ] / - [x] text → checkbox row
 *   **bold**           → brighter inline span (parsed anywhere in a line)
 *   (blank line)       → block separator
 */
export default function SummaryView({ markdown }: SummaryViewProps) {
  const blocks = parseMarkdown(markdown);

  if (blocks.length === 0) {
    return <p style={emptyText}>No summary available.</p>;
  }

  return (
    <motion.div
      className="cf-selectable"
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.28, ease: EASE }}
      style={wrap}
    >
      {blocks.map((block, i) => (
        <BlockView key={i} block={block} index={i} />
      ))}
    </motion.div>
  );
}

// ---------------------------------------------------------------------------
// Parsing
// ---------------------------------------------------------------------------

type Block =
  | { kind: "title"; text: string }
  | { kind: "section"; text: string }
  | { kind: "list"; items: ListItem[] }
  | { kind: "prose"; lines: string[] };

interface ListItem {
  text: string;
  nested: boolean;
  checkbox: "none" | "unchecked" | "checked";
}

const BULLET_RE = /^([-*])\s+(.*)$/;
const CHECKBOX_RE = /^\[([ xX])\]\s*(.*)$/;

function parseMarkdown(raw: string): Block[] {
  if (!raw || !raw.trim()) return [];

  const blocks: Block[] = [];
  // Accumulators for the two "run" block kinds — flushed on a boundary line.
  let listBuf: ListItem[] = [];
  let proseBuf: string[] = [];

  const flushList = () => {
    if (listBuf.length > 0) {
      blocks.push({ kind: "list", items: listBuf });
      listBuf = [];
    }
  };
  const flushProse = () => {
    if (proseBuf.length > 0) {
      blocks.push({ kind: "prose", lines: proseBuf });
      proseBuf = [];
    }
  };
  const flushAll = () => {
    flushList();
    flushProse();
  };

  for (const rawLine of raw.split("\n")) {
    // Preserve leading spaces (they encode nesting) but drop trailing space.
    const line = rawLine.replace(/\s+$/, "");
    const trimmed = line.trim();

    if (trimmed === "") {
      flushAll();
      continue;
    }

    // Headings — close any open run first.
    if (trimmed.startsWith("### ")) {
      flushAll();
      blocks.push({ kind: "section", text: trimmed.slice(4).trim() });
      continue;
    }
    if (trimmed.startsWith("# ")) {
      flushAll();
      blocks.push({ kind: "title", text: trimmed.slice(2).trim() });
      continue;
    }
    // "## " (rare) — treat as a section heading too.
    if (trimmed.startsWith("## ")) {
      flushAll();
      blocks.push({ kind: "section", text: trimmed.slice(3).trim() });
      continue;
    }

    const bullet = trimmed.match(BULLET_RE);
    if (bullet) {
      // Prose and lists never merge into one block.
      flushProse();
      // Two or more leading spaces before the marker → nested sub-bullet.
      const indent = line.length - line.trimStart().length;
      const nested = indent >= 2;
      let body = bullet[2];

      let checkbox: ListItem["checkbox"] = "none";
      const cb = body.match(CHECKBOX_RE);
      if (cb) {
        checkbox = cb[1].toLowerCase() === "x" ? "checked" : "unchecked";
        body = cb[2];
      }

      listBuf.push({ text: body.trim(), nested, checkbox });
      continue;
    }

    // Anything else is plain prose.
    flushList();
    proseBuf.push(trimmed);
  }

  flushAll();
  return blocks;
}

// ---------------------------------------------------------------------------
// Inline **bold** parsing
// ---------------------------------------------------------------------------

/**
 * Split a line into plain + bold spans. Resilient to an unmatched trailing
 * `**` (the tail is rendered as plain text rather than swallowed).
 */
function renderInline(text: string): React.ReactNode {
  if (!text.includes("**")) return text;

  const parts = text.split("**");
  return parts.map((part, i) =>
    // Odd indices sit between a pair of `**` → bold. Even indices are plain.
    i % 2 === 1 ? (
      <strong key={i} style={boldSpan}>
        {part}
      </strong>
    ) : (
      <Fragment key={i}>{part}</Fragment>
    ),
  );
}

// ---------------------------------------------------------------------------
// Block renderer
// ---------------------------------------------------------------------------

function BlockView({ block, index }: { block: Block; index: number }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 4 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.24, delay: Math.min(index * 0.05, 0.4), ease: EASE }}
      style={blockGap}
    >
      {block.kind === "title" && (
        <h1 className="cf-serif" style={titleStyle}>
          {renderInline(block.text)}
        </h1>
      )}

      {block.kind === "section" && (
        <p className="cf-mono-caps" style={sectionStyle}>
          {block.text}
        </p>
      )}

      {block.kind === "prose" &&
        block.lines.map((line, i) => (
          <p key={i} style={proseStyle}>
            {renderInline(line)}
          </p>
        ))}

      {block.kind === "list" && (
        <div style={listStyle}>
          {block.items.map((item, i) => (
            <ItemView key={i} item={item} />
          ))}
        </div>
      )}
    </motion.div>
  );
}

function ItemView({ item }: { item: ListItem }) {
  const row = item.nested ? rowNested : rowBase;

  if (item.checkbox !== "none") {
    const checked = item.checkbox === "checked";
    return (
      <div style={row}>
        <span style={checked ? checkboxChecked : checkboxEmpty} aria-hidden>
          {checked ? "☑" : "☐"}
        </span>
        <span style={checked ? taskTextDone : taskText}>
          {renderInline(item.text)}
        </span>
      </div>
    );
  }

  return (
    <div style={row}>
      <span style={item.nested ? bulletMarkNested : bulletMark}>{"—"}</span>
      <span style={item.nested ? bulletTextNested : bulletText}>
        {renderInline(item.text)}
      </span>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const EASE: [number, number, number, number] = [0.16, 1, 0.3, 1];

const wrap: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  gap: "var(--s-5)",
};

const blockGap: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  gap: "var(--s-3)",
};

const titleStyle: React.CSSProperties = {
  fontSize: "var(--text-2xl)",
  fontStyle: "italic",
  fontWeight: 400,
  letterSpacing: "-0.02em",
  lineHeight: "var(--leading-tight)",
  color: "var(--ink)",
};

const sectionStyle: React.CSSProperties = {
  color: "var(--accent)",
};

const proseStyle: React.CSSProperties = {
  fontSize: "var(--text-base)",
  color: "var(--ink-muted)",
  lineHeight: "var(--leading-relaxed)",
  letterSpacing: "var(--track-snug)",
};

const listStyle: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  gap: "var(--s-2)",
};

const rowBase: React.CSSProperties = {
  display: "flex",
  gap: 10,
  alignItems: "baseline",
};

const rowNested: React.CSSProperties = {
  ...rowBase,
  paddingLeft: "var(--s-5)",
};

const bulletMark: React.CSSProperties = {
  color: "var(--ink-faint)",
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-sm)",
  flexShrink: 0,
  lineHeight: "var(--leading-relaxed)",
};

const bulletMarkNested: React.CSSProperties = {
  ...bulletMark,
  color: "var(--ink-faint)",
  opacity: 0.7,
};

const bulletText: React.CSSProperties = {
  fontSize: "var(--text-base)",
  color: "var(--ink-muted)",
  lineHeight: "var(--leading-normal)",
};

const bulletTextNested: React.CSSProperties = {
  ...bulletText,
  fontSize: "var(--text-sm)",
  color: "var(--ink-dim)",
};

const checkboxEmpty: React.CSSProperties = {
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-md)",
  color: "var(--ink-dim)",
  flexShrink: 0,
  lineHeight: 1.2,
};

const checkboxChecked: React.CSSProperties = {
  ...checkboxEmpty,
  color: "var(--good)",
};

const taskText: React.CSSProperties = {
  fontSize: "var(--text-base)",
  color: "var(--ink-muted)",
  lineHeight: "var(--leading-normal)",
};

const taskTextDone: React.CSSProperties = {
  ...taskText,
  color: "var(--ink-dim)",
  textDecoration: "line-through",
  textDecorationColor: "var(--ink-faint)",
};

const boldSpan: React.CSSProperties = {
  color: "var(--ink)",
  fontWeight: 600,
};

const emptyText: React.CSSProperties = {
  fontSize: "var(--text-sm)",
  color: "var(--ink-dim)",
  fontStyle: "italic",
};
