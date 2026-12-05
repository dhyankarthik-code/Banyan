import { useCallback, useState } from "react";
import { isTauri } from "@tauri-apps/api/core";
import { open as openDialog } from "@tauri-apps/plugin-dialog";
import type { ListModels, TestModel } from "../hooks/useProviderProbe";
import { useSpeedTest, type SpeedState } from "../hooks/useSpeedTest";
import { AppConfig, isLlmReady, type LlmConfig } from "../lib/config";
import type { AudioDeviceVM, KeyValidationVM, ProviderErrorCode } from "../lib/meeting";
import { providerSpec } from "../lib/providers";
import AnswerModelSetup from "./AnswerModelSetup";

interface OnboardingProps {
  initial: AppConfig;
  onComplete: (config: AppConfig) => void | Promise<void>;
  onValidateKeys?: (deepgram: string) => Promise<KeyValidationVM | null>;
  onListModels: ListModels;
  onTestModel: TestModel;
  /** Devices enumerated by the sidecar; null while it hasn't replied (e.g.
   * still cold-booting). Null/empty falls back to the manual text field. */
  audioDevices?: AudioDeviceVM[] | null;
}

type StepId = "welcome" | "vault" | "keys" | "answers" | "audio" | "test";

const STEP_ORDER: StepId[] = ["welcome", "vault", "keys", "answers", "audio", "test"];
const STEP_TITLE: Record<StepId, string> = {
  welcome: "Welcome",
  vault: "Vault",
  keys: "Transcript",
  answers: "Answers",
  audio: "Audio",
  test: "Confirm",
};

const BLOCKING_TEST_FAILURES: ReadonlySet<ProviderErrorCode> = new Set([
  "auth",
  "model_not_found",
  "no_credits",
  "bad_settings",
  "bad_request",
]);

/**
 * Editorial onboarding. Left rail = vertical step spine (mono index +
 * label). Right column = a single, generously-spaced brief per step
 * with a serif heading moment. No card-in-card stacking.
 */
