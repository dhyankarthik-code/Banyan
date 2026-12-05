import { useCallback, useEffect, useState } from "react";
import {
  AppConfig,
  EMPTY_CONFIG,
  clearConfig,
  loadConfig,
  saveConfig,
} from "../lib/config";

interface UseConfigReturn {
  config: AppConfig;
  setConfig: (next: AppConfig) => Promise<void>;
  patchConfig: (patch: Partial<AppConfig>) => Promise<void>;
  resetConfig: () => Promise<void>;
  ready: boolean;
}

export function useConfig(): UseConfigReturn {
  const [config, setConfigState] = useState<AppConfig>(EMPTY_CONFIG);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    loadConfig()
      .then((loaded) => {
        if (cancelled) return;
        setConfigState(loaded);
      })
      .catch((err) => {
        // Surface the failure but still let the UI render with empty
        // config so the user can re-onboard.
        console.error("[config] loadConfig failed:", err);
      })
      .finally(() => {
        if (!cancelled) setReady(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const setConfig = useCallback(async (next: AppConfig) => {
    setConfigState(next);
    await saveConfig(next);
  }, []);

  const patchConfig = useCallback(async (patch: Partial<AppConfig>) => {
    let next: AppConfig | null = null;
    setConfigState((prev) => {
      next = { ...prev, ...patch };
      return next!;
    });
    if (next) {
      await saveConfig(next);
    }
  }, []);

  const resetConfig = useCallback(async () => {
    setConfigState(EMPTY_CONFIG);
    await clearConfig();
  }, []);

  return { config, setConfig, patchConfig, resetConfig, ready };
}
