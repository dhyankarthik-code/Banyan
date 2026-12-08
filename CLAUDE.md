# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

A native desktop **overlay** that listens to live calls (Zoom, Meet, Teams), detects spoken questions, and surfaces answers drawn from the user's **Obsidian vault** in real time. The overlay window is excluded from screen capture and recording, so it is invisible to the other party on a screen share.

The moat is the data source: answers come from *your* notes, not from a model's training data. Latency is the product — see the budget below.

## Architecture

Three processes, one data flow:

```
Tauri 2.x (Rust shell)  ──spawns──▶  Python FastAPI sidecar
   │  src-tauri/src/lib.rs                sidecar/main.py
   │  - creates transparent "overlay" window
   │  - applies screen-capture exclusion
   │  - generates a per-launch auth token
   │  - passes CF_DATA_DIR + CF_SIDECAR_TOKEN as env
   │
   ▼  WebSocket  ws://127.0.0.1:8765/ws?token=<uuid>
React 18 frontend  ◀────── JSON messages ──────▶  sidecar pipeline:
   src/hooks/useWebSocket.ts                       audio → STT → RAG → LLM
```

**The WebSocket contract is the spine of the app.** The Rust shell, the React `useWebSocket` hook, and the Python sidecar all depend on the exact message types in `sidecar/main.py`'s `websocket_endpoint`. Changing a message type means touching all three sides. `sidecar/tests/test_websocket_protocol.py` guards this contract in-process (no real audio/STT/LLM) — keep it green.

### Sidecar pipeline (the live path)

`main.py` wires four components, all spawned per session on `start_session`:

- **`audio.py`** (`AudioCapture`) — dual-source capture via the `soundcard` library: system **loopback** (the other party) + **microphone** (the user) mixed together. WASAPI on Windows, BlackHole on macOS. Surfaces typed errors (e.g. `LOOPBACK_UNAVAILABLE`, `AUDIO_START_FAILED` for disabled Stereo Mix).
- **`transcriber.py`** (`DeepgramStreamer`) — Deepgram Flux streaming STT over WebSocket. Fires `on_partial`, `on_final`, and `on_question` (its EagerEndOfTurn VAD decides when a question is complete).
- **`rag_engine.py`** (`CFRagEngine`) — hybrid retrieval over the vault, embeddings via local `sentence-transformers/all-MiniLM-L6-v2` (384-dim), answers via the answer model the user picked (live: `live_model`; post-call summary, `summarize_transcript`: `summary_model`, which defaults to the live model).
- **`llm.py`** — the provider-agnostic answer client. Every provider is reached through the OpenAI chat-completions wire format (Anthropic and Gemini through their compatibility endpoints): `PROVIDERS` registry, `parse_settings`, `list_models` (filters non-chat models, picks recommendations), `LlmClient` (streaming, parameter-quirk retry), `measure_speed` (time to first token, best of 2), and `_map_error`, which turns provider failures into typed codes (`auth`, `model_not_found`, `no_credits`, `rate_limited`, `unreachable`, `bad_request`, `bad_settings`, `provider_error`, `not_configured`). The provider ids must match `src/lib/providers.ts` and the keychain allowlist in `config_store.rs`; tests on both sides enforce it.
- **`retrieval.py`** — the stages in front of the answer model: spoken-query cleanup, BM25 lexical search (`rank_bm25`), reciprocal rank fusion, and cross-encoder reranking (`flashrank`). Added 2026-07-27 after a live test returned answers sourced from unrelated notes. Model/truncation constants there were chosen by measurement — the header documents the numbers and the tradeoff.
- **`vault_parser.py`** (`ObsidianVaultParser`) — reads `.md` files into LlamaIndex `Document`s plus `(notes, edges)` from `[[wikilinks]]`.

### ⚠️ Retrieval is HYBRID (vector + BM25), still NO graph path

As of 2026-07-27 the live path is: clean the spoken query → vector (MiniLM +
LlamaIndex `VectorStoreIndex`) and BM25 in parallel → RRF fusion → cross-encoder
rerank → confidence gate → one answer-model call. See `retrieval.py`.

