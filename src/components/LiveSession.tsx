import { useState, KeyboardEvent } from "react";
import { AnimatePresence, motion } from "framer-motion";
import TranscriptTicker from "./TranscriptTicker";
import CopyButton from "./CopyButton";

type SessionStatus = "listening" | "thinking" | "answering";

interface QaItem {
  id: number;
  question: string;
  answer: string;
  sources: string[];
}

interface LiveSessionProps {
  status: SessionStatus;
  /** Vault is (re)indexing — show a "preparing" state, not the idle mic. */
  indexing?: boolean;
  /** Rebuild progress 0–100, or null for indeterminate/cache load. */
  indexingPct?: number | null;
  partialTranscript: string;
  transcriptHistory: string[];
  lastQuestion: string;
  answer: string;
  sources: string[];
  /** Q&A asked this session (oldest→newest), revisitable after autohide. */
  qaHistory?: QaItem[];
  lastError: { code: string; message: string } | null;
  audioLevel: number;
  onStop: () => void;
  onBackToSettings: () => void;
  onDismissError: () => void;
  onManualQuestion?: (q: string) => void;
}

const STATUS_META: Record<
  SessionStatus,
  { label: string; tone: "good" | "warn" | "accent" }
> = {
  listening: { label: "Listening...", tone: "good" },
  thinking: { label: "Thinking...", tone: "warn" },
  answering: { label: "Answering", tone: "accent" },
};

/**
 * Ambient overlay layout with a command bar.
 */
