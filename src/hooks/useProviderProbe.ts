import { useCallback, useEffect, useRef } from "react";

import { llmWireFields, type LlmConfig } from "../lib/config";
import {
  toModelsResult,
  toSpeedResult,
  type ModelsResult,
  type SpeedResult,
} from "../lib/meeting";

type Raw = Record<string, unknown>;

const LIST_TIMEOUT_MS = 15_000;
// A local model may first need loading into memory.
const TEST_TIMEOUT_MS = 75_000;

const OFFLINE: Raw = {
  ok: false,
  error_code: "offline",
  message: "The local engine isn't connected yet. Try again in a few seconds.",
};
const TIMED_OUT: Raw = {
  ok: false,
  error_code: "timeout",
  message: "The provider took too long to answer. Check the address and try again.",
};

export function useProviderProbe(connected: boolean, sendMessage: (msg: object) => void) {
  const pending = useRef(new Map<number, (raw: Raw) => void>());
  const nextId = useRef(0);

  useEffect(() => {
    if (connected) return;
    for (const settle of [...pending.current.values()]) settle(OFFLINE);
  }, [connected]);

  const request = useCallback(
    (payload: Raw, timeoutMs: number): Promise<Raw> => {
      if (!connected) return Promise.resolve(OFFLINE);
      const id = ++nextId.current;
      return new Promise((resolve) => {
        const timer = window.setTimeout(() => settle(TIMED_OUT), timeoutMs);
        function settle(raw: Raw) {
          window.clearTimeout(timer);
          pending.current.delete(id);
          resolve(raw);
        }
        pending.current.set(id, settle);
        sendMessage({ ...payload, request_id: id });
      });
    },
    [connected, sendMessage],
  );

  const settleProbe = useCallback((raw: Raw) => {
    pending.current.get(Number(raw.request_id))?.(raw);
  }, []);

  const listModels = useCallback(
    async (llm: LlmConfig): Promise<ModelsResult> =>
      toModelsResult(
        await request({ type: "list_models", ...llmWireFields(llm) }, LIST_TIMEOUT_MS),
      ),
    [request],
  );

  const testModel = useCallback(
    async (llm: LlmConfig, model: string): Promise<SpeedResult> =>
      toSpeedResult(
        await request({ type: "test_model", model, ...llmWireFields(llm) }, TEST_TIMEOUT_MS),
      ),
    [request],
  );

  return { listModels, testModel, settleProbe };
}

export type ListModels = (llm: LlmConfig) => Promise<ModelsResult>;
export type TestModel = (llm: LlmConfig, model: string) => Promise<SpeedResult>;