export default function Onboarding({
  initial,
  onComplete,
  onValidateKeys,
  onListModels,
  onTestModel,
  audioDevices = null,
}: OnboardingProps) {
  const [step, setStep] = useState<StepId>("welcome");
  const [draft, setDraft] = useState<AppConfig>(initial);
  const { speed, runSpeedTest } = useSpeedTest(onTestModel, draft.llm);
  // ---- Keys-step validation state ----
  const [verifying, setVerifying] = useState(false);
  const [keyCheck, setKeyCheck] = useState<KeyValidationVM | null>(null);
  // Armed after an inconclusive check (sidecar booting/offline): the CTA
  // becomes "Continue anyway" so the user is informed but never blocked.
  const [skipArmed, setSkipArmed] = useState(false);

  const idx = STEP_ORDER.indexOf(step);

  function goTo(target: StepId) {
    setSkipArmed(false);
    setStep(target);
  }

  function advance() {
    if (idx < STEP_ORDER.length - 1) {
      goTo(STEP_ORDER[idx + 1]);
    } else {
      onComplete({ ...draft, onboarded: true });
    }
  }

  const setLlm = useCallback((llm: LlmConfig) => {
    setDraft((d) => ({ ...d, llm }));
    setSkipArmed(false);
  }, []);

  async function next() {
    if (step === "answers" && !skipArmed) {
      const result = await runSpeedTest();
      if (result.ok) advance();
      else if (!BLOCKING_TEST_FAILURES.has(result.code)) setSkipArmed(true);
      return;
    }
    // Keys step: verify against the real APIs before moving on. A rejected
    // key blocks (that's the point); an unverifiable one arms skip instead.
    if (step === "keys" && onValidateKeys && !skipArmed) {
      setVerifying(true);
      let result: KeyValidationVM | null = null;
      try {
        result = await onValidateKeys(draft.deepgramApiKey);
      } catch {
        result = null;
      }
      setVerifying(false);
      setKeyCheck(result);
      if (result?.deepgram === "valid") {
        advance();
      } else if (!result || result.deepgram === "error") {
        setSkipArmed(true); // couldn't verify — inform, don't block
      }
      // invalid/missing: stay; the inline status under each field explains.
      return;
    }
    advance();
  }

  function back() {
    if (idx > 0) goTo(STEP_ORDER[idx - 1]);
  }

  function setDeepgramKey(deepgram: string) {
    setDraft({ ...draft, deepgramApiKey: deepgram });
    setKeyCheck(null);
    setSkipArmed(false);
  }

  const testing = speed.status === "running";
  const continueLabel =
    idx === STEP_ORDER.length - 1
      ? "Begin"
      : step === "keys"
        ? verifying
          ? "Verifying…"
          : skipArmed
            ? "Continue anyway"
            : "Verify & continue"
        : step === "answers"
          ? testing
            ? "Testing…"
            : skipArmed
              ? "Continue anyway"
              : "Test & continue"
          : "Continue";

  return (
    <div style={shell}>
      <div data-tauri-drag-region style={dragStrip} />

      <aside style={rail}>
        <div style={wordmarkBlock}>
          <span style={wordmarkC} className="cf-serif">CF</span>
          <span style={wordmarkDot} />
        </div>
        <ol style={spine}>
          {STEP_ORDER.map((s, i) => {
            const active = i === idx;
            const done = i < idx;
            return (
              <li key={s} style={spineItem}>
                <span style={spineNum(active, done)} className="cf-mono">
                  {String(i + 1).padStart(2, "0")}
                </span>
                <span style={spineLabel(active)} className="cf-mono-caps">
                  {STEP_TITLE[s]}
                </span>
              </li>
            );
          })}
        </ol>
      </aside>

      <main style={main}>
        <p style={eyebrow} className="cf-mono-caps">
          Step {idx + 1} of {STEP_ORDER.length} · {STEP_TITLE[step]}
        </p>

        <div style={body}>
          {step === "welcome" && <WelcomeStep />}
          {step === "vault" && (
            <VaultStep
              value={draft.vaultPath}
              onChange={(v) => setDraft({ ...draft, vaultPath: v })}
            />
          )}
          {step === "keys" && (
            <KeysStep
              deepgram={draft.deepgramApiKey}
              onChange={setDeepgramKey}
              check={keyCheck}
              verifying={verifying}
              skipArmed={skipArmed}
            />
          )}
          {step === "answers" && (
            <AnswersStep
              llm={draft.llm}
              onChange={setLlm}
              listModels={onListModels}
              speed={speed}
              onTestSpeed={() => void runSpeedTest()}
              skipArmed={skipArmed}
            />
          )}
          {step === "audio" && (
            <AudioStep
              value={draft.audioDevice}
              onChange={(v) => setDraft({ ...draft, audioDevice: v })}
              devices={audioDevices}
            />
          )}
          {step === "test" && <TestStep config={draft} />}
        </div>

        <footer style={footer}>
          {idx > 0 ? (
            <button className="cf-btn cf-btn--ghost" onClick={back}>
              ← Back
            </button>
          ) : (
            <span style={{ width: 1 }} />
          )}
          <span style={{ flex: 1 }} />
          <button
            className="cf-btn cf-btn--primary"
            onClick={() => void next()}
            disabled={!isStepComplete(step, draft) || verifying || testing}
          >
            {continueLabel}
          </button>
        </footer>
      </main>
    </div>
  );
}

function isStepComplete(step: StepId, draft: AppConfig): boolean {
  switch (step) {
    case "welcome":
      return true;
    case "vault":
      return Boolean(draft.vaultPath);
    case "keys":
      return Boolean(draft.deepgramApiKey);
    case "answers":
      return isLlmReady(draft.llm);
    case "audio":
      return true;
    case "test":
      return true;
  }
}

// ---------------------------------------------------------------------------
// Steps
// ---------------------------------------------------------------------------

function WelcomeStep() {
  return (
    <div style={stepBlock}>
      <h1 style={hero} className="cf-serif">
        Your vault.
        <br />
        Live on every call.
      </h1>
      <p style={lead}>
        CF Software listens to your meetings and surfaces answers from your own
        notes — invisibly to the people on the other end.
      </p>
      <p style={muted}>
        This setup takes about a minute. Nothing leaves your machine except the
        streaming transcription and answer-generation calls you authorise next.
      </p>
    </div>
  );
}

