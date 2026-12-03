/* CF Software — in-shell Settings page. Same editorial layout as the design
   prototype (sticky section nav + panel) but wired only to real config and
   handlers — no placeholder toggles for behaviour the backend doesn't have. */

import { useState } from "react";
import { AppConfig } from "../../lib/config";
import type { ShellPage } from "./AppShell";

const SECTIONS = [
  { id: "general", label: "General" },
  { id: "vault", label: "Vault" },
  { id: "keys", label: "API Keys" },
  { id: "audio", label: "Audio" },
  { id: "about", label: "About" },
] as const;

type SectionId = (typeof SECTIONS)[number]["id"];

const LANGUAGE_OPTIONS: { value: string; label: string }[] = [
  { value: "multi", label: "EN + Hindi" },
  { value: "ta", label: "Tamil" },
  { value: "en-US", label: "English" },
];

interface SettingsViewProps {
  config: AppConfig;
  connected: boolean;
  sessionActive: boolean;
  onStart: () => void;
  onStop: () => void;
  onReset: () => void;
  onLanguageChange: (language: string) => void;
  onNavigate: (page: ShellPage) => void;
  lastError: { code: string; message: string } | null;
  onDismissError: () => void;
}

function Field({
  label,
  desc,
  children,
  stack,
}: {
  label: string;
  desc?: string;
  children: React.ReactNode;
  stack?: boolean;
}) {
  return (
    <div className={"cf-field" + (stack ? " cf-field--stack" : "")}>
      <div style={{ minWidth: 0 }}>
        <div className="cf-field__label">{label}</div>
        {desc && <div className="cf-field__desc">{desc}</div>}
      </div>
      <div className="cf-field__control">{children}</div>
    </div>
  );
}

export default function SettingsView({
  config,
  connected,
  sessionActive,
  onStart,
  onStop,
  onReset,
  onLanguageChange,
  onNavigate,
  lastError,
  onDismissError,
}: SettingsViewProps) {
  const [sec, setSec] = useState<SectionId>("general");

  return (
    <div className="cf-set cf-fade">
      <aside className="cf-set__nav">
        {SECTIONS.map((s) => (
          <button
            key={s.id}
            className="cf-set__navitem"
            data-active={sec === s.id}
            onClick={() => setSec(s.id)}
          >
            {s.label}
          </button>
        ))}
      </aside>

      <div className="cf-set__panel">
        {sec === "general" && (
          <div className="cf-set__sec">
            <div className="cf-set__sec-title">General</div>
            <div className="cf-set__sec-desc">
              How CF Software listens during your calls.
            </div>
            <Field
              label="Spoken language"
              desc="Applies on the next session start. “EN + Hindi” auto-detects and code-switches; Tamil uses a dedicated stream."
            >
              <div className="cf-seg" role="group" aria-label="Spoken language">
                {LANGUAGE_OPTIONS.map((opt) => (
                  <button
                    key={opt.value}
                    className="cf-seg__btn"
                    data-active={(config.language || "multi") === opt.value}
                    onClick={() => onLanguageChange(opt.value)}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </Field>
            <Field label="Capture source" desc="Both sides of the call are captured and mixed so questions from either party get transcribed.">
              <span className="cf-set__value">Call audio + microphone</span>
            </Field>
          </div>
        )}

        {sec === "vault" && (
          <div className="cf-set__sec">
            <div className="cf-set__sec-title">Vault</div>
            <div className="cf-set__sec-desc">
              The local folder CF Software reads from. Notes are indexed on your
              machine; during a session, only question-relevant excerpts go to
              the answer model.
            </div>
            <Field label="Vault folder" stack>
              <input
                className="cf-input"
                value={config.vaultPath || "No vault selected"}
                readOnly
                style={{ fontFamily: "var(--font-mono)", fontSize: "var(--text-sm)" }}
              />
            </Field>
            <Field label="Browse notes" desc="Open the Vault page to see every indexed note.">
              <button className="cf-btn cf-btn--ghost" onClick={() => onNavigate("vault")}>
                Open Vault
              </button>
            </Field>
          </div>
        )}

        {sec === "keys" && (
          <div className="cf-set__sec">
            <div className="cf-set__sec-title">API Keys</div>
            <div className="cf-set__sec-desc">
              Stored in the OS keychain — never written to disk in plaintext,
              never sent to our servers. Re-run onboarding to change them.
            </div>
            <Field label="Deepgram" desc="Streaming speech-to-text.">
              <span className="cf-set__value">
                {config.deepgramApiKey ? "configured" : "not set"}
              </span>
              <span className="cf-dot" data-s={config.deepgramApiKey ? "good" : "warn"} />
            </Field>
            <Field label="OpenAI" desc="Answer generation — GPT-4.1 nano live, mini for summaries.">
              <span className="cf-set__value">
                {config.openaiApiKey ? "configured" : "not set"}
              </span>
              <span className="cf-dot" data-s={config.openaiApiKey ? "good" : "warn"} />
            </Field>
          </div>
        )}

        {sec === "audio" && (
          <div className="cf-set__sec">
            <div className="cf-set__sec-title">Audio</div>
            <div className="cf-set__sec-desc">
              CF Software captures the system loopback over WASAPI so it hears
              both sides of the call.
            </div>
            <Field label="Capture device" desc="Leave on auto-detect unless you use a virtual cable or multi-output setup.">
              <span className="cf-set__value">{config.audioDevice || "Auto-detect loopback"}</span>
            </Field>
          </div>
        )}

        {sec === "about" && (
          <div className="cf-set__sec">
            <div className="cf-set__sec-title">About</div>
            <div className="cf-set__sec-desc">
              CF Software — your vault, live on every call.
            </div>
            <Field label="Sidecar">
              <span className="cf-set__value">{connected ? "Online" : "Offline"}</span>
              <span className="cf-dot" data-s={connected ? "good" : "bad"} />
            </Field>
            <Field label="Session">
              <span className="cf-set__value">{sessionActive ? "Recording" : "Idle"}</span>
            </Field>
            <Field label="History" desc="Every past session, with transcript and answers.">
              <button className="cf-btn cf-btn--ghost" onClick={() => onNavigate("meetings")}>
                Open Meetings
              </button>
            </Field>

            {lastError && (
              <div className="cf-shell-error">
                <span className="cf-shell-error__text">{lastError.message}</span>
                <button
                  className="cf-btn cf-btn--ghost"
                  style={{ padding: "0 8px", flexShrink: 0 }}
                  onClick={onDismissError}
                  aria-label="Dismiss error"
                >
                  ✕
                </button>
              </div>
            )}

            <div style={{ display: "flex", gap: "var(--s-3)", marginTop: "var(--s-6)", flexWrap: "wrap" }}>
              {sessionActive ? (
                <button className="cf-btn cf-btn--ghost" onClick={onStop}>
                  Stop session
                </button>
              ) : (
                <button className="cf-btn cf-btn--primary" onClick={onStart} disabled={!connected}>
                  {connected ? "Start session" : "Waiting for sidecar…"}
                </button>
              )}
              <button className="cf-btn cf-btn--danger" onClick={onReset}>
                Reset configuration
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