export default function LiveSession({
  status,
  indexing = false,
  indexingPct = null,
  partialTranscript,
  transcriptHistory,
  lastQuestion,
  answer,
  sources,
  qaHistory = [],
  lastError,
  audioLevel,
  onStop,
  onBackToSettings,
  onDismissError,
  onManualQuestion,
}: LiveSessionProps) {
  const meta = indexing
    ? {
        label:
          indexingPct != null
            ? `Preparing vault... ${indexingPct}%`
            : "Preparing vault...",
        tone: "warn" as const,
      }
    : STATUS_META[status];
  const isStreaming = status === "answering";
  const [query, setQuery] = useState("");
  // Which past answer is expanded in the revisit list (null = none).
  const [openQaId, setOpenQaId] = useState<number | null>(null);

  const handleKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" && query.trim()) {
      if (onManualQuestion) onManualQuestion(query.trim());
      setQuery("");
    }
  };

  return (
    <div style={shell}>
      <div data-tauri-drag-region style={dragStrip} />

      <div style={container}>
        <div style={ambientLayer} />
        
        <header style={header}>
          <div style={statusBlock}>
            <span style={statusDotWrap}>
              <motion.span
                style={statusDot(meta.tone, audioLevel)}
                animate={{ opacity: [0.6, 1, 0.6] }}
                transition={{ duration: 1.5, repeat: Infinity, ease: "easeInOut" }}
              />
            </span>
            <span style={statusLabel}>
              {meta.label}
            </span>
          </div>

          <div style={pillRow}>
             <button style={iconBtn} onClick={onBackToSettings} title="Settings">
               <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"></path></svg>
             </button>
             <button style={iconBtn} onClick={onStop} title="Stop Session">
               <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="3" width="18" height="18" rx="2" ry="2"></rect></svg>
             </button>
          </div>
        </header>

        <div style={mainContent}>
          <section style={transcriptZone}>
            <TranscriptTicker
              partial={partialTranscript}
              history={transcriptHistory}
              lastWasQuestion={Boolean(lastQuestion)}
            />
          </section>

          <section style={answerZone}>
            <AnimatePresence initial={false} mode="wait">
              {lastQuestion ? (
                <motion.div
                  key={lastQuestion}
                  initial={{ opacity: 0, y: 10, filter: "blur(4px)" }}
                  animate={{ opacity: 1, y: 0, filter: "blur(0px)" }}
                  exit={{ opacity: 0, y: -10 }}
                  transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
                  style={qaBlock}
                  className="cf-selectable"
                >
                  <p style={qText} className="cf-serif">
                    <span style={qIcon}>✦</span> “{lastQuestion}”
                  </p>

                  <div style={aContainer}>
                    {answer ? (
                      <p style={aText}>
                        {answer}
                        {isStreaming && <span style={cursor} />}
                      </p>
                    ) : (
                      <div style={{ display: "flex", justifyContent: "center", padding: "12px" }}>
                        <ThinkingPulse />
                      </div>
                    )}

                    {!isStreaming && answer.length > 0 && (
                      <CopyButton text={answer} />
                    )}

                    {sources.length > 0 && !isStreaming && answer.length > 0 && (
                      <motion.div
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        transition={{ delay: 0.18 }}
                        style={sourceRow}
                      >
                        {sources.map((src, _i) => (
                          <span key={src} style={sourceChip}>
                            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{marginRight: 4, opacity: 0.7}}><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path><polyline points="14 2 14 8 20 8"></polyline><line x1="16" y1="13" x2="8" y2="13"></line><line x1="16" y1="17" x2="8" y2="17"></line><polyline points="10 9 9 9 8 9"></polyline></svg>
                            <span style={sourceName}>{formatSource(src)}</span>
                          </span>
                        ))}
                      </motion.div>
                    )}
                  </div>
                </motion.div>
              ) : (
                <motion.div
                  key="idle"
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  exit={{ opacity: 0 }}
                  style={indexing || qaHistory.length === 0 ? idleState : idleListState}
                >
                  {indexing ? (
                    <PreparingState />
                  ) : qaHistory.length > 0 ? (
                    <RevisitList
                      items={qaHistory}
                      openId={openQaId}
                      onToggle={(id) =>
                        setOpenQaId((cur) => (cur === id ? null : id))
                      }
                    />
                  ) : (
                    <div style={idleIconWrap}>
                      <motion.div
                        style={ambientGlow}
                        animate={{ opacity: [0.3, 0.7, 0.3], scale: [0.9, 1.1, 0.9] }}
                        transition={{ duration: 3, repeat: Infinity, ease: "easeInOut" }}
                      />
                      <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="var(--ink-faint)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/>
                        <path d="M19 10v2a7 7 0 0 1-14 0v-2"/>
                        <line x1="12" x2="12" y1="19" y2="22"/>
                      </svg>
                    </div>
                  )}
                </motion.div>
              )}
            </AnimatePresence>
          </section>
        </div>

        <div style={commandBarWrap}>
          <div style={commandBarInner}>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--ink-dim)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{marginLeft: 12}}><circle cx="11" cy="11" r="8"></circle><line x1="21" y1="21" x2="16.65" y2="16.65"></line></svg>
            <input 
              type="text" 
              placeholder="Ask anything about the meeting or your vault..." 
              style={commandInput}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={handleKeyDown}
            />
          </div>
        </div>

        <AnimatePresence initial={false}>
          {lastError && (
            <motion.section
              key="error"
              initial={{ opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: "auto" }}
              exit={{ opacity: 0, height: 0 }}
              style={errorBanner}
            >
              <div style={errorBody}>
                <span style={errorMsg}>{lastError.message}</span>
              </div>
              <button className="cf-btn cf-btn--ghost" style={{ padding: "0 8px" }} onClick={onDismissError}>
                ✕
              </button>
            </motion.section>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
}

function ThinkingPulse() {
  return (
    <div style={pulseRow}>
      {[0, 1, 2].map((i) => (
        <motion.span
          key={i}
          style={pulseDot}
          animate={{ opacity: [0.2, 0.8, 0.2], y: [0, -3, 0] }}
          transition={{
            duration: 1.2,
            repeat: Infinity,
            delay: i * 0.2,
            ease: "easeInOut",
          }}
        />
      ))}
    </div>
  );
}

function formatSource(path: string): string {
  const parts = path.split(/[\\/]/);
  return (parts[parts.length - 1] ?? "").replace(/\.md$/i, "");
}

/** Shown in the answer zone while the vault index is being built. */
function PreparingState() {
  return (
    <div style={preparingWrap}>
      <div style={pulseRow}>
        {[0, 1, 2].map((i) => (
          <motion.span
            key={i}
            style={pulseDot}
            animate={{ opacity: [0.2, 0.8, 0.2], y: [0, -3, 0] }}
            transition={{ duration: 1.2, repeat: Infinity, delay: i * 0.2, ease: "easeInOut" }}
          />
        ))}
      </div>
      <p style={preparingLabel}>Preparing your vault…</p>
      <p style={preparingSub}>
        Indexing your notes. This only takes a moment after the first time.
      </p>
    </div>
  );
}

/** Revisitable list of the Q&A asked this session — so an answer that
 * auto-hid from the live view can be reopened instantly. */
function RevisitList({
  items,
  openId,
  onToggle,
}: {
  items: QaItem[];
  openId: number | null;
  onToggle: (id: number) => void;
}) {
  const ordered = [...items].reverse(); // newest first
  return (
    <div style={revisitWrap}>
      <p className="cf-mono-caps" style={revisitHeading}>
        Asked this session · {items.length}
      </p>
      <div style={revisitList}>
        {ordered.map((qa) => {
          const open = qa.id === openId;
          return (
            <div key={qa.id} style={revisitItem}>
              <button style={revisitQ(open)} onClick={() => onToggle(qa.id)}>
                <span style={revisitChevron(open)}>›</span>
                <span style={revisitQText}>{qa.question}</span>
              </button>
              <AnimatePresence initial={false}>
                {open && (
                  <motion.div
                    initial={{ opacity: 0, height: 0 }}
                    animate={{ opacity: 1, height: "auto" }}
                    exit={{ opacity: 0, height: 0 }}
                    transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
                    style={revisitAWrap}
                    className="cf-selectable"
                  >
                    <p style={revisitAText}>{qa.answer}</p>
                    <CopyButton text={qa.answer} />
                    {qa.sources.length > 0 && (
                      <div style={revisitSources}>
                        {qa.sources.map((s) => (
                          <span key={s} style={revisitChip}>
                            {formatSource(s)}
                          </span>
                        ))}
                      </div>
                    )}
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          );
        })}
      </div>
    </div>
  );
}

const shell: React.CSSProperties = {
  position: "fixed",
  inset: 0,
  display: "flex",
  alignItems: "stretch",
  justifyContent: "center",
  padding: "24px",
};

const dragStrip: React.CSSProperties = {
  position: "absolute",
  top: 0,
  left: 0,
  right: 0,
  height: 32,
  zIndex: 50,
};

const container: React.CSSProperties = {
  flex: 1,
  width: "100%",
  display: "flex",
  flexDirection: "column",
  background: "rgba(10, 10, 12, 0.7)",
  backdropFilter: "blur(40px) saturate(200%)",
  WebkitBackdropFilter: "blur(40px) saturate(200%)",
  border: "1px solid rgba(255,255,255,0.06)",
  borderRadius: "20px",
  boxShadow: "0 32px 80px rgba(0,0,0,0.5), inset 0 1px 0 rgba(255,255,255,0.1)",
  overflow: "hidden",
  position: "relative",
};

const ambientLayer: React.CSSProperties = {
  position: "absolute",
  top: 0,
  left: 0,
  right: 0,
  height: "120px",
  background: "linear-gradient(180deg, rgba(255,255,255,0.03) 0%, rgba(255,255,255,0) 100%)",
  pointerEvents: "none",
};

const header: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  justifyContent: "space-between",
  padding: "16px 20px 8px 20px",
  position: "relative",
  zIndex: 10,
};

const statusBlock: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: 12,
};

const statusDotWrap: React.CSSProperties = {
  display: "inline-flex",
  alignItems: "center",
  justifyContent: "center",
};

const statusDot = (tone: "good" | "warn" | "accent", level: number): React.CSSProperties => ({
  width: 8 + (level * 6),
  height: 8 + (level * 6),
  borderRadius: "50%",
  background:
    tone === "good"
      ? "var(--good)"
      : tone === "warn"
        ? "var(--warn)"
        : "var(--accent)",
  boxShadow:
    tone === "accent"
      ? "0 0 12px var(--accent-glow)"
      : "0 0 8px rgba(0,0,0,0.4)",
  transition: "width 0.1s, height 0.1s",
});

const statusLabel: React.CSSProperties = {
  color: "var(--ink-muted)",
  fontSize: "13px",
  fontWeight: 500,
  letterSpacing: "0.2px",
};

const pillRow: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: 12,
};

