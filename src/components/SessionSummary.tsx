import { motion } from "framer-motion";
import SummaryView from "./SummaryView";
import CopyButton from "./CopyButton";

interface SessionSummaryProps {
  status: "generating" | "ready";
  summary: string;
  utterances: number;
  onDone: () => void;
}

/**
 * Post-session summary surface. Appears after Stop session. The structured
 * markdown summary the sidecar produces is rendered by the shared SummaryView
 * component; this file owns the surrounding editorial chrome (header, generating
 * state, footer, drag strip).
 */
export default function SessionSummary({
  status,
  summary,
  utterances,
  onDone,
}: SessionSummaryProps) {
  const hasSummary = summary.trim().length > 0;

  return (
    <div style={shell}>
      <div data-tauri-drag-region style={dragStrip} />
      <div style={frame}>
        <header style={header}>
          <p className="cf-mono-caps" style={eyebrow}>
            Session ended · {utterances} utterance{utterances === 1 ? "" : "s"}
          </p>
          <h1 className="cf-serif" style={heading}>
            Here's what was discussed.
          </h1>
        </header>

        <div className="cf-rule" />

        <div style={body}>
          {status === "generating" ? (
            <GeneratingState />
          ) : !hasSummary ? (
            <p style={empty}>No summary available — nothing was transcribed.</p>
          ) : (
            <SummaryView markdown={summary} />
          )}
        </div>

        <div className="cf-rule" />

        <footer style={footer}>
          <button className="cf-btn cf-btn--primary" onClick={onDone}>
            Done
          </button>
          {status === "ready" && hasSummary && (
            <CopyButton text={summary} label="Copy summary" />
          )}
          <span style={{ flex: 1 }} />
          <span className="cf-mono-caps" style={hint}>
            Saved to session history
          </span>
        </footer>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Generating state — calm, minimal pulse
// ---------------------------------------------------------------------------

function GeneratingState() {
  return (
    <div style={generating}>
      <motion.span
        style={generatingDot}
        animate={{ opacity: [0.3, 1, 0.3] }}
        transition={{ duration: 1.4, repeat: Infinity, ease: "easeInOut" }}
      />
      <span className="cf-mono-caps" style={generatingLabel}>
        Summarising the conversation…
      </span>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const shell: React.CSSProperties = {
  position: "fixed",
  inset: 0,
  display: "flex",
  justifyContent: "center",
  alignItems: "stretch",
  padding: "var(--s-5) var(--s-6)",
};

const dragStrip: React.CSSProperties = {
  position: "absolute",
  top: 0,
  left: 0,
  right: 0,
  height: 18,
  zIndex: 50,
};

const frame: React.CSSProperties = {
  width: "100%",
  maxWidth: 720,
  minWidth: 0,
  display: "flex",
  flexDirection: "column",
  paddingTop: "var(--s-5)",
};

const header: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  gap: 6,
  paddingBottom: "var(--s-4)",
};

const eyebrow: React.CSSProperties = {
  color: "var(--ink-faint)",
};

const heading: React.CSSProperties = {
  fontSize: "var(--text-xl)",
  fontStyle: "italic",
  fontWeight: 400,
  letterSpacing: "-0.02em",
  color: "var(--ink)",
  lineHeight: 1.1,
};

const body: React.CSSProperties = {
  flex: 1,
  overflowY: "auto",
  padding: "var(--s-5) 0",
};

const generating: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: 10,
  padding: "var(--s-2) 0",
};

const generatingDot: React.CSSProperties = {
  width: 7,
  height: 7,
  borderRadius: "50%",
  background: "var(--accent)",
  boxShadow: "0 0 12px var(--accent-glow)",
  flexShrink: 0,
};

const generatingLabel: React.CSSProperties = {
  color: "var(--ink-dim)",
};

const empty: React.CSSProperties = {
  fontSize: "var(--text-sm)",
  color: "var(--ink-dim)",
};

const footer: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: "var(--s-3)",
  paddingTop: "var(--s-4)",
};

const hint: React.CSSProperties = {
  color: "var(--ink-faint)",
};
