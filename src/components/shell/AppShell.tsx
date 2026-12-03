/* CF Software — persistent app shell (nav rail + content).
   The shell is the idle, non-call frame; full-frame focus modes
   (loading, onboarding, live session, summary, overlay) take over
   the whole window and never render inside it. */

import { useMemo } from "react";
import { Icon } from "./icons";

export type ShellPage = "home" | "meetings" | "vault" | "settings";

const NAV_ITEMS: { id: ShellPage; label: string; icon: keyof typeof Icon }[] = [
  { id: "home", label: "Home", icon: "home" },
  { id: "meetings", label: "Meetings", icon: "meetings" },
  { id: "vault", label: "Vault", icon: "vault" },
];

interface NavRailProps {
  page: ShellPage;
  onNavigate: (page: ShellPage) => void;
  onPrimary: () => void;
  primaryLabel: string;
  primaryDisabled: boolean;
  sessionActive: boolean;
  sessionElapsed: number; // seconds
  connected: boolean;
  meetingCount: number;
}

function NavRail({
  page,
  onNavigate,
  onPrimary,
  primaryLabel,
  primaryDisabled,
  sessionActive,
  sessionElapsed,
  connected,
  meetingCount,
}: NavRailProps) {
  const recClock = useMemo(() => {
    const m = Math.floor(sessionElapsed / 60);
    const s = sessionElapsed % 60;
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }, [sessionElapsed]);

  return (
    <nav className="cf-nav">
      <div className="cf-nav__brand">
        <span className="cf-nav__brand-c">C</span>
        <span className="cf-nav__brand-dot" />
        <span className="cf-nav__brand-word">CF Software</span>
      </div>

      <button
        className="cf-nav__cta"
        onClick={onPrimary}
        disabled={primaryDisabled}
      >
        <Icon.mic style={{ width: 16, height: 16 }} />
        <span>{primaryLabel}</span>
      </button>

      <div className="cf-nav__group">
        {NAV_ITEMS.map((it) => {
          const IconCmp = Icon[it.icon];
          return (
            <button
              key={it.id}
              className="cf-nav__item"
              data-active={page === it.id}
              onClick={() => onNavigate(it.id)}
            >
              <IconCmp className="cf-nav__item-icon" />
              <span>{it.label}</span>
              {it.id === "meetings" && meetingCount > 0 && (
                <span className="cf-nav__item-count">{meetingCount}</span>
              )}
            </button>
          );
        })}
      </div>

      <div className="cf-nav__spacer" />

      {sessionActive && (
        <div className="cf-nav__rec">
          <span className="cf-nav__rec-dot" />
          <span className="cf-nav__rec-label">Recording</span>
          <span className="cf-nav__rec-time">{recClock}</span>
        </div>
      )}

      <div className="cf-nav__foot">
        <div className="cf-nav__status">
          <span className="cf-nav__status-dot" data-on={connected} />
          <span className="cf-nav__status-label">
            {connected ? "Sidecar online" : "Sidecar offline"}
          </span>
        </div>
        <button
          className="cf-nav__item"
          data-active={page === "settings"}
          onClick={() => onNavigate("settings")}
        >
          <Icon.settings className="cf-nav__item-icon" />
          <span>Settings</span>
        </button>
      </div>
    </nav>
  );
}

interface AppShellProps extends NavRailProps {
  children: React.ReactNode;
}

export default function AppShell({ children, ...rail }: AppShellProps) {
  return (
    <div className="cf-app">
      <NavRail {...rail} />
      <main className="cf-content">{children}</main>
    </div>
  );
}
