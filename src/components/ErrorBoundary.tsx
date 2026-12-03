import React from "react";

interface ErrorBoundaryProps {
  children: React.ReactNode;
}

interface ErrorBoundaryState {
  error: Error | null;
}

export default class ErrorBoundary extends React.Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    console.error("[app] render error:", error, info);
  }

  handleReload = (): void => {
    window.location.reload();
  };

  render(): React.ReactNode {
    const { error } = this.state;
    if (!error) return this.props.children;

    return (
      <div style={styles.container}>
        <div style={styles.card}>
          <h1 style={styles.h1}>CF Software hit a render error</h1>
          <p style={styles.message}>{error.message || String(error)}</p>
          {error.stack && (
            <pre style={styles.stack}>{error.stack.slice(0, 1200)}</pre>
          )}
          <button style={styles.btn} onClick={this.handleReload}>
            Reload window
          </button>
        </div>
      </div>
    );
  }
}

const styles: Record<string, React.CSSProperties> = {
  container: {
    position: "fixed",
    inset: 0,
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    padding: 24,
    background:
      "radial-gradient(circle at top, rgba(40, 20, 30, 0.96), rgba(8, 8, 14, 0.98))",
    color: "#F5F5F7",
  },
  card: {
    width: "100%",
    maxWidth: 460,
    background: "rgba(20, 12, 18, 0.85)",
    border: "1px solid rgba(255, 120, 120, 0.25)",
    borderRadius: 16,
    padding: 20,
    boxShadow: "0 12px 48px rgba(0,0,0,0.45)",
  },
  h1: {
    fontSize: 16,
    fontWeight: 600,
    marginBottom: 10,
  },
  message: {
    fontSize: 13,
    lineHeight: 1.5,
    color: "rgba(255, 180, 180, 0.9)",
    marginBottom: 12,
    wordBreak: "break-word",
  },
  stack: {
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
    fontSize: 11,
    lineHeight: 1.45,
    background: "rgba(0,0,0,0.4)",
    border: "1px solid rgba(255,255,255,0.06)",
    borderRadius: 8,
    padding: 10,
    color: "rgba(245,245,247,0.7)",
    maxHeight: 220,
    overflow: "auto",
    marginBottom: 14,
    whiteSpace: "pre-wrap",
  },
  btn: {
    padding: "9px 14px",
    fontSize: 13,
    fontWeight: 500,
    background: "rgba(255,255,255,0.92)",
    color: "#0a0a14",
    border: "none",
    borderRadius: 10,
    cursor: "pointer",
  },
};