function VaultStep({
  value,
  onChange,
}: {
  value: string;
  onChange: (v: string) => void;
}) {
  const canUseNativePicker = isTauri();

  async function pick() {
    if (!canUseNativePicker) return;
    try {
      const selected = await openDialog({
        directory: true,
        multiple: false,
        title: "Select your Obsidian vault folder",
      });
      if (typeof selected === "string") onChange(selected);
    } catch (err) {
      console.error("[onboarding] vault picker failed:", err);
    }
  }

  return (
    <div style={stepBlock}>
      <h1 style={heroSmall} className="cf-serif">
        Where do you keep your knowledge?
      </h1>
      <p style={lead}>
        Pick the folder that contains your Obsidian markdown notes. CF Software
        reads it locally — files never leave your disk.
      </p>
      <div style={fieldRow}>
        <input
          className="cf-input"
          value={value}
          placeholder={
            canUseNativePicker ? "No vault selected" : "Paste vault folder path"
          }
          readOnly={canUseNativePicker}
          onChange={(e) => onChange(e.target.value)}
        />
        {canUseNativePicker && (
          <button className="cf-btn cf-btn--ghost" onClick={pick}>
            Browse…
          </button>
        )}
      </div>
    </div>
  );
}

/** Human line for one key's validation verdict; null renders nothing. */
function keyStatusLine(
  state: KeyValidationVM["deepgram"] | undefined,
  code: number | null | undefined,
  service: string,
): { text: string; tone: "good" | "bad" } | null {
  switch (state) {
    case "valid":
      return { text: "Key verified ✓", tone: "good" };
    case "invalid":
      return {
        text: `${service} rejected this key${code ? ` (HTTP ${code})` : ""} — check it and try again.`,
        tone: "bad",
      };
    case "missing":
      return { text: "Enter a key to continue.", tone: "bad" };
    default:
      return null; // "error"/undefined → the shared notice below covers it
  }
}

function KeysStep({
  deepgram,
  onChange,
  check,
  verifying,
  skipArmed,
}: {
  deepgram: string;
  onChange: (deepgram: string) => void;
  check: KeyValidationVM | null;
  verifying: boolean;
  skipArmed: boolean;
}) {
  const dgStatus = keyStatusLine(check?.deepgram, check?.deepgramCode, "Deepgram");

  return (
    <div style={stepBlock}>
      <h1 style={heroSmall} className="cf-serif">
        First, the transcript.
      </h1>
      <p style={lead}>
        Deepgram turns the call audio into text as people speak. Its key is
        the one thing every setup needs.
      </p>

      <label style={label} className="cf-mono-caps">
        Deepgram
      </label>
      <input
        className="cf-input"
        type="password"
        autoComplete="off"
        value={deepgram}
        placeholder="Your Deepgram API key"
        disabled={verifying}
        onChange={(e) => onChange(e.target.value)}
      />
      {dgStatus && <p style={statusText(dgStatus.tone)}>{dgStatus.text}</p>}

      {skipArmed && (
        <p style={statusText("warn")}>
          Couldn't verify the key right now (the assistant backend may still
          be starting). You can continue — it will be checked when your first
          session starts.
        </p>
      )}

      <p style={muted}>
        Stored in your OS keychain — never written to disk in plaintext, never
        shipped to our servers.
      </p>
    </div>
  );
}

function AnswersStep({
  llm,
  onChange,
  listModels,
  speed,
  onTestSpeed,
  skipArmed,
}: {
  llm: LlmConfig;
  onChange: (llm: LlmConfig) => void;
  listModels: ListModels;
  speed: SpeedState;
  onTestSpeed: () => void;
  skipArmed: boolean;
}) {
  return (
    <div style={stepBlock}>
      <h1 style={heroSmall} className="cf-serif">
        Who writes the answers?
      </h1>
      <p style={{ ...lead, marginBottom: "var(--s-4)" }}>
        Use a provider you already have a key for, or a model running on this
        computer. You can change it any time in Settings.
      </p>
      <AnswerModelSetup
        value={llm}
        onChange={onChange}
        listModels={listModels}
        speed={speed}
        onTestSpeed={onTestSpeed}
      />
      {skipArmed && (
        <p style={statusText("warn")}>
          The test didn't finish, so this model is unproven. You can continue
          and change it later in Settings.
        </p>
      )}
    </div>
  );
}