const iconBtn: React.CSSProperties = {
  background: "rgba(255,255,255,0.03)",
  border: "1px solid rgba(255,255,255,0.05)",
  borderRadius: "8px",
  color: "var(--ink-dim)",
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  width: "32px",
  height: "32px",
  cursor: "pointer",
  transition: "all 0.2s ease",
};

const mainContent: React.CSSProperties = {
  flex: 1,
  display: "flex",
  flexDirection: "column",
  padding: "0 24px 24px 24px",
  gap: "24px",
  position: "relative",
  zIndex: 10,
};

const transcriptZone: React.CSSProperties = {
  flex: "0 0 auto",
  minHeight: "80px",
  // Raised from 140 → 220 px so wrapped transcript lines have room without
  // clipping. The top-fade mask + bottom-align + scroll are all preserved.
  maxHeight: "220px",
  overflowY: "auto",
  display: "flex",
  flexDirection: "column",
  justifyContent: "flex-end",
  maskImage: "linear-gradient(to bottom, transparent, black 18%, black)",
  WebkitMaskImage: "linear-gradient(to bottom, transparent, black 18%, black)",
};

const answerZone: React.CSSProperties = {
  flex: 1,
  display: "flex",
  flexDirection: "column",
};

const qaBlock: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  gap: "16px",
};

