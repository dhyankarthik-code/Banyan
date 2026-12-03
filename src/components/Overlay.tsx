import { AnimatePresence, motion } from "framer-motion";

interface OverlayProps {
  visible: boolean;
  answer: string;
  sources: string[];
  isStreaming: boolean;
  isThinking: boolean;
}

/**
 * Floating answer card for the transparent overlay window. Editorial mono.
 * No background gradient — the parent (transparent Tauri window) is the canvas.
 * The card itself has hairline borders, coral accent strip, and a subtle
 * inner glow so it reads against any video-call background.
 */
export default function Overlay({
  visible,
  answer,
  sources,
  isStreaming,
  isThinking,
}: OverlayProps) {
  return (
    <AnimatePresence>
      {visible && (
        <motion.div
          key="overlay-card"
          initial={{ opacity: 0, x: -12, filter: "blur(4px)" }}
          animate={{ opacity: 1, x: 0, filter: "blur(0px)" }}
          exit={{ opacity: 0, x: -8, filter: "blur(2px)" }}
          transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
          style={card}
        >
          <span style={accentStripe} />

          <header style={cardHeader}>
            <span style={live} />
            <span className="cf-mono-caps" style={cardEyebrow}>
              {isStreaming
                ? "Answering"
                : isThinking
                  ? "Reading vault"
                  : "Answer"}
            </span>
          </header>

          {isThinking && !answer && (
            <div style={thinkingRow}>
              {[0, 1, 2].map((i) => (
                <motion.span
                  key={i}
                  style={dot}
                  animate={{ opacity: [0.25, 1, 0.25], y: [0, -2, 0] }}
                  transition={{
                    duration: 1.05,
                    repeat: Infinity,
                    delay: i * 0.18,
                    ease: "easeInOut",
                  }}
                />
              ))}
            </div>
          )}

          {answer && (
            <p style={answerText}>
              {answer}
              {isStreaming && <span style={cursor} />}
            </p>
          )}

          {sources.length > 0 && !isStreaming && (
            <motion.div
              initial={{ opacity: 0, y: 4 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 0.2, duration: 0.22 }}
              style={sourceRow}
            >
              {sources.map((src, i) => (
                <span key={src} style={sourceChip}>
                  <span style={sourceNum} className="cf-mono">
                    {String(i + 1).padStart(2, "0")}
                  </span>
                  <span style={sourceName}>{formatSource(src)}</span>
                </span>
              ))}
            </motion.div>
          )}
        </motion.div>
      )}
    </AnimatePresence>
  );
}

function formatSource(path: string): string {
  const parts = path.split(/[\\/]/);
  return (parts[parts.length - 1] ?? "").replace(/\.md$/i, "");
}

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const card: React.CSSProperties = {
  position: "fixed",
  top: 24,
  left: 24,
  right: 24,
  maxWidth: 540,
  background: "oklch(10% 0.005 60 / 0.86)",
  backdropFilter: "blur(28px) saturate(160%)",
  WebkitBackdropFilter: "blur(28px) saturate(160%)",
  border: "1px solid var(--line)",
  borderRadius: "var(--radius-lg)",
  boxShadow: "var(--shadow-float)",
  padding: "18px 22px",
  display: "flex",
  flexDirection: "column",
  gap: "var(--s-3)",
  overflow: "hidden",
};

const accentStripe: React.CSSProperties = {
  position: "absolute",
  top: 0,
  bottom: 0,
  left: 0,
  width: 2,
  background: "var(--accent)",
  boxShadow: "0 0 14px var(--accent-glow)",
};

const cardHeader: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: 8,
};

const live: React.CSSProperties = {
  width: 6,
  height: 6,
  borderRadius: "50%",
  background: "var(--accent)",
  boxShadow: "0 0 10px var(--accent-glow)",
};

const cardEyebrow: React.CSSProperties = {
  color: "var(--ink-dim)",
};

const thinkingRow: React.CSSProperties = {
  display: "flex",
  gap: 6,
  alignItems: "center",
  paddingTop: 2,
  paddingBottom: 4,
};

const dot: React.CSSProperties = {
  width: 5,
  height: 5,
  borderRadius: "50%",
  background: "var(--ink-muted)",
  display: "inline-block",
};

const answerText: React.CSSProperties = {
  fontSize: "var(--text-base)",
  fontWeight: 400,
  lineHeight: "var(--leading-relaxed)",
  color: "var(--ink)",
  letterSpacing: "var(--track-snug)",
};

const cursor: React.CSSProperties = {
  display: "inline-block",
  width: 2,
  height: "1em",
  background: "var(--accent)",
  marginLeft: 2,
  verticalAlign: "text-bottom",
  animation: "cf-blink 1s step-end infinite",
};

const sourceRow: React.CSSProperties = {
  display: "flex",
  gap: 6,
  flexWrap: "wrap",
  marginTop: 2,
};

const sourceChip: React.CSSProperties = {
  display: "inline-flex",
  alignItems: "center",
  gap: 6,
  padding: "3px 9px",
  border: "1px solid var(--line)",
  borderRadius: "var(--radius-pill)",
  background: "oklch(13% 0.005 60 / 0.6)",
};

const sourceNum: React.CSSProperties = {
  fontSize: "var(--text-2xs)",
  color: "var(--ink-faint)",
  fontVariantNumeric: "tabular-nums",
};

const sourceName: React.CSSProperties = {
  fontSize: "var(--text-xs)",
  color: "var(--ink-muted)",
};
