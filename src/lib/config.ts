/**
 * CF Software config persistence.
 *
 * Old localStorage state (`cf-software:config:v1`) is migrated once on
 * first read after upgrade — keys lift into the keystore, the rest
 * goes into the JSON file, and the localStorage entry is cleared.
 */

import { invoke, isTauri } from "@tauri-apps/api/core";

import {
  PROVIDERS,
  isProviderId,
  providerSpec,
  secretName,
  type ProviderId,
} from "./providers";

const LEGACY_STORAGE_KEY = "cf-software:config:v1";
const SECRET_DEEPGRAM = "deepgram_api_key";

/**
 * Configs saved before the model picker always answered with OpenAI's
 * gpt-4.1-nano (retired 2026-10-23) and summarised with gpt-4.1-mini (shut
 * down 2027-01-14). gpt-6-luna is OpenAI's named successor.
 */
const PRE_PICKER_MODEL = "gpt-6-luna";

/**
 * Sentinel `audioDevice` value meaning "capture the default microphone".
 * The Python sidecar (audio.py MIC_SENTINEL) resolves this to the system
 * default mic rather than the speaker loopback. Used by the Settings
 * capture-source toggle for testing the pipeline with your own voice.
 * An empty string means "auto-detect loopback" (the production default).
 */
export const MIC_DEVICE_SENTINEL = "__cf_microphone__";

export function isMicrophoneSource(audioDevice: string): boolean {
  return audioDevice === MIC_DEVICE_SENTINEL;
}

/**
 * STT language sent to Deepgram. "multi" = Nova-3 multilingual code-switching
 * (English + Hindi auto-detect), "ta" = Tamil, "en-US" = English only.
 */
export const DEFAULT_LANGUAGE = "multi";

export interface LlmConfig {
  provider: ProviderId;
  baseUrl: string;
  apiKey: string;
  liveModel: string;
  summaryModel: string;
}

export interface AppConfig {
  vaultPath: string;
  audioDevice: string;
  language: string;
  deepgramApiKey: string;
  llm: LlmConfig;
  onboarded: boolean;
}

interface PersistedConfig {
  vault_path: string;
  audio_device: string;
  language: string;
  llm_provider?: string;
  llm_base_url?: string;
  llm_live_model?: string;
  llm_summary_model?: string;
  onboarded: boolean;
}

export const EMPTY_LLM: LlmConfig = {
  provider: "openai",
  baseUrl: "",
  apiKey: "",
  liveModel: "",
  summaryModel: "",
};

export const EMPTY_CONFIG: AppConfig = {
  vaultPath: "",
  audioDevice: "",
  language: DEFAULT_LANGUAGE,
  deepgramApiKey: "",
  llm: EMPTY_LLM,
  onboarded: false,
};

export function effectiveBaseUrl(llm: LlmConfig): string {
  return llm.baseUrl.trim() || providerSpec(llm.provider).defaultBaseUrl;
}

export function canReachProvider(llm: LlmConfig): boolean {
  const kind = providerSpec(llm.provider).kind;
  if (kind === "cloud") return Boolean(llm.apiKey.trim());
  return /^https?:\/\/\S+/.test(effectiveBaseUrl(llm));
}

export function isLlmReady(llm: LlmConfig): boolean {
  return canReachProvider(llm) && Boolean(llm.liveModel.trim());
}

export function llmWireFields(llm: LlmConfig) {
  return {
    provider: llm.provider,
    base_url: providerSpec(llm.provider).kind === "cloud" ? "" : llm.baseUrl.trim(),
    api_key: llm.apiKey.trim(),
    live_model: llm.liveModel.trim(),
    summary_model: llm.summaryModel.trim(),
  };
}

export async function loadProviderKey(provider: ProviderId): Promise<string> {
  if (!isTauri()) return "";
  return (
    (await invoke<string | null>("get_secret", { name: secretName(provider) }).catch(
      () => null,
    )) ?? ""
  );
}

function llmFromPersisted(persisted: PersistedConfig | null): Omit<LlmConfig, "apiKey"> {
  const provider = persisted?.llm_provider ?? "";
  if (isProviderId(provider)) {
    return {
      provider,
      baseUrl: persisted?.llm_base_url ?? "",
      liveModel: persisted?.llm_live_model ?? "",
      summaryModel: persisted?.llm_summary_model ?? "",
    };
  }
  const model = persisted?.onboarded ? PRE_PICKER_MODEL : "";
  return { ...EMPTY_LLM, liveModel: model, summaryModel: model };
}

