import { AnimatePresence, motion } from "framer-motion";

interface TranscriptTickerProps {
  /** Most recent partial transcript (live, from Deepgram). May be empty. */
  partial: string;
  /** Finalised utterances, oldest first. Up to 3 visible above the partial. */
  history: string[];
  /** True when classified as a question (highlights the trailing entry). */
  lastWasQuestion: boolean;
}

const MAX_HISTORY = 3;

/**
 * Rolling four-line ticker. Bottom line is the live partial; the three above
 * are the most recent finals, fading toward the top. Mono font, low contrast,
 * single coral stripe on the active line when the classifier says "question".
 */
export default function TranscriptTicker({
  partial,
  history,
  lastWasQuestion,
}: TranscriptTickerProps) {
  const visible = history.slice(-MAX_HISTORY);
  const hasAny = visible.length > 0 || partial;

  return (
    <div style={wrap} aria-live="polite" className="cf-selectable">
      {!hasAny && (
        <div style={emptyHint}>
          <span style={emptyDot} />
          <span style={emptyText}>Awaiting speech</span>
        </div>
      )}

      <AnimatePresence initial={false}>
        {visible.map((line, idx) => {
          const distance = visible.length - 1 - idx; // 0 = newest
          const opacity = 1 - distance * 0.25;
          const isLatestFinal = idx === visible.length - 1 && !partial;
          return (
            <motion.div
              key={`${idx}-${line.slice(0, 20)}`}
              layout="position"
              initial={{ opacity: 0, y: 6, filter: "blur(2px)" }}
              animate={{ opacity, y: 0, filter: "blur(0px)" }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
              style={line_(isLatestFinal && lastWasQuestion)}
            >
              <span style={dash}>—</span>
              <span style={text_()}>{line}</span>
            </motion.div>
          );
        })}
      </AnimatePresence>

      {partial && (
        <motion.div
          key="partial"
          layout="position"
          initial={{ opacity: 0, y: 4 }}
          animate={{ opacity: 0.92, y: 0 }}
          style={line_(false, true)}
        >
          <span style={{ ...dash, color: "var(--accent)" }}>›</span>
          <span style={{ ...text_(true), color: "var(--ink)" }}>
            {partial}
            <span style={cursor} />
          </span>
        </motion.div>
      )}
    </div>
  );
}

const wrap: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  gap: 2,
  minHeight: 76,
  paddingTop: 4,
  paddingBottom: 4,
  overflow: "hidden",
};

const emptyHint: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: 8,
  color: "var(--ink-faint)",
};
const emptyDot: React.CSSProperties = {
  width: 5,
  height: 5,
  borderRadius: "50%",
  background: "var(--line-bright)",
  animation: "cf-blink 1.6s ease-in-out infinite",
};
const emptyText: React.CSSProperties = {
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-2xs)",
  letterSpacing: "var(--track-mono-cap)",
  textTransform: "uppercase",
  color: "var(--ink-faint)",
};

const line_ = (highlight: boolean, isPartial = false): React.CSSProperties => ({
  display: "flex",
  alignItems: isPartial ? "flex-start" : "baseline",
  gap: 8,
  fontFamily: "var(--font-mono)",
  fontSize: isPartial ? "var(--text-sm)" : "var(--text-xs)",
  color: highlight ? "var(--accent-bright)" : "var(--ink-dim)",
  lineHeight: "1.5",
});

const dash: React.CSSProperties = {
  color: "var(--ink-faint)",
  fontSize: "var(--text-xs)",
  flexShrink: 0,
};

// Finalised lines clamp to 2 rows; the live partial gets up to 4 so the
// background speech reads in full instead of being cut off mid-word.
const text_ = (isPartial = false): React.CSSProperties => ({
  flex: 1,
  minWidth: 0,
  display: "-webkit-box",
  WebkitBoxOrient: "vertical",
  WebkitLineClamp: isPartial ? 4 : 2,
  overflow: "hidden",
  whiteSpace: "normal",
  wordBreak: "break-word",
});

const cursor: React.CSSProperties = {
  display: "inline-block",
  width: 2,
  height: "1em",
  background: "var(--accent)",
  marginLeft: 2,
  verticalAlign: "text-bottom",
  animation: "cf-blink 1s step-end infinite",
};
