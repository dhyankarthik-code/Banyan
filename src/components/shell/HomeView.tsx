/* CF Software — Home dashboard. Landing surface: start a session, glance
   at real status + history, jump back into recent meetings. Stats are
   derived only from data the session store actually returns. */

import { Icon } from "./icons";
import MeetingRow from "./MeetingRow";
import {
  aggregateStats,
  fmtDuration,
  type MeetingSummaryVM,
} from "../../lib/meeting";
import type { ShellPage } from "./AppShell";

function greeting(): string {
  const h = new Date().getHours();
  if (h < 12) return "Good morning";
  if (h < 18) return "Good afternoon";
  return "Good evening";
}

function vaultName(vaultPath: string): string {
  if (!vaultPath) return "No vault set";
  const parts = vaultPath.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? vaultPath;
}

interface HomeViewProps {
  meetings: MeetingSummaryVM[];
  connected: boolean;
  vaultPath: string;
  /** Vault index building (post-onboarding / on connect). */
  indexing: boolean;
  /** Rebuild progress 0–100, or null for an indeterminate/cache load. */
  indexingPct: number | null;
  onStart: () => void;
  startDisabled: boolean;
  onOpenMeeting: (id: number) => void;
  onNavigate: (page: ShellPage) => void;
}

export default function HomeView({
  meetings,
  connected,
  vaultPath,
  indexing,
  indexingPct,
  onStart,
  startDisabled,
  onOpenMeeting,
  onNavigate,
}: HomeViewProps) {
  const recent = meetings.slice(0, 4);
  const stats = aggregateStats(meetings);
  const today = new Date().toLocaleDateString("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
  });

  return (
    <div className="cf-page cf-fade">
      <div className="cf-page__head">
        <span className="cf-page__eyebrow">{today}</span>
        <h1 className="cf-page__title">{greeting()}.</h1>
        <p className="cf-page__sub">
          CF Software is listening on the side. Start a session before your next
          call and it'll answer from your vault in real time.
        </p>
      </div>

      {/* Start hero */}
      <div
        className="cf-card cf-card--pad cf-rise"
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "var(--s-5)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "var(--s-4)", minWidth: 0 }}>
          <div style={heroGlyph}>
            <Icon.mic style={{ width: 22, height: 22, color: "var(--ink)" }} />
            <span style={heroGlyphRing} />
          </div>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: "var(--text-md)", color: "var(--ink)", letterSpacing: "var(--track-snug)" }}>
              {indexing ? "Preparing your vault" : "Ready when you are"}
            </div>
            <div style={{ marginTop: 4, fontFamily: "var(--font-mono)", fontSize: "var(--text-xs)", color: "var(--ink-dim)" }}>
              {indexing
                ? indexingPct != null
                  ? `Indexing notes · ${indexingPct}%`
                  : "Checking index…"
                : `${connected ? "Sidecar online" : "Sidecar offline"} · vault ${vaultName(vaultPath)}`}
            </div>
            {indexing && (
              <div style={indexTrack} aria-hidden>
                <div
                  style={{
                    ...indexFill,
                    width: indexingPct != null ? `${indexingPct}%` : "40%",
                    ...(indexingPct == null ? { animation: "cf-indeterminate 1.2s ease-in-out infinite" } : null),
                  }}
                />
              </div>
            )}
          </div>
        </div>
        <button
          className="cf-btn cf-btn--primary"
          onClick={onStart}
          disabled={startDisabled}
          style={{ flexShrink: 0, display: "inline-flex", alignItems: "center", gap: 8 }}
        >
          {indexing
            ? "Preparing…"
            : connected
              ? "Start session"
              : "Waiting for sidecar…"}
          {connected && !indexing && <Icon.arrow style={{ width: 15, height: 15 }} />}
        </button>
      </div>

      {/* Stats — only what the store can back today */}
      <div className="cf-grid cf-grid--3" style={{ marginTop: "var(--s-5)" }}>
        <div className="cf-card cf-card--pad">
          <div className="cf-stat__num">{stats.sessions}</div>
          <div className="cf-stat__label">Sessions</div>
          <div className="cf-stat__sub">{fmtDuration(stats.totalMinutes)} captured</div>
        </div>
        <div className="cf-card cf-card--pad">
          <div className="cf-stat__num">{stats.utterances}</div>
          <div className="cf-stat__label">Utterances logged</div>
          <div className="cf-stat__sub">across every session</div>
        </div>
        <div className="cf-card cf-card--pad cf-card--link" onClick={() => onNavigate("vault")}>
          <div className="cf-stat__num" style={{ fontSize: "var(--text-lg)", fontStyle: "normal", fontFamily: "var(--font-mono)" }}>
            {vaultName(vaultPath)}
          </div>
          <div className="cf-stat__label">Vault</div>
          <div className="cf-stat__sub">Browse the indexed notes →</div>
        </div>
      </div>

      {/* Recent meetings */}
      <div className="cf-sec-head">
        <span className="cf-sec-head__title">Recent meetings</span>
        {meetings.length > 0 && (
          <button className="cf-sec-head__action" onClick={() => onNavigate("meetings")}>
            View all →
          </button>
        )}
      </div>
      {recent.length === 0 ? (
        <div className="cf-empty">
          <Icon.meetings className="cf-empty__icon" />
          <div className="cf-empty__title">No sessions yet</div>
          <div className="cf-empty__sub">Start a session and it'll be saved here.</div>
        </div>
      ) : (
        <div className="cf-mlist">
          {recent.map((m) => (
            <MeetingRow key={m.id} meeting={m} onOpen={() => onOpenMeeting(m.id)} />
          ))}
        </div>
      )}
    </div>
  );
}

const indexTrack: React.CSSProperties = {
  marginTop: 8,
  width: 220,
  maxWidth: "100%",
  height: 4,
  borderRadius: 2,
  background: "var(--line)",
  overflow: "hidden",
};

const indexFill: React.CSSProperties = {
  height: "100%",
  borderRadius: 2,
  background: "var(--accent)",
  boxShadow: "0 0 10px var(--accent-glow)",
  transition: "width 240ms var(--ease-out-expo, ease-out)",
};

const heroGlyph: React.CSSProperties = {
  position: "relative",
  width: 52,
  height: 52,
  borderRadius: 14,
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  background: "rgba(255,255,255,0.05)",
  border: "1px solid var(--line)",
  flexShrink: 0,
};

const heroGlyphRing: React.CSSProperties = {
  position: "absolute",
  inset: -4,
  borderRadius: 18,
  border: "1px solid var(--accent-soft)",
  animation: "cf-breathe 3s ease-in-out infinite",
};
