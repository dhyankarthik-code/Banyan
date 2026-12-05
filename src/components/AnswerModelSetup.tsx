import { useEffect, useRef, useState } from "react";

import type { ListModels } from "../hooks/useProviderProbe";
import type { SpeedState } from "../hooks/useSpeedTest";
import {
  canReachProvider,
  effectiveBaseUrl,
  isLlmReady,
  loadProviderKey,
  type LlmConfig,
} from "../lib/config";
import type { ModelsResult } from "../lib/meeting";
import { openExternal } from "../lib/openExternal";
import { PROVIDERS, providerSpec, type ProviderId, type ProviderSpec } from "../lib/providers";
import ModelCombobox from "./ModelCombobox";
import { Icon } from "./shell/icons";

const LIST_DEBOUNCE_MS = 500;
const FAST_FIRST_WORD_MS = 700;
const USABLE_FIRST_WORD_MS = 1500;

type Tone = "neutral" | "busy" | "good" | "warn" | "bad";

const ARROW_STEP: Partial<Record<string, number>> = {
  ArrowRight: 1,
  ArrowDown: 1,
  ArrowLeft: -1,
  ArrowUp: -1,
};

type ListState =
  | { status: "idle" }
  | { status: "loading"; for: string }
  | { status: "done"; for: string; result: ModelsResult };

function reachKeyOf(llm: LlmConfig): string | null {
  return canReachProvider(llm)
    ? [llm.provider, effectiveBaseUrl(llm), llm.apiKey.trim()].join("\n")
    : null;
}

interface AnswerModelSetupProps {
  value: LlmConfig;
  onChange: (next: LlmConfig) => void;
  listModels: ListModels;
  speed: SpeedState;
  onTestSpeed: () => void;
  saved?: LlmConfig;
}

