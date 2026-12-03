import {
  KBarProvider,
  KBarPortal,
  KBarPositioner,
  KBarAnimator,
  KBarSearch,
  KBarResults,
  useMatches,
  Action,
} from "kbar";
import { ReactNode } from "react";

interface CommandPaletteProps {
  children: ReactNode;
  actions: Action[];
}

/**
 * Ctrl+K command palette. Wraps the app so any descendant can trigger an action
 * by registering with `useRegisterActions`. The visual treatment matches the
 * editorial-mono direction: hairline border, mono input, no rounded buttons,
 * coral accent on the active row.
 */
export default function CommandPalette({ children, actions }: CommandPaletteProps) {
  return (
    <KBarProvider actions={actions} options={{ enableHistory: false }}>
      <KBarPortal>
        <KBarPositioner style={positioner}>
          <KBarAnimator style={animator}>
            <div style={searchWrap}>
              <span style={searchPrefix}>›</span>
              <KBarSearch
                style={searchInput}
                placeholder="Search actions, vault, settings…"
              />
              <kbd style={kbd}>esc</kbd>
            </div>
            <div style={resultsWrap}>
              <Results />
            </div>
            <div style={footerStrip}>
              <span style={footerNote}>↑↓ navigate</span>
              <span style={footerNote}>⏎ select</span>
              <span style={footerNoteRight}>CF Software · v0.1</span>
            </div>
          </KBarAnimator>
        </KBarPositioner>
      </KBarPortal>
      {children}
    </KBarProvider>
  );
}

function Results() {
  const { results } = useMatches();
  return (
    <KBarResults
      items={results}
      onRender={({ item, active }) =>
        typeof item === "string" ? (
          <div style={sectionLabel}>{item}</div>
        ) : (
          <div style={resultRow(active)}>
            <span style={resultName(active)}>{item.name}</span>
            {item.shortcut && item.shortcut.length > 0 && (
              <span style={resultShortcut}>{item.shortcut.join(" ")}</span>
            )}
          </div>
        )
      }
    />
  );
}

const positioner: React.CSSProperties = {
  position: "fixed",
  inset: 0,
  display: "flex",
  alignItems: "flex-start",
  justifyContent: "center",
  paddingTop: "10vh",
  background: "oklch(0% 0 0 / 0.55)",
  backdropFilter: "blur(4px)",
  zIndex: 9999,
};

const animator: React.CSSProperties = {
  width: "min(560px, 90vw)",
  background: "var(--bg-raised)",
  border: "1px solid var(--line-bright)",
  borderRadius: "var(--radius-lg)",
  overflow: "hidden",
  boxShadow: "var(--shadow-float)",
  color: "var(--ink)",
};

const searchWrap: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: 12,
  padding: "16px 18px",
  borderBottom: "1px solid var(--line)",
};

const searchPrefix: React.CSSProperties = {
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-md)",
  color: "var(--accent)",
};

const searchInput: React.CSSProperties = {
  flex: 1,
  background: "transparent",
  border: 0,
  outline: "none",
  color: "var(--ink)",
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-base)",
  letterSpacing: "var(--track-snug)",
};

const kbd: React.CSSProperties = {
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-2xs)",
  color: "var(--ink-faint)",
  padding: "2px 6px",
  border: "1px solid var(--line)",
  borderRadius: 4,
  textTransform: "uppercase",
  letterSpacing: "var(--track-mono-cap)",
};

const resultsWrap: React.CSSProperties = {
  maxHeight: 380,
  overflowY: "auto",
  padding: "6px 0",
};

const sectionLabel: React.CSSProperties = {
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-2xs)",
  textTransform: "uppercase",
  letterSpacing: "var(--track-mono-cap)",
  color: "var(--ink-faint)",
  padding: "12px 18px 4px",
};

const resultRow = (active: boolean): React.CSSProperties => ({
  display: "flex",
  alignItems: "center",
  justifyContent: "space-between",
  padding: "10px 18px",
  position: "relative",
  background: active ? "var(--accent-soft)" : "transparent",
  borderLeft: active ? "2px solid var(--accent)" : "2px solid transparent",
  transition: "background var(--d-fast) var(--ease-out)",
  cursor: "pointer",
});

const resultName = (active: boolean): React.CSSProperties => ({
  fontSize: "var(--text-base)",
  color: active ? "var(--ink)" : "var(--ink-muted)",
  letterSpacing: "var(--track-snug)",
});

const resultShortcut: React.CSSProperties = {
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-2xs)",
  color: "var(--ink-dim)",
  letterSpacing: "var(--track-mono-cap)",
  textTransform: "uppercase",
};

const footerStrip: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: 16,
  padding: "10px 18px",
  borderTop: "1px solid var(--line)",
  background: "var(--bg-sunken)",
};

const footerNote: React.CSSProperties = {
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-2xs)",
  letterSpacing: "var(--track-mono-cap)",
  textTransform: "uppercase",
  color: "var(--ink-faint)",
};

const footerNoteRight: React.CSSProperties = {
  ...footerNote,
  marginLeft: "auto",
};
