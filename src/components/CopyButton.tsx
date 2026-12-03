import { useEffect, useRef, useState } from "react";

interface CopyButtonProps {
  text: string;
  label?: string;
}

/**
 * Small mono-caps copy affordance for answer/summary text. Flashes "Copied"
 * for a beat after a successful write; failures fall back to showing "Failed"
 * rather than dying silently (clipboard can be denied in some webviews).
 */
export default function CopyButton({ text, label = "Copy" }: CopyButtonProps) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timer.current !== null) window.clearTimeout(timer.current);
    };
  }, []);

  const flash = (next: "copied" | "failed") => {
    setState(next);
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setState("idle"), 1400);
  };

  const onCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      flash("copied");
    } catch {
      flash("failed");
    }
  };

  return (
    <button
      type="button"
      className="cf-mono-caps"
      style={{ ...btn, ...(state === "copied" ? btnCopied : null) }}
      onClick={onCopy}
      title="Copy to clipboard"
    >
      {state === "idle" ? label : state === "copied" ? "Copied" : "Failed"}
    </button>
  );
}

const btn: React.CSSProperties = {
  alignSelf: "flex-start",
  background: "transparent",
  border: "1px solid rgba(255, 255, 255, 0.12)",
  borderRadius: 6,
  color: "var(--ink-dim)",
  cursor: "pointer",
  fontSize: 10,
  letterSpacing: "0.08em",
  padding: "3px 8px",
  transition: "color 120ms ease, border-color 120ms ease",
  userSelect: "none",
  WebkitUserSelect: "none",
};

const btnCopied: React.CSSProperties = {
  color: "var(--good)",
  borderColor: "var(--good)",
};
