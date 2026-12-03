/* CF Software — Vault browser. Makes the "answers from your notes" claim
   tangible: what's indexed, searchable. Both the folder tree (`vault_tree`)
   and the index stats (`vault_stats`) are served by the sidecar — the webview
   never touches the filesystem (Tauri fs is default-deny, and the sidecar's
   walk applies the same junk-dir pruning the index does). */

import { useMemo, useState } from "react";
import { Icon } from "./icons";
import {
  fmtIndexedAt,
  type VaultStatsVM,
  type VaultTreeVM,
} from "../../lib/meeting";

interface VaultViewProps {
  vaultPath: string;
  /** Authoritative index stats from the sidecar; null until it replies. */
  stats: VaultStatsVM | null;
  /** Folder/notes tree from the sidecar; null until it replies. */
  tree: VaultTreeVM | null;
  onReindex: () => void;
  reindexing: boolean;
}

export default function VaultView({
  vaultPath,
  stats,
  tree,
  onReindex,
  reindexing,
}: VaultViewProps) {
  const [q, setQ] = useState("");

  // Tree states: null = still loading; ok=false = walk failed / no vault.
  const folders = tree?.ok ? tree.folders : null;
  const loadError = tree !== null && !tree.ok;

  const fileCount = useMemo(
    () => (folders ?? []).reduce((s, f) => s + f.notes.length, 0),
    [folders],
  );

  // Status line: prefer authoritative index stats from the sidecar; fall back
  // to the tree walk's count while they load or if the vault isn't indexed yet.
  const indexedLine = useMemo(() => {
    if (stats?.indexed) {
      const parts = [`${stats.notes.toLocaleString()} notes indexed`];
      if (stats.chunks != null) parts.push(`${stats.chunks.toLocaleString()} chunks`);
      if (stats.indexedAt) parts.push(`updated ${fmtIndexedAt(stats.indexedAt)}`);
      return parts.join(" · ");
    }
    if (stats && !stats.indexed) {
      return folders
        ? `${fileCount.toLocaleString()} notes on disk · not indexed yet`
        : "Not indexed yet";
    }
    if (folders) return `${fileCount.toLocaleString()} notes`;
    return loadError ? "Vault contents unavailable" : "Reading vault…";
  }, [stats, folders, fileCount, loadError]);

  const view = useMemo(() => {
    if (!folders) return [];
    const needle = q.trim().toLowerCase();
    return folders
      .map((f) => ({
        ...f,
        notes: needle
          ? f.notes.filter((n) => n.toLowerCase().includes(needle))
          : f.notes,
      }))
      .filter((f) => f.notes.length > 0);
  }, [folders, q]);

  return (
    <div className="cf-page cf-fade">
      <div className="cf-page__head">
        <span className="cf-page__eyebrow">Knowledge base</span>
        <h1 className="cf-page__title">Vault</h1>
        <p className="cf-page__sub">
          The notes CF Software reads from when it answers. Indexing happens
          entirely on your machine — during a live session, only the few note
          excerpts relevant to a question are sent to the answer model.
        </p>
      </div>

      {/* status bar */}
      <div className="cf-vault__bar">
        <Icon.vault style={{ width: 20, height: 20, color: "var(--ink-muted)", flexShrink: 0 }} />
        <div style={{ minWidth: 0, flex: 1 }}>
          <div className="cf-vault__path">{vaultPath || "No vault selected"}</div>
          <div className="cf-vault__indexed" style={{ marginTop: 4 }}>
            {indexedLine}
          </div>
        </div>
        <button
          className="cf-btn cf-btn--ghost"
          onClick={onReindex}
          disabled={reindexing || !vaultPath}
          style={{ display: "inline-flex", alignItems: "center", gap: 7, flexShrink: 0 }}
        >
          <Icon.refresh
            style={{ width: 14, height: 14, animation: reindexing ? "cf-spin 0.9s linear infinite" : "none" }}
          />
          {reindexing ? "Scheduled…" : "Re-index"}
        </button>
      </div>

      <div className="cf-search" style={{ marginBottom: "var(--s-3)" }}>
        <Icon.search style={{ width: 16, height: 16 }} />
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search notes…" />
      </div>

      {loadError ? (
        <div className="cf-empty">
          <Icon.folder className="cf-empty__icon" />
          <div className="cf-empty__title">Notes browser unavailable</div>
          <div className="cf-empty__sub">
            {vaultPath
              ? "Couldn't read the vault folder. Check that it still exists at the path above."
              : "Set a vault folder in Settings to browse your notes."}
          </div>
        </div>
      ) : !folders ? (
        <div className="cf-empty">
          <span style={loadDot} />
          <div className="cf-empty__sub" style={{ marginTop: "var(--s-3)" }}>Reading vault…</div>
        </div>
      ) : view.length === 0 ? (
        <div className="cf-empty">
          <Icon.folder className="cf-empty__icon" />
          <div className="cf-empty__title">{q.trim() ? "No notes match" : "No notes found"}</div>
          <div className="cf-empty__sub">{q.trim() ? "Try a different search." : "This vault has no markdown notes yet."}</div>
        </div>
      ) : (
        view.map((f) => (
          <div key={f.name} className="cf-folder">
            <div className="cf-folder__label">
              <Icon.folder /> {f.name} <span style={{ color: "var(--ink-faint)" }}>· {f.notes.length}</span>
            </div>
            {f.notes.map((n) => (
              <div key={n} className="cf-note">
                <Icon.doc />
                <span className="cf-note__name">{n.replace(/\.md$/i, "")}</span>
                <span />
              </div>
            ))}
          </div>
        ))
      )}
    </div>
  );
}

const loadDot: React.CSSProperties = {
  display: "inline-block",
  width: 8,
  height: 8,
  borderRadius: "50%",
  background: "var(--accent)",
  boxShadow: "0 0 12px var(--accent-glow)",
  animation: "cf-blink 1.2s ease-in-out infinite",
};