export default function AnswerModelSetup({
  value,
  onChange,
  listModels,
  speed,
  onTestSpeed,
  saved,
}: AnswerModelSetupProps) {
  const spec = providerSpec(value.provider);
  const valueRef = useRef(value);
  valueRef.current = value;
  const drafts = useRef(new Map<ProviderId, LlmConfig>());
  drafts.current.set(value.provider, value);

  const [list, setList] = useState<ListState>({ status: "idle" });
  const [refreshes, setRefreshes] = useState(0);
  const [summaryOpen, setSummaryOpen] = useState(
    Boolean(value.summaryModel.trim() && value.summaryModel.trim() !== value.liveModel.trim()),
  );

  const reachKey = reachKeyOf(value);
  const current: ListState =
    list.status !== "idle" && list.for === reachKey
      ? list
      : reachKey
        ? { status: "loading", for: reachKey }
        : { status: "idle" };

  useEffect(() => {
    if (!reachKey) {
      setList({ status: "idle" });
      return;
    }
    setList({ status: "loading", for: reachKey });
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      const result = await listModels(valueRef.current);
      if (!cancelled) setList({ status: "done", for: reachKey, result });
    }, LIST_DEBOUNCE_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [reachKey, refreshes, listModels]);

  useEffect(() => {
    if (list.status !== "done" || !list.result.ok) return;
    if (list.for !== reachKeyOf(valueRef.current)) return;
    if (valueRef.current.liveModel.trim()) return;
    const pick = list.result.recommendedLive ?? list.result.models[0]?.id;
    if (pick) onChange({ ...valueRef.current, liveModel: pick });
  }, [list, onChange]);

  async function selectProvider(id: ProviderId) {
    if (id === value.provider) return;
    const remembered = drafts.current.get(id) ?? (saved?.provider === id ? saved : undefined);
    if (remembered) {
      onChange(remembered);
      return;
    }
    onChange({ provider: id, baseUrl: "", apiKey: "", liveModel: "", summaryModel: "" });
    setSummaryOpen(false);
    const storedKey = await loadProviderKey(id);
    const current = valueRef.current;
    if (storedKey && current.provider === id && !current.apiKey) {
      onChange({ ...current, apiKey: storedKey });
    }
  }

  const listed = current.status === "done" && current.result.ok ? current.result : null;
  const models = listed?.models ?? [];
  const connection = connectionStatus(spec, value, current);

  return (
    <div className="cf-llm">
      <div className="cf-llm__group">
        <span className="cf-llm__label cf-mono-caps" id="cf-llm-provider-label">
          Provider
        </span>
        <ProviderPicker selected={value.provider} onSelect={(id) => void selectProvider(id)} />
        <div className="cf-llm__about">
          <span className="cf-llm__about-text">{privacyLine(spec, value)}</span>
          {spec.helpUrl && (
            <button
              type="button"
              className="cf-llm__ext"
              onClick={() =>
                void openExternal(spec.helpUrl).catch((err) =>
                  console.error("[llm] open help link failed:", err),
                )
              }
            >
              {spec.helpLabel}
              <Icon.external aria-hidden />
            </button>
          )}
        </div>
      </div>

      <div className="cf-llm__group">
        {spec.kind !== "cloud" && (
          <>
            <label className="cf-llm__label cf-mono-caps" htmlFor="cf-llm-address">
              Server address
            </label>
            <input
              id="cf-llm-address"
              className="cf-input"
              value={value.baseUrl}
              placeholder={spec.defaultBaseUrl || "https://your-server/v1"}
              spellCheck={false}
              onChange={(e) => onChange({ ...value, baseUrl: e.target.value })}
            />
          </>
        )}
        {spec.kind !== "local" && (
          <>
            <label className="cf-llm__label cf-mono-caps" htmlFor="cf-llm-key">
              {spec.kind === "custom" ? "API key · optional" : `${spec.label} API key`}
            </label>
            <input
              id="cf-llm-key"
              className="cf-input"
              type="password"
              autoComplete="off"
              value={value.apiKey}
              placeholder={spec.keyPlaceholder}
              onChange={(e) => onChange({ ...value, apiKey: e.target.value })}
            />
          </>
        )}
        <div className="cf-llm__label-row">
          <Status tone={connection.tone}>{connection.text}</Status>
          {current.status === "done" && (
            <button type="button" className="cf-btn cf-btn--link" onClick={() => setRefreshes((n) => n + 1)}>
              Refresh
            </button>
          )}
        </div>
      </div>

      <div className="cf-llm__group">
        <span className="cf-llm__label cf-mono-caps">Live answer model</span>
        <ModelCombobox
          ariaLabel="Live answer model"
          value={value.liveModel}
          onChange={(liveModel) => onChange({ ...value, liveModel })}
          models={models}
          recommended={listed?.recommendedLive ?? null}
          placeholder={models.length ? "Search models" : "Type the model name"}
        />
        {summaryOpen ? (
          <>
            <span className="cf-llm__label cf-mono-caps">Summary model</span>
            <ModelCombobox
              ariaLabel="Summary model"
              value={value.summaryModel}
              onChange={(summaryModel) => onChange({ ...value, summaryModel })}
              models={models}
              recommended={listed?.recommendedSummary ?? null}
              placeholder="Same as live model"
              emptyOption="Same as live model"
            />
          </>
        ) : (
          <div className="cf-llm__inline">
            <span>The post-call summary uses the same model.</span>
            <button type="button" className="cf-btn cf-btn--link" onClick={() => setSummaryOpen(true)}>
              Use a different one
            </button>
          </div>
        )}
      </div>

      <div className="cf-llm__speed">
        <button
          type="button"
          className="cf-btn cf-btn--ghost"
          disabled={!isLlmReady(value) || speed.status === "running"}
          onClick={onTestSpeed}
        >
          {speed.status === "running" ? "Testing…" : "Test speed"}
        </button>
        <SpeedLine speed={speed} model={value.liveModel.trim()} ready={isLlmReady(value)} />
      </div>
    </div>
  );
}

function ProviderPicker({
  selected,
  onSelect,
}: {
  selected: ProviderId;
  onSelect: (id: ProviderId) => void;
}) {
  const groups = [
    PROVIDERS.filter((p) => p.kind === "cloud"),
    PROVIDERS.filter((p) => p.kind !== "cloud"),
  ];

  function onKeyDown(e: React.KeyboardEvent<HTMLDivElement>) {
    const step = ARROW_STEP[e.key];
    if (!step) return;
    e.preventDefault();
    const i = PROVIDERS.findIndex((p) => p.id === selected);
    const next = PROVIDERS[(i + step + PROVIDERS.length) % PROVIDERS.length];
    onSelect(next.id);
    e.currentTarget.querySelector<HTMLButtonElement>(`[data-provider="${next.id}"]`)?.focus();
  }

  return (
    <div className="cf-llm__providers" role="radiogroup" aria-labelledby="cf-llm-provider-label" onKeyDown={onKeyDown}>
      {groups.map((group) => (
        <div className="cf-llm__provider-row" key={group[0].kind}>
          {group.map((p) => (
            <button
              key={p.id}
              type="button"
              role="radio"
              data-provider={p.id}
              className="cf-llm__provider"
              aria-checked={p.id === selected}
              tabIndex={p.id === selected ? 0 : -1}
              onClick={() => onSelect(p.id)}
            >
              {p.label}
            </button>
          ))}
        </div>
      ))}
    </div>
  );
}

