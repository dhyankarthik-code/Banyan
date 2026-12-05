import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { Action } from "kbar";
import Overlay from "./components/Overlay";
import LiveSession from "./components/LiveSession";
import Onboarding from "./components/Onboarding";
import SessionSummary from "./components/SessionSummary";
import CommandPalette from "./components/CommandPalette";
import WindowControls from "./components/WindowControls";
import AppShell, { ShellPage } from "./components/shell/AppShell";
import HomeView from "./components/shell/HomeView";
import { MeetingsView, MeetingDetail } from "./components/shell/MeetingsView";
import VaultView from "./components/shell/VaultView";
import SettingsView from "./components/shell/SettingsView";
import { useWebSocket } from "./hooks/useWebSocket";
import { useConfig } from "./hooks/useConfig";
import { useProviderProbe } from "./hooks/useProviderProbe";
import {
  AppConfig,
  isConfigComplete,
  llmWireFields,
  type LlmConfig,
} from "./lib/config";
import {
  toAudioDevices,
  toMeetingSummary,
  toMeetingDetail,
  toKeyValidation,
  toVaultStats,
  toVaultTree,
  type AudioDeviceVM,
  type KeysValidatedRaw,
  type KeyValidationVM,
  type SessionListItem,
  type SessionDetail,
  type VaultStatsRaw,
  type VaultStatsVM,
  type VaultTreeRaw,
  type VaultTreeVM,
} from "./lib/meeting";

type OverlayState = "idle" | "listening" | "thinking" | "answering";
type SessionStatus = "listening" | "thinking" | "answering";
type SummaryState = "idle" | "generating" | "ready";

/** A question asked during the current session plus its answer, kept so the
 * user can revisit answers that have auto-hidden from the live view. */
export interface QaItem {
  id: number;
  question: string;
  answer: string;
  sources: string[];
}

const SIDECAR_BASE_URL = "ws://127.0.0.1:8765/ws";
// How long the onboarding Keys step waits for the sidecar's verdict before
// treating validation as unavailable (sidecar may still be cold-booting).
const KEY_VALIDATION_TIMEOUT_MS = 20_000;
const ANSWER_AUTOHIDE_MS = 8000;
const SUMMARY_TIMEOUT_MS = 30_000;
// If a question is detected but no answer token arrives within this window,
// the answer pipeline stalled (or the question was spurious). Drop back to
// listening instead of leaving the "thinking" dots spinning forever.
const THINKING_TIMEOUT_MS = 15_000;
const TRANSCRIPT_HISTORY_MAX = 6;
const AUDIO_LEVEL_DECAY_MS = 350;
const USE_TRANSPARENT_OVERLAY = false;

interface SidecarError {
  code: string;
  message: string;
}

interface AudioStatus {
  device: string;
  loopbackActive: boolean;
}