function AudioStep({
  value,
  onChange,
  devices,
}: {
  value: string;
  onChange: (v: string) => void;
  devices: AudioDeviceVM[] | null;
}) {
  // Only loopback-capable devices are meaningful here — the sidecar matches
  // this value against loopback device names (the mic is always captured).
  const loopbacks = (devices ?? []).filter((d) => d.loopback);
  const hasPicker = loopbacks.length > 0;
  // A previously-typed custom name that isn't in the list still shows.
  const valueInList = value === "" || loopbacks.some((d) => d.name === value);

  return (
    <div style={stepBlock}>
      <h1 style={heroSmall} className="cf-serif">
        Which device hears the call?
      </h1>
      <p style={lead}>
        This is the output the call plays through — CF Software listens to it
        to hear the other side. Your microphone is always captured as well.
      </p>
      <label style={label} className="cf-mono-caps">
        Call audio device
      </label>
      {hasPicker ? (
        <select
          className="cf-input"
          value={valueInList ? value : "__custom__"}
          onChange={(e) => {
            if (e.target.value !== "__custom__") onChange(e.target.value);
          }}
        >
          <option value="">Auto-detect (recommended)</option>
          {loopbacks.map((d) => (
            <option key={d.id} value={d.name}>
              {d.name}
            </option>
          ))}
          {!valueInList && <option value="__custom__">{value} (custom)</option>}
        </select>
      ) : (
        <input
          className="cf-input"
          value={value}
          placeholder="auto-detect (recommended)"
          onChange={(e) => onChange(e.target.value)}
        />
      )}
      <p style={muted}>
        {hasPicker
          ? "Auto-detect follows your default speaker — pick a specific device only if you use a virtual cable or multi-output setup."
          : "Devices are still being detected (the assistant backend may be starting) — leave blank for auto-detect, or type a device name. Windows: if capture fails later, enable Stereo Mix under Sound Settings → Recording. macOS: install BlackHole 2ch."}
      </p>
    </div>
  );
}

function TestStep({ config }: { config: AppConfig }) {
  return (
    <div style={stepBlock}>
      <h1 style={heroSmall} className="cf-serif">
        You’re set.
      </h1>
      <p style={lead}>
        On begin, the sidecar will index your vault and start listening.
      </p>
      <dl style={summaryList}>
        <SummaryRow label="Vault" value={config.vaultPath || "—"} mono />
        <SummaryRow
          label="Audio"
          value={config.audioDevice || "auto-detect"}
          mono
        />
        <SummaryRow
          label="Deepgram"
          value={config.deepgramApiKey ? "configured" : "missing"}
        />
        <SummaryRow
          label="Answers"
          value={`${providerSpec(config.llm.provider).label} · ${config.llm.liveModel || "—"}`}
          mono
        />
      </dl>
      <p style={muted}>
        Indexing a 1k-note vault takes about 30s the first time.
      </p>
    </div>
  );
}

function SummaryRow({
  label,
  value,
  mono,
}: {
  label: string;
  value: string;
  mono?: boolean;
}) {
  return (
    <div style={summaryRow}>
      <dt style={summaryLabel} className="cf-mono-caps">
        {label}
      </dt>
      <dd style={mono ? summaryValueMono : summaryValue}>{value}</dd>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const shell: React.CSSProperties = {
  position: "fixed",
  inset: 0,
  display: "grid",
  gridTemplateColumns: "minmax(140px, 180px) 1fr",
  gridTemplateRows: "minmax(0, 1fr)",
  padding: "var(--s-5)",
};

const dragStrip: React.CSSProperties = {
  position: "absolute",
  top: 0,
  left: 0,
  right: 0,
  height: 18,
  zIndex: 50,
};

const rail: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  gap: "var(--s-7)",
  paddingTop: "var(--s-6)",
  paddingRight: "var(--s-5)",
  borderRight: "1px solid var(--line)",
};

const wordmarkBlock: React.CSSProperties = {
  display: "flex",
  alignItems: "baseline",
  gap: 4,
};

const wordmarkC: React.CSSProperties = {
  fontSize: "var(--text-2xl)",
  fontStyle: "italic",
  color: "var(--ink)",
  letterSpacing: "-0.03em",
  lineHeight: 1,
};

const wordmarkDot: React.CSSProperties = {
  width: 5,
  height: 5,
  borderRadius: "50%",
  background: "var(--accent)",
  boxShadow: "0 0 10px var(--accent-glow)",
};

const spine: React.CSSProperties = {
  listStyle: "none",
  padding: 0,
  margin: 0,
  display: "flex",
  flexDirection: "column",
  gap: "var(--s-3)",
};

const spineItem: React.CSSProperties = {
  display: "flex",
  alignItems: "baseline",
  gap: 10,
};

const spineNum = (active: boolean, done: boolean): React.CSSProperties => ({
  fontSize: "var(--text-xs)",
  color: active
    ? "var(--accent)"
    : done
      ? "var(--ink-muted)"
      : "var(--ink-faint)",
  fontVariantNumeric: "tabular-nums",
});

const spineLabel = (active: boolean): React.CSSProperties => ({
  color: active ? "var(--ink)" : "var(--ink-faint)",
});

const main: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  minHeight: 0,
  paddingLeft: "var(--s-6)",
  paddingTop: "var(--s-6)",
};