There is still **no graph store**. The old Kuzu-graph + hybrid implementation
(`graph_index.py`, `hybrid_retriever.py`, their tests, and `benchmark_hybrid.py`)
was **deleted 2026-07-05** along with the never-imported
`lightrag-hku`/`anthropic` deps. Stale comments in `lib.rs` may still mention
"LanceDB + Kuzu". Re-introducing a graph path is a deliberate product decision
— open an issue first — not a refactor.

**The engine can now abstain.** When the best reranked chunk scores below
`ABSTAIN_RERANK_FLOOR`, `stream_answer` yields a fixed "not in your vault"
message and never calls the answer model. That is a feature, not a failure path — the
2026-07-27 live test showed a forced answer from weak context is worse than
an honest miss. Lower the floor only against measured examples.

## Latency Budget (hard ceiling: 800ms end-to-end)

```
Deepgram question-end detect : ~100-300ms
Question classifier          : ~5ms
Retrieval (hybrid + rerank)  : ~230ms  (measured 2026-07-27, warm)
  ├─ query embed + ANN       : ~190ms
  ├─ BM25 over 627 chunks    : ~7ms
  └─ cross-encoder rerank    : ~86ms
Answer model TTFT           : provider-dependent (gpt-4.1-nano: ~650-750ms, 2026-07-14)
React render                 : ~5ms
─────────────────────────────────────────
Current                      : ~990-1290ms — OVER the 800ms target
```

