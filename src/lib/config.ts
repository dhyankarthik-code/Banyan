/**
 * CF Software config persistence.
 *
 * Two surfaces, mirroring the Rust side:
 *   - Non-secret config (vault path, audio device, onboarded flag) is
 *     stored as JSON in `app_config_dir/config.json`. Read/written via
 *     the Tauri commands `load_config` / `save_config`.
 *   - Secrets (API keys) live in the OS keystore via the Tauri
 *     commands `set_secret` / `get_secret` / `delete_secret`. Never
 *     written to localStorage or to disk by us.
 *
 * Old localStorage state (`cf-software:config:v1`) is migrated once on
 * first read after upgrade — keys lift into the keystore, the rest
 * goes into the JSON file, and the localStorage entry is cleared.
 */

import { invoke, isTauri } from "@tauri-apps/api/core";

const LEGACY_STORAGE_KEY = "cf-software:config:v1";
const SECRET_DEEPGRAM = "deepgram_api_key";
const SECRET_OPENAI = "openai_api_key";
// Legacy Groq-era slot (pre-2026-07-14) — only referenced for cleanup.
const SECRET_GROQ = "groq_api_key";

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

export interface AppConfig {
  vaultPath: string;
  audioDevice: string;
  language: string;
  deepgramApiKey: string;
  openaiApiKey: string;
  onboarded: boolean;
}

interface PersistedConfig {
  vault_path: string;
  audio_device: string;
  language: string;
  onboarded: boolean;
}

export const EMPTY_CONFIG: AppConfig = {
  vaultPath: "",
  audioDevice: "",
  language: DEFAULT_LANGUAGE,
  deepgramApiKey: "",
  openaiApiKey: "",
  onboarded: false,
};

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
  const openaiApiKey =
    (await invoke<string | null>("get_secret", { name: SECRET_OPENAI }).catch(
      () => null,
    )) ?? "";

  if (!persisted) {
    return { ...EMPTY_CONFIG, deepgramApiKey, openaiApiKey };
  }
  return {
    vaultPath: persisted.vault_path,
    audioDevice: persisted.audio_device,
    language: persisted.language || DEFAULT_LANGUAGE,
    onboarded: persisted.onboarded,
    deepgramApiKey,
    openaiApiKey,
  };
}

export async function saveConfig(config: AppConfig): Promise<void> {
  if (!isTauri()) return;

  const persisted: PersistedConfig = {
    vault_path: config.vaultPath,
    audio_device: config.audioDevice,
    language: config.language || DEFAULT_LANGUAGE,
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

  if (config.openaiApiKey) {
    await invoke("set_secret", {
      name: SECRET_OPENAI,
      value: config.openaiApiKey,
    });
  } else {
    await invoke("delete_secret", { name: SECRET_OPENAI }).catch(() => {});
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
  await invoke("delete_secret", { name: SECRET_OPENAI }).catch(() => {});
  // Legacy Groq-era entry — clear it too so a wipe really wipes everything.
  await invoke("delete_secret", { name: SECRET_GROQ }).catch(() => {});
}

export function isConfigComplete(config: AppConfig): boolean {
  return Boolean(
    config.vaultPath &&
      config.deepgramApiKey &&
      config.openaiApiKey &&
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
    const migrated: AppConfig = { ...EMPTY_CONFIG, ...parsed };
    await saveConfig(migrated);
    window.localStorage.removeItem(LEGACY_STORAGE_KEY);
  } catch {
    // Bad JSON — drop it rather than fail the whole load.
    window.localStorage.removeItem(LEGACY_STORAGE_KEY);
  }
}