const eyebrow: React.CSSProperties = {
  color: "var(--ink-faint)",
  marginBottom: "var(--s-5)",
};

const body: React.CSSProperties = {
  flex: 1,
  minHeight: 0,
  overflowY: "auto",
  paddingRight: "var(--s-3)",
  paddingBottom: "var(--s-5)",
};

const stepBlock: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  gap: "var(--s-3)",
};

const hero: React.CSSProperties = {
  fontSize: "var(--text-2xl)",
  fontStyle: "italic",
  fontWeight: 400,
  color: "var(--ink)",
  letterSpacing: "-0.025em",
  lineHeight: 1.05,
  marginBottom: "var(--s-3)",
};

const heroSmall: React.CSSProperties = {
  fontSize: "var(--text-xl)",
  fontStyle: "italic",
  fontWeight: 400,
  color: "var(--ink)",
  letterSpacing: "-0.02em",
  lineHeight: 1.1,
  marginBottom: "var(--s-3)",
};

const lead: React.CSSProperties = {
  fontSize: "var(--text-base)",
  color: "var(--ink-muted)",
  lineHeight: "var(--leading-relaxed)",
};

const statusText = (tone: "good" | "bad" | "warn"): React.CSSProperties => ({
  fontSize: "var(--text-xs)",
  lineHeight: 1.5,
  marginTop: 6,
  maxWidth: 460,
  color:
    tone === "good" ? "var(--good)" : tone === "bad" ? "var(--bad)" : "var(--warn)",
});

const muted: React.CSSProperties = {
  fontSize: "var(--text-xs)",
  color: "var(--ink-faint)",
  lineHeight: 1.5,
  marginTop: "var(--s-3)",
  maxWidth: 460,
};

const label: React.CSSProperties = {
  color: "var(--ink-dim)",
  marginBottom: 6,
  marginTop: "var(--s-3)",
  display: "block",
};

const fieldRow: React.CSSProperties = {
  display: "flex",
  gap: "var(--s-2)",
  alignItems: "center",
  marginTop: "var(--s-3)",
};

const summaryList: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  margin: 0,
  padding: 0,
  marginTop: "var(--s-3)",
};

const summaryRow: React.CSSProperties = {
  display: "grid",
  gridTemplateColumns: "minmax(120px, 1fr) 2fr",
  alignItems: "baseline",
  gap: "var(--s-4)",
  padding: "var(--s-3) 0",
  borderBottom: "1px solid var(--line-soft)",
};

const summaryLabel: React.CSSProperties = {
  color: "var(--ink-dim)",
};

const summaryValue: React.CSSProperties = {
  fontSize: "var(--text-sm)",
  color: "var(--ink-muted)",
};

const summaryValueMono: React.CSSProperties = {
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-sm)",
  color: "var(--ink-muted)",
  letterSpacing: "var(--track-snug)",
  overflow: "hidden",
  textOverflow: "ellipsis",
  whiteSpace: "nowrap",
};

const footer: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: "var(--s-3)",
  paddingTop: "var(--s-5)",
  borderTop: "1px solid var(--line)",
};