The 2026-07-27 retrieval upgrade added **+66ms** over the old vector-only
path (163ms → 229ms warm) and fixed answers being synthesised from unrelated
notes. Retrieval is NOT the bottleneck — the answer model's TTFT is. The planned way
back under budget is Deepgram Flux `EagerEndOfTurn` speculative generation
(start generating on Flux's early end-of-turn signal), which hides 100-300ms
without changing providers.

⚠️ Rerank latency is **highly sensitive to model and truncation** — the
obvious choice (`ms-marco-MiniLM-L-12-v2`, untruncated) measured 5.6 SECONDS
on real 512-token chunks. `retrieval.py` documents the measurements; re-measure
before changing `RERANK_MODEL_ID`, `RERANK_TEXT_CHARS`, or `RERANK_POOL`.
Set `CF_RERANK=off` to disable reranking on slow hardware.

⚠️ Since 2026-12-05 the user picks the answer model (any provider, cloud or
local), so TTFT is theirs to trade. The app's job is to make the trade visible:
onboarding and Settings run a speed test (`test_model`, time to first token,
best of 2) and label the result (≤700ms fast enough for live answers, ≤1500ms
usable, slower flagged). Keep the live path a single streamed call and flag
any change that adds latency in front of it. History: 2026-07-14 moved Groq →
OpenAI (~50-70ms → ~650-750ms TTFT) for paid-tier reliability; OpenAI later
retired gpt-4.1-nano (and shuts gpt-4.1-mini down 2027-01-14), so configs
from before the picker migrate to `gpt-6-luna`, OpenAI's named successor.

## Commands

```bash
# --- Frontend / Tauri (run from the repo root) ---
npm install
npm run tauri dev      # full app: spawns Vite (port 1420, strict) + Rust + sidecar
npm run dev            # Vite frontend only (no Tauri shell)
npm run build          # tsc typecheck + vite build  (run this to verify TS)
npm run tauri build    # production bundle

# --- Rust (run from src-tauri/) ---
cargo check
cargo test
cargo clippy -- -D warnings
cargo fmt

# --- Python sidecar (run from sidecar/) ---
pip install -r requirements.txt        # torch is CPU-only; first import is 20-30s
pytest tests/ -v                        # all tests
pytest tests/ -v -m unit                # fast tests only (no network/audio/LLM)
pytest tests/test_websocket_protocol.py # the Tauri↔sidecar contract guard

# Retrieval regression benchmark — needs a REAL built index, so it is not part
# of pytest. Run after ANY change to retrieval.py or the gating constants.
python benchmark_retrieval.py                  # indexes tests/fixtures/fake_vault into sidecar/.bench-data
CF_RERANK_PROFILE=accurate python benchmark_retrieval.py   # slower, better calibrated
uvicorn main:app --host 127.0.0.1 --port 8765   # run sidecar standalone

# --- Bundle sidecar for distribution ---
pyinstaller --onefile main.py --name cf-sidecar --collect-data kernels --exclude-module pkg_resources   # transformers 5 needs kernels' JSON data; setuptools 82+ has no pkg_resources
# copy dist/cf-sidecar → ../src-tauri/binaries/cf-sidecar-{target-triple}
```

In **dev** (`npm run tauri dev`), `lib.rs` launches the sidecar from source using the repo's `.venv` Python — make sure that venv has `requirements.txt` installed. In **release**, it runs the bundled `cf-sidecar` `externalBin`. tauri-build needs that file to exist even in dev, so `build.rs` creates an empty `src-tauri/binaries/cf-sidecar-{target-triple}` stand-in for debug builds, and fails a release build if the file is still missing or empty.

## Critical Dev Gotchas

- **Screen-capture exclusion is OFF by default in debug builds.** `should_exclude_from_capture()` returns false in debug unless `CF_ENABLE_CAPTURE_EXCLUSION` is set; in release it's ON unless `CF_DISABLE_CAPTURE_EXCLUSION` is set. So during `tauri dev` the overlay *will* show in screen shares — that's expected. Test exclusion with the env var or a release build.
- **Sidecar cold start is 20-30s** (torch/transformers import). `useWebSocket.ts` retries for ~90s before giving up — don't assume the sidecar is dead just because the first connect fails.
- **WebSocket auth fails closed.** The endpoint is `/ws` and rejects (code 1008) any connection whose `?token=` doesn't match `CF_SIDECAR_TOKEN` — *and* rejects every connection when `CF_SIDECAR_TOKEN` is unset. The frontend fetches the token via the `get_sidecar_auth_token` Tauri command. For a standalone run (uvicorn, benchmarks, a manual test client) either set `CF_SIDECAR_TOKEN` yourself and pass `?token=`, or set `CF_ALLOW_INSECURE_WS=1` — the *only* way to reach an unauthenticated socket, and it must never ship. There is also an `Origin` allowlist: browsers always send `Origin` on a WS handshake and can't forge it, so a random web page can't reach the sidecar even if it guessed the token. Non-browser clients send no `Origin` and pass through to the token check.
- **The vault browser is confined to the configured vault root.** `vault_tree` and `vault_stats` resolve their `path` against `state.vault_path` (set only by `set_vault_path`) and refuse anything outside it, degrading to `ok: false` / `indexed: false` rather than a new error code. Without that they were an arbitrary-directory read primitive. Comparison is textual (no `realpath`) because it runs on the live-audio event loop.
- **`CF_DATA_DIR`** scopes all index/embedding storage (`{CF_DATA_DIR}/lightrag`). Rust resolves it per-user so installs don't share state; set it explicitly when running the sidecar standalone.
- Setting the vault path (`set_vault_path`) nulls `rag_engine`, forcing a re-index on the next `start_session`.

## WebSocket Message Protocol

All JSON over `ws://127.0.0.1:8765/ws`. Defined in `sidecar/main.py`; mirror any change in `useWebSocket.ts` and the protocol test.

```jsonc
// Frontend → Sidecar
{ "type": "start_session" }                         // builds index if needed, starts audio+STT
{ "type": "stop_session" }                          // stops, then emits a session summary
{ "type": "manual_question", "text": "..." }        // ask without speaking
{ "type": "set_vault_path", "path": "..." }         // forces re-index next session
{ "type": "set_audio_device", "device": "..." }
{ "type": "set_deepgram_key", "key": "..." }
{ "type": "set_llm_config", "provider", "base_url", "api_key", "live_model", "summary_model" }  // builds the answer client; a bad config replies error LLM_CONFIG
{ "type": "list_models", "request_id", ...llm config }   // live model list for the picker
{ "type": "test_model", "request_id", ...llm config }    // speed test; never touches the live client
{ "type": "validate_keys", "deepgram": "..." }           // Deepgram only; the answer model is checked by list_models / test_model
{ "type": "vault_stats", "path": "..." }              // authoritative index stats for the Vault browser
{ "type": "vault_tree", "path": "..." }                // folder/notes tree for the Vault browser (sidecar-side walk)
{ "type": "prepare_index" }                            // proactively build the index (post-onboarding) so start_session doesn't wait
{ "type": "list_audio_devices" }                        // device enumeration for the onboarding picker

// Sidecar → Frontend
{ "type": "sidecar_ready" }
{ "type": "indexing_started" } / { "type": "indexing_progress", "done": int, "total": int, "pct": 0-100 } / { "type": "indexing_done" }
{ "type": "deepgram_connected" }
{ "type": "audio_device_selected", "device", "loopback_active", "mic_active", ... }
{ "type": "audio_level", "level": 0.0 }
{ "type": "transcript_partial" | "transcript_final", "text": "..." }
{ "type": "question_detected", "text": "..." }
{ "type": "answer_token", "token": "..." }          // streamed; UI types it out
{ "type": "answer_done", "sources": ["note.md"] }
{ "type": "vault_stats", "vault_path", "indexed": bool, "notes": int, "chunks": int|null, "indexed_at": ISO|null }
{ "type": "vault_tree", "vault_path", "ok": bool, "folders": [{ "name", "notes": ["a.md", ...] }] }
{ "type": "audio_devices", "devices": [{ "index", "name", "channels", "sample_rate", "loopback": bool }] }
{ "type": "summary_started" } / { "type": "session_summary", "summary", "transcript", "utterances" }
{ "type": "keys_validated", "deepgram": "valid" | "invalid" | "missing" | "error", "deepgram_code" }
{ "type": "models_listed", "request_id", "ok": true, "models": [{ "id", "label" }], "recommended": { "live", "summary" } }
{ "type": "model_tested", "request_id", "ok": true, "ttft_ms", "total_ms" }
// list_models / test_model failures: { "type", "request_id", "ok": false, "error_code", "message" }
{ "type": "error", "code": "AUDIO_START_FAILED" | "NO_VAULT_PATH" | "LLM_CONFIG" | ..., "message": "..." }
{ "type": "error", "code": "LLM_ERROR", "reason": "<llm.py error code>", "message": "..." }  // live answer or summary failed
```

## Config & Secrets

- Non-secret config (vault path, audio device): JSON via Rust `config_store.rs` (`load_config`/`save_config` commands).
- Non-secret answer-model config (`llm_provider`, `llm_base_url`, `llm_live_model`, `llm_summary_model`) lives in the same JSON.
- API keys: **OS keychain** via `config_store::{set,get,delete}_secret` Tauri commands — never in config.json. Slots: `deepgram_api_key` plus one `{provider}_api_key` per answer provider, so switching provider keeps the other keys; `validate_secret_name` rejects anything else. Reset wipes every slot. The app sends keys with `set_deepgram_key` / `set_llm_config`; standalone runs read `DEEPGRAM_API_KEY` and `CF_LLM_*` (see `.env.example`).

## Overlay Design System

Dark glass aesthetic — premium, minimal, not a chatbot. Reference: macOS UI + ElevenLabs + Linear.

```css
background: rgba(10, 10, 20, 0.88);
backdrop-filter: blur(20px) saturate(180%);
border: 1px solid rgba(255, 255, 255, 0.08);
border-radius: 16px;
color: #F5F5F7;                  /* answer text */
color: rgba(255,255,255,0.4);    /* source label */
```

Frontend components live in `src/components/`: `Overlay.tsx` (answer panel), `LiveSession.tsx`, `TranscriptTicker.tsx`, `CommandPalette.tsx` (kbar), `SessionSummary.tsx`, `SummaryView.tsx`, `Onboarding.tsx`, `ErrorBoundary.tsx`. The persistent app shell (Home / Meetings / Vault / Settings) lives in `src/components/shell/`.

## Hard Constraints (non-negotiable)

- Overlay window (`label: "overlay"`) must never steal focus from the call window (`focus: false`) and must stay excluded from capture in production.
- If the sidecar crashes, the Rust side logs `Terminated` — never let failures pass silently; surface a typed `error` event to the UI.
- The answer model is the user's choice; don't hard-code a provider or model into the live path. Latency is still the product: keep the speed test honest and the live path a single streamed call. Don't use Neo4j (JVM), don't use a browser extension (can't capture desktop-app system audio), don't store secrets in config.json.
