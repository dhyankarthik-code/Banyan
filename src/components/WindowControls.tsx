/**
 * WindowControls — always-present drag strip + pin/minimize/maximize/close cluster.
 *
 * Layout (fixed, pointer-events managed per layer):
 *   Layer 1 (z-index 9000): full-width drag strip at the very top, pointer-events auto
 *   Layer 2 (z-index 9001): button cluster at top-right, pointer-events auto
 *
 * The two layers are siblings so button clicks are never swallowed by the drag region.
 *
 * Pin toggles always-on-top: the overlay launches pinned (it must float over the
 * call window), but unpinning lets other apps come in front so the user can
 * switch away without minimizing.
 */

import { useEffect, useRef, useState } from "react";
import { isTauri } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";

const STRIP_HEIGHT = 28; // px — tall enough to grab but short enough to be unobtrusive

export default function WindowControls() {
  const appWindow = useRef<ReturnType<typeof getCurrentWindow> | null>(null);
  const [isMaximized, setIsMaximized] = useState(false);
  // Matches tauri.conf.json's alwaysOnTop until the real state loads.
  const [isPinned, setIsPinned] = useState(true);

  useEffect(() => {
    if (!isTauri()) return;
    const win = getCurrentWindow();
    appWindow.current = win;

    let cancelled = false;
    let unlisten: (() => void) | undefined;

    (async () => {
      try {
        const [maximized, pinned] = await Promise.all([
          win.isMaximized(),
          win.isAlwaysOnTop(),
        ]);
        if (cancelled) return;
        setIsMaximized(maximized);
        setIsPinned(pinned);
        // Keep the maximize icon honest when the size changes by any means
        // (double-click drag strip, snap, Win+Up, our own button).
        unlisten = await win.onResized(async () => {
          try {
            setIsMaximized(await win.isMaximized());
          } catch (err) {
            console.error("[WindowControls] isMaximized failed:", err);
          }
        });
        if (cancelled) unlisten();
      } catch (err) {
        console.error("[WindowControls] window state sync failed:", err);
      }
    })();

    return () => {
      cancelled = true;
      unlisten?.();
    };
  }, []);

  async function handleTogglePin() {
    if (!isTauri() || !appWindow.current) return;
    const next = !isPinned;
    try {
      await appWindow.current.setAlwaysOnTop(next);
      setIsPinned(next);
    } catch (err) {
      console.error("[WindowControls] setAlwaysOnTop failed:", err);
    }
  }

  async function handleMinimize() {
    if (!isTauri() || !appWindow.current) return;
    try {
      await appWindow.current.minimize();
    } catch (err) {
      console.error("[WindowControls] minimize failed:", err);
    }
  }

  async function handleToggleMaximize() {
    if (!isTauri() || !appWindow.current) return;
    try {
      await appWindow.current.toggleMaximize();
      setIsMaximized(await appWindow.current.isMaximized());
    } catch (err) {
      console.error("[WindowControls] toggleMaximize failed:", err);
    }
  }

  async function handleClose() {
    if (!isTauri() || !appWindow.current) return;
    try {
      await appWindow.current.close();
    } catch (err) {
      console.error("[WindowControls] close failed:", err);
    }
  }

  return (
    <>
      {/* Drag strip — sits behind the buttons */}
      <div
        data-tauri-drag-region
        style={dragStripStyle}
        aria-hidden="true"
      />

      {/* Button cluster — sibling so it receives its own pointer events */}
      <div style={buttonClusterStyle}>
        <button
          onClick={handleTogglePin}
          style={isPinned ? pinnedBtnStyle : btnStyle}
          title={
            isPinned
              ? "Pinned on top — click to let other windows in front"
              : "Not pinned — click to keep on top"
          }
          aria-label={isPinned ? "Unpin from top" : "Pin on top"}
          aria-pressed={isPinned}
          onMouseEnter={(e) => applyHover(e.currentTarget, true)}
          onMouseLeave={(e) => applyHover(e.currentTarget, false, isPinned)}
        >
          <PinIcon pinned={isPinned} />
        </button>
        <button
          onClick={handleMinimize}
          style={btnStyle}
          title="Minimize"
          aria-label="Minimize window"
          onMouseEnter={(e) => applyHover(e.currentTarget, true)}
          onMouseLeave={(e) => applyHover(e.currentTarget, false)}
        >
          <MinimizeIcon />
        </button>
        <button
          onClick={handleToggleMaximize}
          style={btnStyle}
          title={isMaximized ? "Restore" : "Maximize"}
          aria-label={isMaximized ? "Restore window" : "Maximize window"}
          onMouseEnter={(e) => applyHover(e.currentTarget, true)}
          onMouseLeave={(e) => applyHover(e.currentTarget, false)}
        >
          {isMaximized ? <RestoreIcon /> : <MaximizeIcon />}
        </button>
        <button
          onClick={handleClose}
          style={btnStyle}
          title="Close"
          aria-label="Close window"
          onMouseEnter={(e) => applyHover(e.currentTarget, true)}
          onMouseLeave={(e) => applyHover(e.currentTarget, false)}
        >
          <CloseIcon />
        </button>
      </div>
    </>
  );
}