/**
 * Pull config + secrets from their respective stores. On first run
 * after upgrading from the localStorage MVP, migrates any legacy data.
 */
export async function loadConfig(): Promise<AppConfig> {
  if (!isTauri()) return EMPTY_CONFIG;

  await migrateLegacyIfNeeded();

  const persisted = await invoke<PersistedConfig | null>("load_config").catch(
    () => null,
  );
  const deepgramApiKey =
    (await invoke<string | null>("get_secret", { name: SECRET_DEEPGRAM }).catch(
      () => null,
    )) ?? "";
  const llmBase = llmFromPersisted(persisted);
  const llm: LlmConfig = {
    ...llmBase,
    apiKey: await loadProviderKey(llmBase.provider),
  };

  if (!persisted) {
    return { ...EMPTY_CONFIG, deepgramApiKey, llm };
  }
  return {
    vaultPath: persisted.vault_path,
    audioDevice: persisted.audio_device,
    language: persisted.language || DEFAULT_LANGUAGE,
    onboarded: persisted.onboarded,
    deepgramApiKey,
    llm,
  };
}

export async function saveConfig(config: AppConfig): Promise<void> {
  if (!isTauri()) return;

  const persisted: PersistedConfig = {
    vault_path: config.vaultPath,
    audio_device: config.audioDevice,
    language: config.language || DEFAULT_LANGUAGE,
    llm_provider: config.llm.provider,
    llm_base_url: config.llm.baseUrl.trim(),
    llm_live_model: config.llm.liveModel.trim(),
    llm_summary_model: config.llm.summaryModel.trim(),
    onboarded: config.onboarded,
  };
  await invoke("save_config", { config: persisted });

  if (config.deepgramApiKey) {
    await invoke("set_secret", {
      name: SECRET_DEEPGRAM,
      value: config.deepgramApiKey,
    });
  } else {
    await invoke("delete_secret", { name: SECRET_DEEPGRAM }).catch(() => {});
  }

  const llmSecret = secretName(config.llm.provider);
  const llmKey = config.llm.apiKey.trim();
  if (llmKey) {
    await invoke("set_secret", { name: llmSecret, value: llmKey });
  } else {
    await invoke("delete_secret", { name: llmSecret }).catch(() => {});
  }
}

export async function clearConfig(): Promise<void> {
  if (!isTauri()) return;

  await invoke("save_config", {
    config: {
      vault_path: "",
      audio_device: "",
      language: DEFAULT_LANGUAGE,
      onboarded: false,
    },
  }).catch(() => {});
  await invoke("delete_secret", { name: SECRET_DEEPGRAM }).catch(() => {});
  await Promise.all(
    PROVIDERS.map((p) =>
      invoke("delete_secret", { name: secretName(p.id) }).catch(() => {}),
    ),
  );
}

export function isConfigComplete(config: AppConfig): boolean {
  return Boolean(
    config.vaultPath &&
      config.deepgramApiKey &&
      isLlmReady(config.llm) &&
      config.onboarded,
  );
}

/**
 * One-shot migration from the MVP localStorage shape. Idempotent: if
 * there's nothing in localStorage we no-op. After successful migration
 * the legacy entry is removed so we never re-run.
 */
async function migrateLegacyIfNeeded(): Promise<void> {
  if (!isTauri()) return;
  if (typeof window === "undefined" || !window.localStorage) return;
  const raw = window.localStorage.getItem(LEGACY_STORAGE_KEY);
  if (!raw) return;
  try {
    const parsed = JSON.parse(raw) as Partial<AppConfig>;
    const migrated: AppConfig = { ...EMPTY_CONFIG, ...parsed, llm: EMPTY_LLM };
    await saveConfig(migrated);
    window.localStorage.removeItem(LEGACY_STORAGE_KEY);
  } catch {
    // Bad JSON — drop it rather than fail the whole load.
    window.localStorage.removeItem(LEGACY_STORAGE_KEY);
  }
}