function Status({ tone, children }: { tone: Tone; children: React.ReactNode }) {
  const dot = tone === "neutral" ? null : tone === "busy" ? "neutral" : tone;
  return (
    <p className="cf-llm__status" data-tone={tone} role="status" aria-live="polite">
      {dot && <span className="cf-dot" data-s={dot} aria-hidden />}
      <span>{children}</span>
    </p>
  );
}

function SpeedLine({ speed, model, ready }: { speed: SpeedState; model: string; ready: boolean }) {
  if (speed.status === "running") {
    return <Status tone="busy">Asking {model} a short question…</Status>;
  }
  if (speed.status === "idle") {
    return (
      <Status tone="neutral">
        {ready
          ? "Times how long the model takes to start an answer."
          : "Choose a model, then test how fast it starts answering."}
      </Status>
    );
  }
  const { result } = speed;
  if (!result.ok) {
    return <Status tone={failureTone(result.code)}>{result.message}</Status>;
  }
  const ms = Math.round(result.ttftMs);
  const verdict =
    ms <= FAST_FIRST_WORD_MS
      ? { tone: "good" as const, text: "Fast enough for live answers." }
      : ms <= USABLE_FIRST_WORD_MS
        ? { tone: "warn" as const, text: "Usable. Answers will start a beat after the question." }
        : { tone: "bad" as const, text: "Slow for live calls. A smaller model will keep up better." };
  return (
    <Status tone={verdict.tone}>
      <span className="cf-llm__num">{ms.toLocaleString()} ms</span> to the first word. {verdict.text}
    </Status>
  );
}

function failureTone(code: string): Tone {
  return code === "offline" || code === "timeout" || code === "rate_limited" || code === "provider_error"
    ? "warn"
    : "bad";
}

function connectionStatus(
  spec: ProviderSpec,
  value: LlmConfig,
  list: ListState,
): { tone: Tone; text: string } {
  if (list.status === "idle") {
    return {
      tone: "neutral",
      text:
        spec.kind === "cloud"
          ? "Paste your key to see the models it can use."
          : "Enter the server address to see its models.",
    };
  }
  if (list.status === "loading") {
    return {
      tone: "busy",
      text: spec.kind === "cloud" ? "Checking your key…" : `Looking for ${spec.label} at ${hostOf(effectiveBaseUrl(value))}…`,
    };
  }
  const { result } = list;
  if (!result.ok) return { tone: failureTone(result.code), text: result.message };
  const n = result.models.length;
  if (n === 0) {
    return spec.kind === "cloud"
      ? { tone: "warn", text: "The key works, but it has no chat models. Type a model name instead." }
      : { tone: "warn", text: `Connected, but no models are installed. Add one in ${spec.label}, then refresh.` };
  }
  const count = `${n} model${n === 1 ? "" : "s"}`;
  return spec.kind === "cloud"
    ? { tone: "good", text: `Key works. ${count} available.` }
    : { tone: "good", text: `Connected. ${count} available.` };
}

function privacyLine(spec: ProviderSpec, value: LlmConfig): string {
  if (spec.kind === "cloud") {
    return `${spec.blurb}. Each question and the note excerpts that answer it go to ${spec.recipient}.`;
  }
  const address = effectiveBaseUrl(value);
  if (spec.kind === "local" && isLoopback(address)) {
    return "Runs on this computer. Questions and notes never leave it.";
  }
  return address
    ? `Each question and the note excerpts that answer it go to ${hostOf(address)}.`
    : "Any server that speaks the OpenAI chat format: vLLM, llama.cpp, LiteLLM, a company gateway.";
}

function hostOf(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

function isLoopback(url: string): boolean {
  try {
    const host = new URL(url).hostname;
    return host === "localhost" || host === "127.0.0.1" || host === "[::1]" || host === "::1";
  } catch {
    return false;
  }
}
