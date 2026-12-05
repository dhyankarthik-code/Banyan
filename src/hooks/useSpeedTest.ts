import { useCallback, useEffect, useRef, useState } from "react";

import { effectiveBaseUrl, type LlmConfig } from "../lib/config";
import type { SpeedResult } from "../lib/meeting";
import type { TestModel } from "./useProviderProbe";

export type SpeedState =
  | { status: "idle" }
  | { status: "running" }
  | { status: "done"; result: SpeedResult };

export function useSpeedTest(testModel: TestModel, llm: LlmConfig) {
  const [speed, setSpeed] = useState<SpeedState>({ status: "idle" });
  const subject = [llm.provider, effectiveBaseUrl(llm), llm.apiKey.trim(), llm.liveModel.trim()].join("\n");
  const subjectRef = useRef(subject);

  useEffect(() => {
    subjectRef.current = subject;
    setSpeed({ status: "idle" });
  }, [subject]);

  const runSpeedTest = useCallback(async (): Promise<SpeedResult> => {
    const testedSubject = subjectRef.current;
    setSpeed({ status: "running" });
    const result = await testModel(llm, llm.liveModel.trim());
    if (subjectRef.current === testedSubject) setSpeed({ status: "done", result });
    return result;
  }, [testModel, llm]);

  return { speed, runSpeedTest };
}
