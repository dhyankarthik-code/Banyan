import { useCallback, useEffect, useRef, useState } from "react";

interface SidecarMessage {
  type: string;
  text?: string;
  token?: string;
  sources?: string[];
  code?: string;
  message?: string;
  [key: string]: unknown;
}

interface UseWebSocketReturn {
  /**
   * Bumped once per render-batch of received messages. Consumers effect on
   * this and call drainMessages() to get EVERY message since the last drain.
   * (A naive `lastMessage` state drops messages: React 18 batches setState,
   * so rapid streams — e.g. answer_token bursts — coalesce and only the
   * final message of a batch survives. That dropped words from answers.)
   */
  messageTick: number;
  /** Returns all undelivered messages, in arrival order, and clears the queue. */
  drainMessages: () => SidecarMessage[];
  sendMessage: (msg: object) => void;
  connected: boolean;
}

const RECONNECT_DELAY_MS = 1500;
// The sidecar imports torch/transformers on boot and can take 20–30s before
// it serves the WS endpoint. Keep retrying well past that so a cold start
// doesn't leave the UI permanently "offline". ~90s of attempts.
const MAX_RECONNECT_ATTEMPTS = 60;

export function useWebSocket(url: string | null): UseWebSocketReturn {
  const [messageTick, setMessageTick] = useState(0);
  const [connected, setConnected] = useState(false);
  const queueRef = useRef<SidecarMessage[]>([]);
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectAttempts = useRef(0);
  const reconnectTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const connect = useCallback(() => {
    if (!url) return;
    if (wsRef.current?.readyState === WebSocket.OPEN) return;

    const ws = new WebSocket(url);
    wsRef.current = ws;

    ws.onopen = () => {
      setConnected(true);
      reconnectAttempts.current = 0;
    };

    ws.onmessage = (event) => {
      try {
        const msg: SidecarMessage = JSON.parse(event.data as string);
        // Queue in a ref (lossless under React's setState batching), then
        // nudge consumers. The functional update means N rapid messages may
        // collapse into one render — fine, the queue still holds all N.
        queueRef.current.push(msg);
        setMessageTick((t) => t + 1);
      } catch (e) {
        console.error("[WS] Failed to parse message:", event.data);
      }
    };

    ws.onclose = () => {
      setConnected(false);
      wsRef.current = null;
      // Drop undelivered messages from the dead connection. Streams are
      // question-scoped; replaying stale answer_tokens after a reconnect
      // would corrupt the displayed answer. The sidecar re-sends
      // sidecar_ready on the new connection to re-sync state.
      queueRef.current = [];

      if (reconnectAttempts.current < MAX_RECONNECT_ATTEMPTS) {
        reconnectAttempts.current++;
        console.warn(
          `[WS] Disconnected. Reconnecting in ${RECONNECT_DELAY_MS}ms (attempt ${reconnectAttempts.current})`
        );
        reconnectTimer.current = setTimeout(connect, RECONNECT_DELAY_MS);
      } else {
        console.error("[WS] Max reconnect attempts reached.");
      }
    };

    ws.onerror = (err) => {
      console.error("[WS] Error:", err);
    };
  }, [url]);

  useEffect(() => {
    if (!url) return;
    // Sidecar needs a moment to start — wait before first connect
    const initialDelay = setTimeout(connect, 800);
    return () => {
      clearTimeout(initialDelay);
      if (reconnectTimer.current) clearTimeout(reconnectTimer.current);
      wsRef.current?.close();
    };
  }, [connect, url]);

  const sendMessage = useCallback((msg: object) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(msg));
    } else {
      console.warn("[WS] Cannot send — not connected");
    }
  }, []);

  const drainMessages = useCallback((): SidecarMessage[] => {
    const pending = queueRef.current;
    queueRef.current = [];
    return pending;
  }, []);

  return { messageTick, drainMessages, sendMessage, connected };
}
