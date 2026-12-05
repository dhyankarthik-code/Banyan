# Sidecar tests

Run from `sidecar/`:

```bash
pip install pytest httpx
pytest tests/ -v
```

`test_websocket_protocol.py` is a smoke test for the Tauri ↔ Sidecar WebSocket
contract. It runs the FastAPI app in-process via `TestClient`, so audio
capture, Deepgram, and the answer model are never actually started.

If a future change breaks any of these expectations, the Rust shell or the
React `useWebSocket` hook will silently misbehave at runtime — keep these
green.