export default function App() {
  const { config, setConfig, resetConfig, ready: configReady } = useConfig();
  const [sidecarUrl, setSidecarUrl] = useState<string | null>(null);
  const { messageTick, drainMessages, sendMessage, connected } =
    useWebSocket(sidecarUrl);
  const { listModels, testModel, settleProbe } = useProviderProbe(connected, sendMessage);

  const [overlayState, setOverlayState] = useState<OverlayState>("idle");
  const [answerTokens, setAnswerTokens] = useState<string[]>([]);
  const [sources, setSources] = useState<string[]>([]);
  const [sessionActive, setSessionActive] = useState(false);
  // When a session is active, `showShell` true means the user has stepped out
  // of the live answering surface into the persistent shell (recording keeps
  // running — the rail shows the clock). The nav CTA returns to live.
  const [showShell, setShowShell] = useState(false);
  const [partialTranscript, setPartialTranscript] = useState("");
  const [transcriptHistory, setTranscriptHistory] = useState<string[]>([]);
  const [lastQuestion, setLastQuestion] = useState("");
  const [lastError, setLastError] = useState<SidecarError | null>(null);
  // Audio device + Deepgram status are reported by the sidecar and kept here
  // for a future status indicator; only the setters are consumed today.
  const [, setAudioStatus] = useState<AudioStatus | null>(null);
  const [, setDeepgramConnected] = useState(false);
  const [audioLevel, setAudioLevel] = useState(0);
  const [summaryState, setSummaryState] = useState<SummaryState>("idle");
  const [summary, setSummary] = useState("");
  const [summaryUtterances, setSummaryUtterances] = useState(0);
  // Vault indexing in progress (first run / vault changed). The backend now
  // loads a cached index when the vault is unchanged, so this is usually brief.
  const [indexing, setIndexing] = useState(false);
  // Rebuild progress 0–100 (null = indeterminate: cache load, or before the
  // first tick). Driven by the sidecar `indexing_progress` message.
  const [indexingPct, setIndexingPct] = useState<number | null>(null);
  // Q&A asked this session, newest last — revisitable in the live view so a
  // streamed answer that auto-hid isn't lost.
  const [qaHistory, setQaHistory] = useState<QaItem[]>([]);

  // ---- Shell navigation ----
  const [page, setPage] = useState<ShellPage>("home");
  const [selectedMeetingId, setSelectedMeetingId] = useState<number | null>(null);
  const [sessionElapsed, setSessionElapsed] = useState(0);
  const [reindexing, setReindexing] = useState(false);

  // ---- Session library (SQLite-backed, via list_sessions/get_session) ----
  const [pastSessions, setPastSessions] = useState<SessionListItem[]>([]);
  const [sessionDetail, setSessionDetail] = useState<SessionDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  // ---- Vault index stats (authoritative, via vault_stats) ----
  const [vaultStats, setVaultStats] = useState<VaultStatsVM | null>(null);
  // ---- Vault folder tree (served by the sidecar, via vault_tree) ----
  const [vaultTree, setVaultTree] = useState<VaultTreeVM | null>(null);
  // ---- Audio devices for the onboarding picker (via audio_devices) ----
  const [audioDevices, setAudioDevices] = useState<AudioDeviceVM[] | null>(null);

  const configSentRef = useRef(false);
  const hadTranscriptRef = useRef(false);
  const lastLevelTimeRef = useRef<number>(0);
  // Mirror of sessionActive for the drain loop, so the message-processing
  // effect doesn't need sessionActive in its deps (which caused a spurious
  // re-drain on every session toggle).
  const sessionActiveRef = useRef(false);
  // Pending answer auto-hide timer; cancelled before scheduling a new one so
  // back-to-back answer_done events can't stack timers that wipe a fresh
  // answer mid-read.
  const answerHideTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Escape hatch for the summary spinner: if the sidecar dies mid-summary,
  // neither session_summary nor SUMMARY_FAILED ever arrives and the user was
  // stuck on "generating" forever.
  const summaryTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Watchdog for a stalled/spurious question: started on question_detected,
  // cancelled the moment an answer token (or done/error) arrives. If it fires,
  // the "thinking" dots are cleared so they can never hang on screen.
  const thinkingTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Synchronous capture of the in-flight question/answer so the full pair can
  // be pushed to qaHistory at answer_done (state would be stale inside the
  // drain loop's single pass).
  const currentQuestionRef = useRef("");
  const currentAnswerRef = useRef("");
  // Pending resolver for an onboarding validate_keys round-trip; the drain
  // loop's keys_validated case settles it. Null when no validation in flight.
  const keysValidationResolveRef = useRef<
    ((result: KeyValidationVM | null) => void) | null
  >(null);

  const clearSummaryTimeout = useCallback(() => {
    if (summaryTimeoutRef.current) {
      clearTimeout(summaryTimeoutRef.current);
      summaryTimeoutRef.current = null;
    }
  }, []);

  const clearThinkingTimer = useCallback(() => {
    if (thinkingTimerRef.current) {
      clearTimeout(thinkingTimerRef.current);
      thinkingTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    sessionActiveRef.current = sessionActive;
  }, [sessionActive]);

  // Resolve the sidecar URL with the per-launch auth token
  useEffect(() => {
    let cancelled = false;

    async function resolveSidecarUrl() {
      if (!isTauri()) {
        if (!cancelled) setSidecarUrl(SIDECAR_BASE_URL);
        return;
      }
      try {
        const token = await invoke<string>("get_sidecar_auth_token");
        const url = new URL(SIDECAR_BASE_URL);
        url.searchParams.set("token", token);
        if (!cancelled) setSidecarUrl(url.toString());
      } catch (err) {
        console.error("[app] failed to resolve sidecar auth token:", err);
        if (!cancelled) setSidecarUrl(null);
      }
    }

    resolveSidecarUrl();
    return () => {
      cancelled = true;
    };
  }, []);

  // Decay the audio level if no sample arrives within AUDIO_LEVEL_DECAY_MS
  useEffect(() => {
    const id = window.setInterval(() => {
      if (Date.now() - lastLevelTimeRef.current > AUDIO_LEVEL_DECAY_MS) {
        setAudioLevel((current) => current * 0.65);
      }
    }, 120);
    return () => window.clearInterval(id);
  }, []);

  // Session clock for the rail "Recording" indicator.
  useEffect(() => {
    if (!sessionActive) {
      setSessionElapsed(0);
      return;
    }
    const id = window.setInterval(() => setSessionElapsed((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [sessionActive]);

  // Top-level mode. The shell is the idle frame; focus modes take it over.
  const mode = !configReady
    ? "loading"
    : !isConfigComplete(config)
      ? "onboarding"
      : summaryState !== "idle"
        ? "summary"
        : sessionActive && !showShell
          ? USE_TRANSPARENT_OVERLAY
            ? "overlay"
            : "session"
          : "shell";

  // Push config to sidecar once both are ready
  useEffect(() => {
    if (!connected || !isConfigComplete(config) || configSentRef.current) {
      return;
    }
    sendMessage({ type: "set_vault_path", path: config.vaultPath });
    sendMessage({ type: "set_audio_device", device: config.audioDevice });
    sendMessage({ type: "set_language", language: config.language });
    sendMessage({ type: "set_deepgram_key", key: config.deepgramApiKey });
    sendMessage({ type: "set_llm_config", ...llmWireFields(config.llm) });
    configSentRef.current = true;
    // Build the index NOW (post-onboarding / on connect) so the first session
    // doesn't stall on a 20-30s embed before a call. Sidecar no-ops if the
    // index is already warm or a session is running.
    sendMessage({ type: "prepare_index" });
  }, [connected, config, sendMessage]);

  useEffect(() => {
    if (!connected) configSentRef.current = false;
  }, [connected]);

  // Load the session library whenever the sidecar (re)connects.
  const refreshSessions = useCallback(() => {
    if (connected) sendMessage({ type: "list_sessions", limit: 50 });
  }, [connected, sendMessage]);

  // Ask the sidecar for authoritative index stats (notes/chunks/indexed-at)
  // AND the folder tree for the current vault. Both are cheap disk reads on
  // the sidecar; safe any time.
  const refreshVaultStats = useCallback(() => {
    if (!connected) return;
    sendMessage({ type: "vault_stats", path: config.vaultPath });
    sendMessage({ type: "vault_tree", path: config.vaultPath });
  }, [connected, config.vaultPath, sendMessage]);

  useEffect(() => {
    if (connected) refreshSessions();
  }, [connected, refreshSessions]);

  // Fetch the audio device list for the onboarding picker whenever the
  // sidecar is up during onboarding (it may connect mid-flow — cold boot).
  useEffect(() => {
    if (connected && mode === "onboarding") {
      sendMessage({ type: "list_audio_devices" });
    }
  }, [connected, mode, sendMessage]);

  // Keep Vault index stats fresh: refetch when the page is open and whenever
  // the sidecar (re)connects under it.
  useEffect(() => {
    if (connected && page === "vault") refreshVaultStats();
  }, [connected, page, refreshVaultStats]);

  // Clear transient state when the session is not active
  useEffect(() => {
    if (!sessionActive) {
      setPartialTranscript("");
      setTranscriptHistory([]);
      setLastQuestion("");
      setLastError(null);
      setAudioStatus(null);
      setDeepgramConnected(false);
      setAudioLevel(0);
    }
  }, [sessionActive]);

  // Handle messages from the sidecar. Drain the hook's queue and process
  // EVERY message in arrival order — effecting on a single `lastMessage`
  // dropped messages under React 18 batching (rapid answer_token streams
  // coalesced, losing words from answers).
  useEffect(() => {
    for (const msg of drainMessages()) {
      switch (msg.type) {
        case "sidecar_ready":
          configSentRef.current = false;
          // sidecar_ready while a session is "active" means the sidecar
          // restarted underneath us — its audio/STT state is gone. Without
          // this the UI showed "Listening…" forever with nothing captured.
          if (sessionActiveRef.current) {
            setSessionActive(false);
            setOverlayState("idle");
            clearThinkingTimer();
            setLastQuestion("");
            setAnswerTokens([]);
            setLastError({
              code: "SIDECAR_RESTARTED",
              message:
                "The assistant backend restarted and the session ended. Start a new session.",
            });
          }
          break;
        case "transcript_partial":
          if (typeof msg.text === "string") {
            setPartialTranscript(msg.text);
          }
          if (sessionActiveRef.current) setOverlayState("listening");
          break;
        case "transcript_final":
          if (typeof msg.text === "string" && msg.text.trim()) {
            const final = msg.text.trim();
            hadTranscriptRef.current = true;
            setTranscriptHistory((prev) =>
              [...prev, final].slice(-TRANSCRIPT_HISTORY_MAX),
            );
            setPartialTranscript("");
          }
          break;
        case "summary_started":
          setSummaryState("generating");
          break;
        case "session_summary":
          clearSummaryTimeout();
          setSummary(typeof msg.summary === "string" ? msg.summary : "");
          setSummaryUtterances(Number(msg.utterances) || 0);
          setSummaryState("ready");
          break;
        case "question_detected":
          if (typeof msg.text === "string") {
            const question = msg.text;
            currentQuestionRef.current = question;
            setLastQuestion(question);
            setTranscriptHistory((prev) =>
              [...prev, question].slice(-TRANSCRIPT_HISTORY_MAX),
            );
            setPartialTranscript("");
          }
          currentAnswerRef.current = "";
          setAnswerTokens([]);
          setSources([]);
          setOverlayState("thinking");
          // Arm the stall watchdog for this question.
          clearThinkingTimer();
          thinkingTimerRef.current = setTimeout(() => {
            thinkingTimerRef.current = null;
            // Still waiting with nothing to show — abandon this question so
            // the dots don't spin forever.
            setOverlayState("idle");
            setLastQuestion("");
            setAnswerTokens([]);
            setSources([]);
          }, THINKING_TIMEOUT_MS);
          break;
        case "answer_token":
          clearThinkingTimer();
          currentAnswerRef.current += msg.token ?? "";
          setOverlayState("answering");
          setAnswerTokens((prev) => [...prev, msg.token ?? ""]);
          break;
        case "answer_done": {
          clearThinkingTimer();
          const doneSources = (msg.sources as string[] | undefined) ?? [];
          setSources(doneSources);
          // Preserve the completed Q&A so it can be revisited after autohide.
          const askedQ = currentQuestionRef.current.trim();
          const finalA = currentAnswerRef.current.trim();
          if (askedQ && finalA) {
            setQaHistory((prev) => [
              ...prev,
              { id: Date.now(), question: askedQ, answer: finalA, sources: doneSources },
            ]);
          }
          if (answerHideTimerRef.current) {
            clearTimeout(answerHideTimerRef.current);
          }
          answerHideTimerRef.current = setTimeout(() => {
            answerHideTimerRef.current = null;
            setOverlayState("idle");
            setAnswerTokens([]);
            setSources([]);
            // The Q/A block keys off lastQuestion; without clearing it the
            // answer zone falls back to the thinking dots after autohide and
            // sits there until the next question. THIS was the stuck spinner.
            setLastQuestion("");
          }, ANSWER_AUTOHIDE_MS);
          break;
        }
        case "indexing_progress": {
          const pct = Number(msg.pct);
          if (Number.isFinite(pct)) setIndexingPct(Math.min(100, Math.max(0, pct)));
          break;
        }
        case "indexing_started":
          setIndexing(true);
          setIndexingPct(null);
          setOverlayState("thinking");
          break;
        case "indexing_done":
          setIndexing(false);
          setIndexingPct(null);
          setOverlayState("idle");
          break;
        case "sessions":
          setPastSessions((msg.sessions as SessionListItem[] | undefined) ?? []);
          break;
        case "session_detail":
          setSessionDetail((msg.session as SessionDetail | null) ?? null);
          setDetailLoading(false);
          break;
        case "vault_stats":
          setVaultStats(toVaultStats(msg as unknown as VaultStatsRaw));
          break;
        case "vault_tree":
          setVaultTree(toVaultTree(msg as unknown as VaultTreeRaw));
          break;
        case "audio_devices":
          setAudioDevices(toAudioDevices(msg.devices));
          break;
        case "keys_validated": {
          const resolve = keysValidationResolveRef.current;
          keysValidationResolveRef.current = null;
          resolve?.(toKeyValidation(msg as unknown as KeysValidatedRaw));
          break;
        }
        case "models_listed":
        case "model_tested":
          settleProbe(msg as Record<string, unknown>);
          break;
        case "audio_device_selected":
          if (typeof msg.device === "string") {
            setAudioStatus({
              device: msg.device,
              loopbackActive: Boolean(msg.loopback_active),
            });
          }
          break;
        case "audio_level": {
          const lvl = Number(msg.level);
          if (Number.isFinite(lvl)) {
            setAudioLevel(Math.min(1, Math.max(0, lvl)));
            lastLevelTimeRef.current = Date.now();
          }
          break;
        }
        case "deepgram_connected":
          setDeepgramConnected(true);
          break;
        case "error":
          console.error("[sidecar error]", msg.code, msg.message);
          setLastError({
            code: msg.code ?? "UNKNOWN",
            message: msg.message ?? "An unknown error occurred.",
          });
          setOverlayState("idle");
          // An errored answer must not leave the thinking dots hanging on a
          // question that will never be answered.
          clearThinkingTimer();
          setLastQuestion("");
          setAnswerTokens([]);
          // A failed summary shouldn't trap the user on a spinner — drop back.
          if (msg.code === "SUMMARY_FAILED") {
            clearSummaryTimeout();
            setSummaryState("idle");
          }
          break;
      }
    }
    // drainMessages has stable identity (useCallback []); listed for lint
    // completeness. sessionActive is intentionally NOT a dep — the drain loop
    // reads it via sessionActiveRef so a session toggle doesn't re-run this
    // effect (the queue would already be empty, but the re-run is noise).
  }, [messageTick, drainMessages, clearThinkingTimer, clearSummaryTimeout, settleProbe]);

  const handleStart = useCallback(() => {
    sendMessage({ type: "start_session" });
    setSessionActive(true);
    setShowShell(false);
    setLastError(null);
    hadTranscriptRef.current = false;
    setSummary("");
    setSummaryState("idle");
    // Clear any Q/A residue from a previous (possibly cancelled) session so
    // the new session doesn't open on a stale question + thinking dots.
    clearThinkingTimer();
    setLastQuestion("");
    setAnswerTokens([]);
    setSources([]);
    setOverlayState("idle");
    setQaHistory([]);
    currentQuestionRef.current = "";
    currentAnswerRef.current = "";
  }, [sendMessage, clearThinkingTimer]);

  const handleStop = useCallback(() => {
    sendMessage({ type: "stop_session" });
    setSessionActive(false);
    setShowShell(false);
    setOverlayState("idle");
    clearThinkingTimer();
    // If anything was transcribed this session, show the summary surface
    // (the sidecar will push summary_started → session_summary). Otherwise
    // fall straight back to the shell.
    if (hadTranscriptRef.current) {
      setSummaryState("generating");
      clearSummaryTimeout();
      summaryTimeoutRef.current = setTimeout(() => {
        summaryTimeoutRef.current = null;
        setSummaryState((prev) => {
          if (prev !== "generating") return prev;
          setLastError({
            code: "SUMMARY_TIMEOUT",
            message:
              "The summary took too long and was skipped. The transcript is saved in your meetings.",
          });
          return "idle";
        });
      }, SUMMARY_TIMEOUT_MS);
    }
    // The just-ended session lands in the library; refresh once the store has
    // written the end boundary.
    window.setTimeout(refreshSessions, 800);
  }, [sendMessage, clearSummaryTimeout, clearThinkingTimer, refreshSessions]);

  const handleSummaryDone = useCallback(() => {
    setSummaryState("idle");
    setSummary("");
    setShowShell(false);
    setPage("home");
    refreshSessions();
  }, [refreshSessions]);

  const handleOnboardingComplete = useCallback(
    async (next: AppConfig) => {
      configSentRef.current = false;
      try {
        await setConfig(next);
      } catch (err) {
        console.error("[app] onboarding save failed:", err);
      }
      setPage("home");
      setShowShell(false);
    },
    [setConfig],
  );

  const handleReset = useCallback(async () => {
    try {
      await resetConfig();
    } catch (err) {
      console.error("[app] reset save failed:", err);
    }
    setSessionActive(false);
    setShowShell(false);
    setPage("home");
    configSentRef.current = false;
  }, [resetConfig]);

  // ---- Shell navigation ----
  const navigate = useCallback(
    (target: ShellPage) => {
      setSelectedMeetingId(null);
      setSessionDetail(null);
      setDetailLoading(false);
      setPage(target);
      setShowShell(true);
      if (target === "home" || target === "meetings") refreshSessions();
      // Vault stats are fetched by a page-gated effect (covers reconnects too).
    },
    [refreshSessions],
  );

  const openMeeting = useCallback(
    (id: number) => {
      setSelectedMeetingId(id);
      setSessionDetail(null);
      setDetailLoading(true);
      setPage("meetings");
      setShowShell(true);
      sendMessage({ type: "get_session", id });
    },
    [sendMessage],
  );

  const closeMeetingDetail = useCallback(() => {
    setSelectedMeetingId(null);
    setSessionDetail(null);
    setDetailLoading(false);
  }, []);

  const handleReindex = useCallback(() => {
    // Re-sending the vault path nulls the sidecar's RAG engine, forcing a
    // fresh index on the next session start. Guarded off the live path.
    if (sessionActive || !connected || !config.vaultPath) return;
    setReindexing(true);
    sendMessage({ type: "set_vault_path", path: config.vaultPath });
    window.setTimeout(() => setReindexing(false), 1500);
  }, [sessionActive, connected, config.vaultPath, sendMessage]);

  const handleLlmChange = useCallback(
    async (llm: LlmConfig) => {
      sendMessage({ type: "set_llm_config", ...llmWireFields(llm) });
      await setConfig({ ...config, llm });
    },
    [config, setConfig, sendMessage],
  );

  const handleLanguageChange = useCallback(
    (language: string) => {
      // Tell the sidecar now (takes effect on the next session start) and
      // persist so the choice survives a relaunch.
      sendMessage({ type: "set_language", language });
      setConfig({ ...config, language }).catch((err) =>
        console.error("[app] language save failed:", err),
      );
    },
    [config, setConfig, sendMessage],
  );

  // Ctrl/Cmd + , jumps to Settings (legacy shortcut, kept alongside the palette)
  useEffect(() => {
    function onKey(ev: KeyboardEvent) {
      if ((ev.metaKey || ev.ctrlKey) && ev.key === ",") {
        ev.preventDefault();
        if (isConfigComplete(config)) navigate("settings");
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [config, navigate]);

  const handleManualQuestion = useCallback(
    (q: string) => {
      sendMessage({ type: "manual_question", text: q });
    },
    [sendMessage],
  );

  const validateKeys = useCallback(
    (deepgram: string): Promise<KeyValidationVM | null> => {
      if (!connected) return Promise.resolve(null);
      return new Promise((resolve) => {
        // Settle any previous in-flight validation as unavailable.
        keysValidationResolveRef.current?.(null);
        keysValidationResolveRef.current = resolve;
        sendMessage({ type: "validate_keys", deepgram });
        window.setTimeout(() => {
          if (keysValidationResolveRef.current === resolve) {
            keysValidationResolveRef.current = null;
            resolve(null);
          }
        }, KEY_VALIDATION_TIMEOUT_MS);
      });
    },
    [connected, sendMessage],
  );

  // Derived view models from the real session store.
  const meetings = useMemo(() => pastSessions.map(toMeetingSummary), [pastSessions]);
  const meetingDetailVM = useMemo(
    () => (sessionDetail ? toMeetingDetail(sessionDetail) : null),
    [sessionDetail],
  );

  // Build kbar actions
  const actions: Action[] = useMemo(
    () => [
      {
        id: "session-start",
        name: sessionActive ? "Stop session" : "Begin session",
        shortcut: ["s"],
        section: "Session",
        perform: () => (sessionActive ? handleStop() : handleStart()),
      },
      {
        id: "return-live",
        name: "Return to live session",
        section: "Session",
        perform: () => {
          if (sessionActive) setShowShell(false);
        },
      },
      {
        id: "go-home",
        name: "Go to Home",
        shortcut: ["g", "h"],
        section: "Navigate",
        perform: () => navigate("home"),
      },
      {
        id: "go-meetings",
        name: "Go to Meetings",
        shortcut: ["g", "m"],
        section: "Navigate",
        perform: () => navigate("meetings"),
      },
      {
        id: "go-vault",
        name: "Go to Vault",
        shortcut: ["g", "v"],
        section: "Navigate",
        perform: () => navigate("vault"),
      },
      {
        id: "open-settings",
        name: "Open settings",
        shortcut: ["g", "s"],
        section: "Navigate",
        perform: () => navigate("settings"),
      },
      {
        id: "reset-onboarding",
        name: "Reset configuration",
        shortcut: ["g", "r"],
        section: "Configuration",
        perform: () => {
          void handleReset();
        },
      },
      {
        id: "quit",
        name: "Quit CF Software",
        shortcut: ["q"],
        section: "App",
        perform: () => {
          void invoke("plugin:process|exit").catch(() => window.close());
        },
      },
    ],
    [sessionActive, handleStart, handleStop, handleReset, navigate],
  );

  let inner: JSX.Element;
  if (mode === "loading") {
    inner = <LoadingView />;
  } else if (mode === "onboarding") {
    inner = (
      <Onboarding
        initial={config}
        onComplete={handleOnboardingComplete}
        onValidateKeys={validateKeys}
        onListModels={listModels}
        onTestModel={testModel}
        audioDevices={audioDevices}
      />
    );
  } else if (mode === "summary") {
    inner = (
      <SessionSummary
        status={summaryState === "ready" ? "ready" : "generating"}
        summary={summary}
        utterances={summaryUtterances}
        onDone={handleSummaryDone}
      />
    );
  } else if (mode === "session") {
    inner = (
      <LiveSession
        status={mapStatus(overlayState)}
        indexing={indexing}
        indexingPct={indexingPct}
        partialTranscript={partialTranscript}
        transcriptHistory={transcriptHistory}
        lastQuestion={lastQuestion}
        answer={answerTokens.join("")}
        sources={sources}
        qaHistory={qaHistory}
        lastError={lastError}
        audioLevel={audioLevel}
        onStop={handleStop}
        onBackToSettings={() => {
          setPage("settings");
          setShowShell(true);
        }}
        onDismissError={() => setLastError(null)}
        onManualQuestion={handleManualQuestion}
      />
    );
  } else if (mode === "overlay") {
    inner = (
      <Overlay
        visible={overlayState === "thinking" || overlayState === "answering"}
        answer={answerTokens.join("")}
        sources={sources}
        isStreaming={overlayState === "answering"}
        isThinking={overlayState === "thinking"}
      />
    );
  } else {
    // ---- the persistent shell ----
    const primaryLabel = sessionActive
      ? "Return to live"
      : connected
        ? "Start session"
        : "Waiting for sidecar…";
    const onPrimary = sessionActive ? () => setShowShell(false) : handleStart;
    const primaryDisabled = !sessionActive && !connected;

    let pageEl: JSX.Element;
    if (page === "home") {
      pageEl = (
        <HomeView
          meetings={meetings}
          connected={connected}
          vaultPath={config.vaultPath}
          indexing={indexing}
          indexingPct={indexingPct}
          onStart={handleStart}
          startDisabled={!connected || indexing}
          onOpenMeeting={openMeeting}
          onNavigate={navigate}
        />
      );
    } else if (page === "meetings") {
      pageEl =
        selectedMeetingId !== null ? (
          <MeetingDetail
            detail={meetingDetailVM}
            loading={detailLoading}
            onBack={closeMeetingDetail}
          />
        ) : (
          <MeetingsView meetings={meetings} onOpenMeeting={openMeeting} />
        );
    } else if (page === "vault") {
      pageEl = (
        <VaultView
          vaultPath={config.vaultPath}
          stats={vaultStats}
          tree={vaultTree}
          onReindex={handleReindex}
          reindexing={reindexing}
        />
      );
    } else {
      pageEl = (
        <SettingsView
          config={config}
          connected={connected}
          sessionActive={sessionActive}
          onStart={handleStart}
          onStop={handleStop}
          onReset={() => void handleReset()}
          onLanguageChange={handleLanguageChange}
          onLlmChange={handleLlmChange}
          onListModels={listModels}
          onTestModel={testModel}
          onNavigate={navigate}
          lastError={lastError}
          onDismissError={() => setLastError(null)}
        />
      );
    }

    inner = (
      <AppShell
        page={page}
        onNavigate={navigate}
        onPrimary={onPrimary}
        primaryLabel={primaryLabel}
        primaryDisabled={primaryDisabled}
        sessionActive={sessionActive}
        sessionElapsed={sessionElapsed}
        connected={connected}
        meetingCount={meetings.length}
      >
        {pageEl}
      </AppShell>
    );
  }

  return (
    <CommandPalette actions={actions}>
      {inner}
      <WindowControls />
    </CommandPalette>
  );
}

function mapStatus(state: OverlayState): SessionStatus {
  if (state === "thinking") return "thinking";
  if (state === "answering") return "answering";
  return "listening";
}

function LoadingView() {
  return (
    <div style={loadingShell}>
      <span style={loadingDot} />
      <span style={loadingLabel} className="cf-mono-caps">
        Booting CF Software
      </span>
    </div>
  );
}

const loadingShell: React.CSSProperties = {
  position: "fixed",
  inset: 0,
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  gap: 10,
};

const loadingDot: React.CSSProperties = {
  width: 8,
  height: 8,
  borderRadius: "50%",
  background: "var(--accent)",
  boxShadow: "0 0 12px var(--accent-glow)",
  animation: "cf-blink 1.2s ease-in-out infinite",
};

const loadingLabel: React.CSSProperties = {
  color: "var(--ink-dim)",
};