const qIcon: React.CSSProperties = {
  color: "var(--accent)",
  marginRight: "6px",
  fontSize: "14px",
  opacity: 0.8,
};

const qText: React.CSSProperties = {
  fontSize: "18px",
  fontStyle: "italic",
  color: "var(--ink)",
  lineHeight: 1.4,
  fontWeight: 400,
};

const aContainer: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  background: "rgba(255,255,255,0.02)",
  borderRadius: "16px",
  padding: "20px",
  border: "1px solid rgba(255,255,255,0.04)",
  boxShadow: "0 4px 12px rgba(0,0,0,0.1)",
};

const aText: React.CSSProperties = {
  fontSize: "15px",
  color: "var(--ink-muted)",
  lineHeight: 1.6,
  fontWeight: 400,
};

const cursor: React.CSSProperties = {
  display: "inline-block",
  width: 2,
  height: "1.1em",
  background: "var(--accent)",
  marginLeft: 4,
  verticalAlign: "middle",
  animation: "cf-blink 1s step-end infinite",
};

const sourceRow: React.CSSProperties = {
  display: "flex",
  gap: 8,
  flexWrap: "wrap",
  marginTop: "16px",
};

const sourceChip: React.CSSProperties = {
  display: "inline-flex",
  alignItems: "center",
  padding: "4px 10px",
  background: "rgba(255,255,255,0.04)",
  border: "1px solid rgba(255,255,255,0.08)",
  borderRadius: "8px",
  transition: "background 0.2s",
  cursor: "pointer",
};

const sourceName: React.CSSProperties = {
  fontSize: "12px",
  color: "var(--ink-muted)",
  fontWeight: 500,
};

const idleState: React.CSSProperties = {
  flex: 1,
  display: "flex",
  flexDirection: "column",
  alignItems: "center",
  justifyContent: "center",
  gap: "16px",
  opacity: 0.6,
};

const idleIconWrap: React.CSSProperties = {
  position: "relative",
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  width: "64px",
  height: "64px",
};

const ambientGlow: React.CSSProperties = {
  position: "absolute",
  inset: 0,
  background: "radial-gradient(circle, var(--accent) 0%, transparent 70%)",
  opacity: 0.1,
  filter: "blur(8px)",
};

const pulseRow: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: 6,
  height: "24px",
};

const pulseDot: React.CSSProperties = {
  display: "inline-block",
  width: 6,
  height: 6,
  background: "var(--accent)",
  borderRadius: "50%",
};