/** Mutate button background on hover — avoids a CSS class dependency. */
function applyHover(el: HTMLButtonElement, on: boolean, emphasized = false) {
  el.style.background = on
    ? "rgba(255, 255, 255, 0.08)"
    : "transparent";
  el.style.color = on || emphasized ? "var(--ink-muted)" : "var(--ink-dim)";
}

// ── Icons ────────────────────────────────────────────────────────────────────

function PinIcon({ pinned }: { pinned: boolean }) {
  return (
    <svg
      width="10"
      height="10"
      viewBox="0 0 10 10"
      fill="none"
      aria-hidden="true"
      style={{ display: "block" }}
    >
      <circle
        cx="5"
        cy="3.2"
        r="1.9"
        stroke="currentColor"
        strokeWidth="1.5"
        fill={pinned ? "currentColor" : "none"}
      />
      <line
        x1="5"
        y1="5.4"
        x2="5"
        y2="9"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      {!pinned && (
        <line
          x1="1.2"
          y1="8.8"
          x2="8.8"
          y2="1.2"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
        />
      )}
    </svg>
  );
}

function MinimizeIcon() {
  return (
    <svg
      width="10"
      height="10"
      viewBox="0 0 10 10"
      fill="none"
      aria-hidden="true"
      style={{ display: "block" }}
    >
      <line
        x1="1"
        y1="5"
        x2="9"
        y2="5"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
    </svg>
  );
}

function MaximizeIcon() {
  return (
    <svg
      width="10"
      height="10"
      viewBox="0 0 10 10"
      fill="none"
      aria-hidden="true"
      style={{ display: "block" }}
    >
      <rect
        x="1.75"
        y="1.75"
        width="6.5"
        height="6.5"
        rx="1"
        stroke="currentColor"
        strokeWidth="1.5"
      />
    </svg>
  );
}

function RestoreIcon() {
  return (
    <svg
      width="10"
      height="10"
      viewBox="0 0 10 10"
      fill="none"
      aria-hidden="true"
      style={{ display: "block" }}
    >
      {/* back window */}
      <path
        d="M3.75 3.25v-.5a1 1 0 0 1 1-1h2.5a1 1 0 0 1 1 1v2.5a1 1 0 0 1-1 1h-.5"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      {/* front window */}
      <rect
        x="1.75"
        y="3.25"
        width="5"
        height="5"
        rx="1"
        stroke="currentColor"
        strokeWidth="1.5"
      />
    </svg>
  );
}

function CloseIcon() {
  return (
    <svg
      width="10"
      height="10"
      viewBox="0 0 10 10"
      fill="none"
      aria-hidden="true"
      style={{ display: "block" }}
    >
      <line
        x1="1.5"
        y1="1.5"
        x2="8.5"
        y2="8.5"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      <line
        x1="8.5"
        y1="1.5"
        x2="1.5"
        y2="8.5"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
    </svg>
  );
}

// ── Styles ───────────────────────────────────────────────────────────────────

const dragStripStyle: React.CSSProperties = {
  position: "fixed",
  top: 0,
  left: 0,
  right: 0,
  height: STRIP_HEIGHT,
  zIndex: 9000,
  // Transparent — no visual chrome; its only purpose is to capture drag events
  cursor: "grab",
};

const buttonClusterStyle: React.CSSProperties = {
  position: "fixed",
  top: 0,
  right: 0,
  height: STRIP_HEIGHT,
  zIndex: 9001,
  display: "flex",
  alignItems: "center",
  gap: 2,
  padding: "0 6px",
  // Ensure this strip doesn't block clicks that fall outside the buttons
  pointerEvents: "none",
};

const btnStyle: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  width: 22,
  height: 22,
  borderRadius: "var(--radius-sm)",
  background: "transparent",
  color: "var(--ink-dim)",
  border: "none",
  cursor: "pointer",
  // Re-enable pointer events for each individual button
  pointerEvents: "auto",
  transition: "background var(--d-fast) var(--ease-out), color var(--d-fast) var(--ease-out)",
  flexShrink: 0,
};

// The active pin reads slightly brighter so its on-state is visible at rest.
const pinnedBtnStyle: React.CSSProperties = {
  ...btnStyle,
  color: "var(--ink-muted)",
};