// Idle answer-zone variant used when showing the revisit list: top-aligned and
// scrollable instead of centered.
const idleListState: React.CSSProperties = {
  flex: 1,
  display: "flex",
  flexDirection: "column",
  width: "100%",
  overflowY: "auto",
  paddingTop: 2,
};

const preparingWrap: React.CSSProperties = {
  flex: 1,
  display: "flex",
  flexDirection: "column",
  alignItems: "center",
  justifyContent: "center",
  gap: 10,
  textAlign: "center",
  padding: "0 24px",
};

const preparingLabel: React.CSSProperties = {
  fontSize: "15px",
  color: "var(--ink-muted)",
  fontWeight: 500,
};

const preparingSub: React.CSSProperties = {
  fontSize: "12.5px",
  color: "var(--ink-faint)",
  maxWidth: 320,
  lineHeight: 1.5,
};

const revisitWrap: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  gap: 10,
  width: "100%",
};

const revisitHeading: React.CSSProperties = {
  color: "var(--ink-faint)",
  paddingLeft: 2,
};

const revisitList: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  gap: 6,
};

const revisitItem: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  border: "1px solid rgba(255,255,255,0.05)",
  borderRadius: "12px",
  background: "rgba(255,255,255,0.02)",
  overflow: "hidden",
};

const revisitQ = (open: boolean): React.CSSProperties => ({
  display: "flex",
  alignItems: "center",
  gap: 10,
  width: "100%",
  textAlign: "left",
  background: "transparent",
  border: "none",
  cursor: "pointer",
  padding: "12px 14px",
  color: open ? "var(--ink)" : "var(--ink-muted)",
});

const revisitQText: React.CSSProperties = {
  flex: 1,
  fontSize: "14px",
  fontStyle: "italic",
  fontFamily: "var(--font-serif)",
  lineHeight: 1.35,
};

const revisitChevron = (open: boolean): React.CSSProperties => ({
  color: "var(--accent)",
  fontSize: "16px",
  flexShrink: 0,
  transform: open ? "rotate(90deg)" : "rotate(0deg)",
  transition: "transform 0.2s var(--ease-out)",
});

const revisitAWrap: React.CSSProperties = {
  padding: "0 14px 14px 36px",
};

const revisitAText: React.CSSProperties = {
  fontSize: "14px",
  color: "var(--ink-muted)",
  lineHeight: 1.6,
};

const revisitSources: React.CSSProperties = {
  display: "flex",
  gap: 6,
  flexWrap: "wrap",
  marginTop: 10,
};

const revisitChip: React.CSSProperties = {
  fontSize: "11px",
  color: "var(--ink-muted)",
  padding: "3px 8px",
  background: "rgba(255,255,255,0.04)",
  border: "1px solid rgba(255,255,255,0.08)",
  borderRadius: "6px",
};

const commandBarWrap: React.CSSProperties = {
  padding: "16px 24px",
  borderTop: "1px solid rgba(255,255,255,0.06)",
  background: "rgba(0,0,0,0.2)",
};

const commandBarInner: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  background: "rgba(255,255,255,0.03)",
  border: "1px solid rgba(255,255,255,0.08)",
  borderRadius: "12px",
  padding: "2px",
  transition: "all 0.2s",
};

const commandInput: React.CSSProperties = {
  flex: 1,
  background: "transparent",
  border: "none",
  color: "var(--ink)",
  fontSize: "14px",
  padding: "12px 12px",
  outline: "none",
  fontFamily: "var(--font-sans)",
};

const errorBanner: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  background: "rgba(220, 38, 38, 0.15)",
  padding: "12px 24px",
  position: "absolute",
  bottom: 0,
  left: 0,
  right: 0,
  borderTop: "1px solid rgba(220, 38, 38, 0.3)",
};

const errorBody: React.CSSProperties = {
  flex: 1,
  display: "flex",
  alignItems: "center",
};

const errorMsg: React.CSSProperties = {
  fontSize: "13px",
  color: "var(--ink-muted)",
};
