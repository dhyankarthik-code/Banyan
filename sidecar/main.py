"""
Banyan — Python Sidecar
FastAPI WebSocket server on ws://127.0.0.1:8765

This process is spawned by Tauri on app launch and killed when the app quits.
All heavy lifting (audio, STT, RAG, LLM) lives here.
"""

import asyncio
import importlib
import json
import logging
import os
import secrets
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime
from typing import TYPE_CHECKING, Optional

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from audio import AudioCapture, list_devices
from transcriber import DeepgramStreamer
import llm
from key_validation import validate_deepgram
from session_store import SessionStore

if TYPE_CHECKING:
    from rag_engine import CFRagEngine

# rag_engine (llama-index → sentence-transformers → torch, a 20-30s cold
# import) and vault_parser (llama-index) are imported lazily via _import_heavy
# instead of here: a top-level import held the WS port closed for the whole
# torch import, so the UI sat on "setting up..." for ~30s after every launch.
# The lifespan warm-up starts that import in the background at boot, so by the
# time a user acts it is usually already cached in sys.modules.


async def _import_heavy(name: str):
    """Import a heavy module on a worker thread (no event-loop stall).
    importlib returns the cached module instantly after the first call."""
    return await asyncio.to_thread(importlib.import_module, name)


async def _new_llm_client(settings: "llm.LlmSettings") -> "llm.LlmClient":
    await _import_heavy("openai")
    return llm.LlmClient(settings)

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("cf-sidecar")

# ---------------------------------------------------------------------------
# Global state
# ---------------------------------------------------------------------------

class AppState:
    vault_path: Optional[str] = None
    audio_device: Optional[str] = None
    # STT language: "multi" (English+Hindi auto), "ta" (Tamil), "en-US", etc.
    # Settable from the UI before a session starts; takes effect on next start.
    language: str = os.getenv("CF_LANGUAGE", "multi")
    deepgram_api_key: Optional[str] = os.getenv("DEEPGRAM_API_KEY")
    llm_client: Optional["llm.LlmClient"] = None
    sidecar_token: Optional[str] = os.getenv("CF_SIDECAR_TOKEN")
    # Escape hatch for running the sidecar standalone (uvicorn, benchmarks)
    # without Tauri to mint a token. OFF unless explicitly set — see
    # _is_authorized: a missing token must never silently disable the gate.
    allow_insecure_ws: bool = os.getenv(
        "CF_ALLOW_INSECURE_WS", ""
    ).strip().lower() in ("1", "true", "yes")
    rag_engine: Optional["CFRagEngine"] = None
    session_active: bool = False
    session_store: Optional[SessionStore] = None
    current_session_id: Optional[int] = None

state = AppState()


def _llm_client_from_env() -> Optional["llm.LlmClient"]:
    api_key = os.getenv("CF_LLM_API_KEY") or os.getenv("OPENAI_API_KEY", "")
    provider = os.getenv("CF_LLM_PROVIDER", "")
    if not api_key and not provider:
        return None
    try:
        return llm.LlmClient(llm.parse_settings({
            "provider": provider or "openai",
            "base_url": os.getenv("CF_LLM_BASE_URL", ""),
            "api_key": api_key,
            "live_model": os.getenv("CF_LLM_LIVE_MODEL", "gpt-6-luna"),
            "summary_model": os.getenv("CF_LLM_SUMMARY_MODEL", ""),
        }))
    except llm.LlmError as e:
        log.warning("Ignoring CF_LLM_* environment: %s", e)
        return None


state.llm_client = _llm_client_from_env()

_DATA_DIR = os.environ.get(
    "CF_DATA_DIR",
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data")),
)


def _get_store() -> Optional[SessionStore]:
    """Lazily open the session DB. Persistence must never break the live
    path, so failures log and return None instead of raising."""
    if state.session_store is None:
        try:
            state.session_store = SessionStore(
                os.path.join(_DATA_DIR, "sessions.db")
            )
        except Exception:  # noqa: BLE001
            log.exception("Session store unavailable — history disabled")
    return state.session_store

# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("CF Sidecar starting up...")
    # Warm the heavy stack in the background: the rag_engine import itself
    # (llama-index → torch, ~20-30s cold) plus the embedding model load, so the
    # first session doesn't pay either mid-start. Best-effort and isolated to
    # its own thread: any failure is logged and never blocks or fails the boot
    # — everything still loads lazily on first use if the warm-up didn't finish.
    async def _warm_heavy_stack() -> None:
        try:
            await _import_heavy("openai")
            rag = await _import_heavy("rag_engine")
            await _import_heavy("vault_parser")
            await asyncio.to_thread(rag._get_embed_model)
            # The reranker downloads a model on first ever run; loading it here
            # keeps that (and the ~seconds-long first load) out of the live
            # answer path, where it would blow the latency budget outright.
            retrieval = await _import_heavy("retrieval")
            await asyncio.to_thread(retrieval.warm_reranker)
            log.info("Heavy stack warmed (imports + embedding model + reranker)")
        except Exception:  # noqa: BLE001
            log.warning("Warm-up failed (will load lazily)", exc_info=True)

    warm_task = asyncio.create_task(_warm_heavy_stack())
    yield
    log.info("CF Sidecar shutting down...")
    state.session_active = False
    warm_task.cancel()

app = FastAPI(lifespan=lifespan)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    if not _is_authorized(websocket):
        log.warning("Rejected unauthenticated WebSocket connection")
        await websocket.close(code=1008)
        return

    await websocket.accept()
    log.info("Tauri connected via WebSocket")

    # Tell the frontend we're ready
    await send(websocket, {"type": "sidecar_ready"})

    audio_capture: Optional[AudioCapture] = None
    transcriber: Optional[DeepgramStreamer] = None
    # Full transcript of the current session, accumulated from every finalised
    # utterance (both speakers). Used to generate a summary on stop_session.
    session_transcript: list[str] = []
    # The most recent live (non-final) partial. Kept so a question asked
    # mid-sentence still sees the in-flight speech as context — without it the
    # model only gets finalised utterances and answers "nothing relevant" while
    # the relevant line is still being spoken.
    latest_partial = {"text": ""}

    def _record_partial(text: str) -> None:
        """Store the latest live partial and stream it to the UI ticker."""
        latest_partial["text"] = text
        asyncio.create_task(
            send(websocket, {"type": "transcript_partial", "text": text})
        )

    def _record_final(text: str) -> None:
        """Append a finalised utterance to the session log and notify the UI."""
        session_transcript.append(text)
        latest_partial["text"] = ""  # consumed — it's now part of the log
        if state.session_store and state.current_session_id is not None:
            try:
                state.session_store.add_utterance(state.current_session_id, text)
            except Exception:  # noqa: BLE001
                log.warning("Failed to persist utterance", exc_info=True)
        asyncio.create_task(
            send(websocket, {"type": "transcript_final", "text": text})
        )

    def _recent_conversation() -> str:
        """Answer context: the last 12 finalised utterances + the live partial."""
        lines = list(session_transcript[-12:])
        if latest_partial["text"]:
            lines.append(latest_partial["text"])
        return "\n".join(lines)

    # In-flight answer tasks, so stop_session can cancel them — otherwise an
    # answer stream still running after stop writes answer_tokens over the
    # summary view (or into the NEXT session's UI).
    answer_tasks: set[asyncio.Task] = set()
    # list_models / test_model in flight; held so they aren't garbage-collected.
    probe_tasks: set[asyncio.Task] = set()

    def _spawn_answer(question: str) -> None:
        task = asyncio.create_task(
            _handle_question(websocket, question, _recent_conversation())
        )
        answer_tasks.add(task)

        def _done(t: asyncio.Task) -> None:
            answer_tasks.discard(t)
            if not t.cancelled() and t.exception() is not None:
                # _handle_question catches its own errors; this guards the
                # fire-and-forget path against anything that escapes.
                log.error("Answer task failed", exc_info=t.exception())

        task.add_done_callback(_done)

    async def _generate_summary() -> str:
        """Summarise the session transcript via the answer model and push it
        to the UI.
        Returns the summary text ("" when skipped or failed) so the caller
        can persist it with the session row."""
        if not session_transcript or state.rag_engine is None:
            return ""
        transcript_text = "\n".join(session_transcript)
        await send(websocket, {"type": "summary_started"})
        try:
            today = datetime.now().strftime("%Y-%m-%d")
            summary = await state.rag_engine.summarize_transcript(
                transcript_text, current_date=today
            )
            await send(websocket, {
                "type": "session_summary",
                "summary": summary,
                "transcript": transcript_text,
                "utterances": len(session_transcript),
            })
            return summary
        except Exception as e:  # noqa: BLE001
            log.exception("Summary generation failed")
            await send(websocket, {
                "type": "error",
                "code": "SUMMARY_FAILED",
                "message": f"Could not generate summary: {e}",
            })
            return ""

    try:
        async for raw in websocket.iter_text():
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                # Never echo the raw payload: a malformed set_*_key message
                # would put the API key into the log (which Rust drains to
                # its own persistent log at INFO).
                log.warning("Received invalid JSON (len=%d)", len(raw))
                continue

            msg_type = msg.get("type")
            log.info(f"← {msg_type}")

            # ------------------------------------------------------------------
            if msg_type == "start_session":
                if state.session_active:
                    continue

                if not state.vault_path:
                    await send(websocket, {
                        "type": "error",
                        "code": "NO_VAULT_PATH",
                        "message": "Vault path not set. Please complete onboarding.",
                    })
                    continue

                if not state.deepgram_api_key:
                    await send(websocket, {
                        "type": "error",
                        "code": "NO_DEEPGRAM_KEY",
                        "message": "Deepgram API key not found.",
                    })
                    continue

                # Make the RAG engine query-ready. Usually a no-op here because
                # the UI prepares the index right after onboarding (prepare_index
                # below) — but if it wasn't, build it now. load_or_build LOADS the
                # persisted index when the vault is unchanged (near-instant) and
                # only REBUILDS on first run or vault change.
                if state.rag_engine is None:
                    if not await _prepare_rag_engine(websocket):
                        continue  # a typed error was already sent

                # Start audio capture + transcription. Each step is guarded so
                # any failure surfaces as a typed error event to the UI rather
                # than dying silently inside the WS exception handler below.
                # NOTE: session_active flips True only after BOTH audio and
                # Deepgram are live — setting it earlier left a hung "active"
                # state when audio failed, silently eating the user's retries.
                transcriber = DeepgramStreamer(
                    api_key=state.deepgram_api_key,
                    on_question=lambda q: _spawn_answer(q),
                    on_partial=lambda t: _record_partial(t),
                    on_final=lambda t: _record_final(t),
                    on_error=lambda m: asyncio.create_task(
                        send(websocket, {
                            "type": "error",
                            "code": "DEEPGRAM_ERROR",
                            "message": f"Transcription error: {m}",
                        })
                    ),
                )
                # Reset the transcript log for this fresh session.
                session_transcript.clear()
                audio_capture = AudioCapture(
                    device_name=state.audio_device,
                    on_audio=transcriber.feed_audio,
                    on_level=lambda level: asyncio.create_task(
                        send(websocket, {"type": "audio_level", "level": level})
                    ),
                )
                try:
                    await audio_capture.start()
                except Exception as e:
                    log.exception("Audio capture failed to start")
                    state.session_active = False
                    audio_capture = None
                    raw = str(e)
                    # PaErrorCode -9996 = paInvalidDevice — almost always
                    # means the named device exists in the list but Windows
                    # has it disabled (most common: Stereo Mix off by
                    # default on most Realtek setups).
                    if "-9996" in raw or "Invalid device" in raw:
                        friendly = (
                            "Windows can't open the loopback device. "
                            "Open Sound Settings > More sound settings > "
                            "Recording tab, right-click an empty area, "
                            "tick 'Show Disabled Devices', then enable "
                            "'Stereo Mix' (or your card's equivalent). "
                            "Restart the session afterwards."
                        )
                    else:
                        friendly = f"Could not open audio device: {raw}"
                    await send(websocket, {
                        "type": "error",
                        "code": "AUDIO_START_FAILED",
                        "message": friendly,
                    })
                    continue

                await send(websocket, {
                    "type": "audio_device_selected",
                    "device": audio_capture.selected_device_name,
                    "index": audio_capture.selected_device_index,
                    "loopback_active": audio_capture.loopback_active,
                    "mic_active": audio_capture.mic_active,
                })
                # Dual-source always tries to capture the microphone too, so the
                # only thing worth warning about is system audio (the other
                # party's voice) being unavailable — i.e. no working loopback.
                if not audio_capture.loopback_active:
                    await send(websocket, {
                        "type": "error",
                        "code": "LOOPBACK_UNAVAILABLE",
                        "message": (
                            "System audio (the other person's voice) isn't being "
                            "captured — only your microphone. Make sure your call "
                            "plays through the default output device, or enable "
                            "Stereo Mix in Windows Sound > Recording (right-click "
                            "> Show Disabled Devices), then restart the session."
                        ),
                    })

                try:
                    await transcriber.connect(language=state.language)
                except Exception as e:
                    log.exception("Deepgram connect failed")
                    state.session_active = False
                    if audio_capture:
                        await audio_capture.stop()
                    audio_capture = None
                    transcriber = None
                    await send(websocket, {
                        "type": "error",
                        "code": "DEEPGRAM_CONNECT_FAILED",
                        "message": str(e),
                    })
                    continue

                # Both audio and STT are live — NOW the session is active.
                state.session_active = True
                await send(websocket, {"type": "deepgram_connected"})
                # Watchdog — after 5s, if we haven't seen any audio frames,
                # the user is almost certainly not playing any audio yet OR
                # the wrong device opened. Tell them.
                asyncio.create_task(
                    _audio_frame_watchdog(websocket, audio_capture, 5.0)
                )
                # Separately: frames may flow (mic works) while the call-audio
                # loopback channel opened but stays silent. Catch that one-sided
                # capture and tell the user, instead of transcribing only them.
                asyncio.create_task(
                    _loopback_silence_watchdog(
                        websocket, audio_capture, _LOOPBACK_SILENCE_DELAY
                    )
                )
                # Open a session row in the local history DB (never fatal).
                store = _get_store()
                if store is not None:
                    try:
                        state.current_session_id = store.start_session(
                            state.vault_path or ""
                        )
                    except Exception:  # noqa: BLE001
                        log.warning("Failed to start session row", exc_info=True)
                        state.current_session_id = None
                log.info("Session started")

            # ------------------------------------------------------------------
            elif msg_type == "manual_question":
                query_text = msg.get("text")
                if query_text and state.session_active:
                    # Call content stays out of INFO — Rust drains these logs
                    # in production. DEBUG keeps the text for local diagnosis.
                    log.info("Manual question received (%d chars)", len(query_text))
                    log.debug("Manual question: %r", query_text)
                    _spawn_answer(query_text)

            # ------------------------------------------------------------------
            elif msg_type == "stop_session":
                state.session_active = False
                # Cancel any in-flight answer streams BEFORE the summary, so
                # stray answer_tokens can't land on the summary view.
                for task in list(answer_tasks):
                    task.cancel()
                answer_tasks.clear()
                if transcriber:
                    await transcriber.disconnect()
                    transcriber = None
                if audio_capture:
                    await audio_capture.stop()
                    audio_capture = None
                log.info("Session stopped (%d utterances)", len(session_transcript))
                # Summarise what was discussed, then clear the log.
                summary_text = await _generate_summary()
                if state.session_store and state.current_session_id is not None:
                    try:
                        state.session_store.end_session(
                            state.current_session_id, summary_text
                        )
                    except Exception:  # noqa: BLE001
                        log.warning("Failed to close session row", exc_info=True)
                state.current_session_id = None
                session_transcript.clear()

            # ------------------------------------------------------------------
            elif msg_type == "set_vault_path":
                # The ONE place the vault root is established — everything that
                # walks the disk (vault_tree, vault_stats, indexing) is confined
                # to whatever this sets. Reject anything that isn't a real path
                # string; no filesystem probe here, since isdir() on a hung
                # network vault would stall the live audio event loop.
                new_path = msg.get("path")
                if not isinstance(new_path, str) or not new_path.strip():
                    log.warning("Ignored set_vault_path with a non-path value")
                    continue
                state.vault_path = new_path
                state.rag_engine = None  # Force re-index on next prepare/session
                log.info("Vault path set: %s", state.vault_path)

            elif msg_type == "set_audio_device":
                state.audio_device = msg.get("device")
                log.info(f"Audio device set: {state.audio_device}")

            elif msg_type == "set_language":
                # Applies to the NEXT session start (Deepgram language is fixed
                # for the lifetime of a streaming connection).
                state.language = msg.get("language") or "multi"
                log.info(f"STT language set: {state.language}")

            elif msg_type == "set_deepgram_key":
                state.deepgram_api_key = msg.get("key")

            elif msg_type == "set_llm_config":
                try:
                    state.llm_client = await _new_llm_client(llm.parse_settings(msg))
                except llm.LlmError as e:
                    state.llm_client = None
                    await send(websocket, {
                        "type": "error",
                        "code": "LLM_CONFIG",
                        "message": str(e),
                    })
                if state.rag_engine:
                    state.rag_engine.llm = state.llm_client

            elif msg_type in ("list_models", "test_model"):
                probe = asyncio.create_task(_run_provider_probe(websocket, msg))
                probe_tasks.add(probe)
                probe.add_done_callback(probe_tasks.discard)

            # ------------------------------------------------------------------
            elif msg_type == "list_sessions":
                store = _get_store()
                if store is None:
                    await send(websocket, {
                        "type": "error",
                        "code": "SESSION_STORE_FAILED",
                        "message": "Session history is unavailable.",
                    })
                    continue
                try:
                    limit = int(msg.get("limit", 20))
                    sessions = await asyncio.to_thread(store.list_sessions, limit)
                    await send(websocket, {"type": "sessions", "sessions": sessions})
                except Exception as e:  # noqa: BLE001
                    log.exception("list_sessions failed")
                    await send(websocket, {
                        "type": "error",
                        "code": "SESSION_STORE_FAILED",
                        "message": f"Could not load session history: {e}",
                    })

            elif msg_type == "get_session":
                store = _get_store()
                session_id = msg.get("id")
                if store is None or not isinstance(session_id, int):
                    await send(websocket, {
                        "type": "error",
                        "code": "SESSION_STORE_FAILED",
                        "message": "Session history is unavailable.",
                    })
                    continue
                try:
                    detail = await asyncio.to_thread(store.get_session, session_id)
                    await send(websocket, {
                        "type": "session_detail",
                        "session": detail,  # null when the id doesn't exist
                    })
                except Exception as e:  # noqa: BLE001
                    log.exception("get_session failed")
                    await send(websocket, {
                        "type": "error",
                        "code": "SESSION_STORE_FAILED",
                        "message": f"Could not load session: {e}",
                    })

            elif msg_type == "vault_stats":
                # Authoritative index stats for the Vault browser — what the
                # engine will actually answer from. Read off disk, so it works
                # without an active session. Never fatal: on any failure report
                # "not indexed" rather than erroring the browser.
                # Confined to the configured vault root — see _vault_scoped_path.
                vault_path = _vault_scoped_path(msg.get("path"))
                if vault_path is None:
                    await send(websocket, {
                        "type": "vault_stats",
                        "vault_path": "",
                        "indexed": False,
                        "notes": 0,
                        "chunks": None,
                        "indexed_at": None,
                    })
                    continue
                try:
                    rag = await _import_heavy("rag_engine")
                    stats = await asyncio.to_thread(rag.index_stats, vault_path)
                except Exception:  # noqa: BLE001
                    log.exception("vault_stats failed")
                    stats = {
                        "vault_path": vault_path,
                        "indexed": False,
                        "notes": 0,
                        "chunks": None,
                        "indexed_at": None,
                    }
                await send(websocket, {"type": "vault_stats", **stats})

            elif msg_type == "prepare_index":
                # Proactive index build, fired by the UI right after onboarding
                # so the FIRST session doesn't stall on a 20-30s embed before a
                # call. No audio, no Deepgram needed. Idempotent (no-op if the
                # engine is already built) and never runs mid-session.
                if not state.session_active:
                    await _prepare_rag_engine(
                        websocket, _make_progress_emitter(websocket)
                    )

            elif msg_type == "list_audio_devices":
                # Device enumeration for the onboarding/settings picker.
                # soundcard touches WASAPI/COM — run off-loop. Never fatal:
                # an empty list keeps the manual text field usable.
                try:
                    devices = await asyncio.to_thread(list_devices)
                except Exception:  # noqa: BLE001
                    log.exception("list_audio_devices failed")
                    devices = []
                await send(websocket, {"type": "audio_devices", "devices": devices})

            elif msg_type == "vault_tree":
                # Folder/notes tree for the Vault browser. Served here (not by
                # the webview's fs plugin — default-deny) so the browser shows
                # the same pruned universe of notes the index sees. The whole
                # job INCLUDING the isdir probe runs on a worker thread: on a
                # hung network drive isdir alone can block for seconds, and
                # this event loop carries the live audio path. Never fatal:
                # ok=False renders the "browser unavailable" state.
                # Confined to the configured vault root — see _vault_scoped_path.
                scoped = _vault_scoped_path(msg.get("path"))
                if scoped is None:
                    await send(websocket, {
                        "type": "vault_tree",
                        "vault_path": "",
                        "ok": False,
                        "folders": [],
                    })
                    continue
                vault_path = scoped

                def _tree_job(path: str) -> tuple[bool, list]:
                    if not path or not os.path.isdir(path):
                        return False, []
                    return True, vp.vault_tree(path)

                try:
                    vp = await _import_heavy("vault_parser")
                    ok, folders = await asyncio.to_thread(_tree_job, vault_path)
                except Exception:  # noqa: BLE001
                    log.exception("vault_tree failed")
                    ok, folders = False, []
                await send(websocket, {
                    "type": "vault_tree",
                    "vault_path": vault_path,
                    "ok": ok,
                    "folders": folders,
                })

            elif msg_type == "validate_keys":
                dg_key = msg.get("deepgram", state.deepgram_api_key)
                dg_res = await asyncio.to_thread(validate_deepgram, dg_key)
                await send(websocket, {
                    "type": "keys_validated",
                    "deepgram": dg_res.state,
                    "deepgram_code": dg_res.code,
                })

    except WebSocketDisconnect:
        log.info("Tauri disconnected")
    except Exception as e:
        log.exception(f"WebSocket error: {e}")
    finally:
        state.session_active = False
        if transcriber:
            await transcriber.disconnect()
        if audio_capture:
            await audio_capture.stop()


async def _audio_frame_watchdog(
    websocket: WebSocket, capture: "AudioCapture", delay: float
) -> None:
    """If no audio frames arrived within `delay`, warn the UI."""
    start = capture.frame_count
    await asyncio.sleep(delay)
    if not state.session_active:
        return
    if capture.frame_count <= start:
        await send(websocket, {
            "type": "error",
            "code": "NO_AUDIO_FRAMES",
            "message": (
                f"No audio captured in {delay:.0f}s from "
                f"'{capture.selected_device_name}'. Play any audio (a YouTube "
                "tab, a meeting) and check Windows Sound > Recording shows "
                "this device with a moving level meter."
            ),
        })


# Loopback-silence watchdog tuning. The check is asymmetric on purpose: it
# fires only when the mic clearly had speech but the call-audio channel stayed
# flat — that asymmetry is what distinguishes a routing problem from "nobody
# has spoken yet" (where both channels are quiet).
_LOOPBACK_SILENCE_DELAY = 30.0
_LOOPBACK_SILENT_RMS = 0.001   # loopback essentially digital silence
_MIC_SIGNAL_RMS = 0.01         # mic carried real speech, not just room noise


async def _loopback_silence_watchdog(
    websocket: WebSocket, capture: "AudioCapture", delay: float
) -> None:
    """Warn when the call-audio (loopback) channel opened but never carried
    sound, while the mic clearly did — i.e. only one side of the call is being
    captured. Fires once; advisory and dismissible."""
    await asyncio.sleep(delay)
    if not state.session_active or not capture.loopback_active:
        return
    if (
        capture.loopback_peak_rms < _LOOPBACK_SILENT_RMS
        and capture.primary_peak_rms > _MIC_SIGNAL_RMS
    ):
        await send(websocket, {
            "type": "error",
            "code": "SYSTEM_AUDIO_SILENT",
            "message": (
                "Only your microphone is being captured — the call audio (the "
                "other person's voice) isn't coming through. Make sure the call "
                "plays through your default Windows output device, or enable "
                "Stereo Mix in Sound > Recording, then restart the session."
            ),
        })


_FIXED_IN_SETTINGS = frozenset({"auth", "model_not_found", "bad_settings"})


async def _run_provider_probe(websocket: WebSocket, msg: dict) -> None:
    kind = msg.get("type")
    reply: dict = {
        "type": "models_listed" if kind == "list_models" else "model_tested",
        "request_id": msg.get("request_id"),
    }
    try:
        settings = llm.parse_settings(msg)
        if kind == "list_models":
            found = await llm.list_models(settings)
            reply.update(
                ok=True,
                models=[{"id": m.id, "label": m.label} for m in found.models],
                recommended={
                    "live": found.recommended_live,
                    "summary": found.recommended_summary,
                },
            )
        else:
            model = str(msg.get("model") or "").strip()
            if not model:
                raise llm.LlmError("bad_settings", "Pick a model first.")
            client = await _new_llm_client(settings)
            try:
                speed = await llm.measure_speed(client, model)
            finally:
                await client.aclose()
            reply.update(ok=True, ttft_ms=speed.ttft_ms, total_ms=speed.total_ms)
    except llm.LlmError as e:
        reply.update(ok=False, error_code=e.code, message=str(e))
    except Exception:
        log.exception("%s failed", kind)
        reply.update(
            ok=False,
            error_code="provider_error",
            message="Something went wrong talking to the provider. Try again.",
        )
    await send(websocket, reply)


async def _handle_question(
    websocket: WebSocket, question: str, conversation: str = ""
) -> None:
    """Called when Deepgram signals a full question has been spoken.

    `conversation` is the recent transcript so the engine can answer questions
    about the live call (not just the vault)."""
    log.info("Question detected (%d words)", len(question.split()))
    log.debug("Question: %r", question)
    await send(websocket, {"type": "question_detected", "text": question})

    if not state.rag_engine:
        await send(websocket, {
            "type": "error",
            "code": "NO_INDEX",
            "message": "RAG index not ready.",
        })
        return

    sources: list[str] = []
    answer_parts: list[str] = []
    try:
        async for token, src_list in state.rag_engine.stream_answer(question, conversation):
            answer_parts.append(token)
            await send(websocket, {"type": "answer_token", "token": token})
            if src_list:
                sources = src_list
    except llm.LlmError as e:
        message = str(e)
        if e.code in _FIXED_IN_SETTINGS:
            message += " Change it in Settings > Answers."
        await send(websocket, {
            "type": "error",
            "code": "LLM_ERROR",
            "reason": e.code,
            "message": message,
        })
        return
    except Exception as e:
        log.exception(f"RAG/LLM error: {e}")
        await send(websocket, {
            "type": "error",
            "code": "LLM_ERROR",
            "message": str(e),
        })
        return

    # Counts at INFO; the assembled answer TEXT only at DEBUG — call content
    # must not land in production logs (Rust drains INFO). For stream-handling
    # bugs (fluent here, broken in UI = frontend bug) run with debug logging.
    answer_text = "".join(answer_parts)
    log.info("Answer complete (%d tokens, %d chars)", len(answer_parts), len(answer_text))
    log.debug("Answer text: %s", answer_text)
    if state.session_store and state.current_session_id is not None:
        try:
            state.session_store.add_answer(
                state.current_session_id, question, answer_text, sources
            )
        except Exception:  # noqa: BLE001
            log.warning("Failed to persist answer", exc_info=True)
    await send(websocket, {"type": "answer_done", "sources": sources})


def _make_progress_emitter(websocket: WebSocket):
    """Build an on_progress(done, total) callback that streams `indexing_progress`
    to the UI. The RAG build runs on a worker thread, so the callback marshals
    back to this event loop before touching the socket."""
    loop = asyncio.get_running_loop()

    def emit(done: int, total: int) -> None:
        pct = round(100 * done / total) if total else 0
        loop.call_soon_threadsafe(
            lambda: asyncio.create_task(
                send(websocket, {
                    "type": "indexing_progress",
                    "done": done,
                    "total": total,
                    "pct": pct,
                })
            )
        )

    return emit


async def _prepare_rag_engine(websocket: WebSocket, on_progress=None) -> bool:
    """Make `state.rag_engine` query-ready for the current vault. Idempotent:
    returns True immediately if already built. Sends indexing_started, optional
    indexing_progress ticks, then indexing_done — or a typed error. Shared by
    `start_session` and the proactive `prepare_index` message."""
    if state.rag_engine is not None:
        return True
    if not state.vault_path:
        await send(websocket, {
            "type": "error",
            "code": "NO_VAULT_PATH",
            "message": "Vault path not set. Please complete onboarding.",
        })
        return False

    await send(websocket, {"type": "indexing_started"})
    try:
        rag = await _import_heavy("rag_engine")
        vp = await _import_heavy("vault_parser")
        parser = vp.ObsidianVaultParser(state.vault_path)
        # Construction loads the embedding model when the warm-up hasn't
        # finished yet — keep that off the event loop.
        engine = await asyncio.to_thread(
            rag.CFRagEngine, llm=state.llm_client
        )
        rebuilt = await engine.load_or_build(
            state.vault_path, parser, on_progress=on_progress
        )
        state.rag_engine = engine
        log.info(
            "RAG index ready (%s)",
            "rebuilt" if rebuilt else "loaded from cache",
        )
        await send(websocket, {"type": "indexing_done"})
        return True
    except Exception as e:
        log.exception("Failed to prepare RAG index")
        state.rag_engine = None
        await send(websocket, {
            "type": "error",
            "code": "INDEX_BUILD_FAILED",
            "message": str(e),
        })
        return False


def _vault_scoped_path(requested: object) -> Optional[str]:
    """Resolve a caller-supplied vault path against the configured vault root.

    Returns the path to walk, or None when the request must be refused.

    Why: without this, `vault_tree` and `vault_stats` walk any path handed to
    them, which is a directory-enumeration primitive over everything the user
    can read. Pair it with `set_vault_path` + `prepare_index` + a question and
    it becomes content exfiltration — the engine will happily embed an
    arbitrary directory and read it back out as answers.

    Callers render None as their existing "unavailable" state (vault_stats:
    indexed=False, vault_tree: ok=False) rather than a new error code. A
    hostile client learns nothing; the real UI, which only ever sends the vault
    path it just configured, is unaffected.

    Comparison is textual (abspath + normcase, no filesystem I/O) on purpose:
    this runs on the event loop that carries the live audio path, and a
    realpath() against a hung network vault would stall it. A symlink INSIDE
    the vault pointing out of it is therefore not caught — that requires the
    user to have planted it in their own vault, which is not this threat.
    """
    root = state.vault_path
    if not root:
        return None
    if requested is None or requested == "":
        return root
    if not isinstance(requested, str):
        return None

    def _norm(p: str) -> str:
        return os.path.normcase(os.path.normpath(os.path.abspath(p)))

    norm_root = _norm(root)
    norm_req = _norm(requested)
    if norm_req == norm_root or norm_req.startswith(norm_root + os.sep):
        return requested

    log.warning("Refused vault path outside the configured vault root")
    return None


async def send(ws: WebSocket, payload: dict) -> None:
    """Helper — send JSON to the frontend."""
    try:
        await ws.send_text(json.dumps(payload))
    except (WebSocketDisconnect, RuntimeError):
        pass  # Client disconnected / socket already closed (Starlette raises RuntimeError)
    except Exception:
        # Anything else (e.g. a non-serialisable payload) is a real bug —
        # never swallow it silently.
        log.warning("send() failed for %s", payload.get("type"), exc_info=True)


# Origin allowlist for the WebSocket handshake. Browsers ALWAYS send Origin on
# a WS handshake and page JS cannot forge it, so an unrecognised origin means a
# web page is calling us — reject it regardless of the token. Non-browser
# clients (the CI smoke test, ws_probe.py, curl) send no Origin at all; those
# fall through to the token check, which is the real gate.
_ALLOWED_WS_ORIGINS = frozenset(
    {
        "tauri://localhost",       # macOS / Linux webview
        "http://tauri.localhost",  # Windows webview (WebView2)
        "https://tauri.localhost",
        "http://localhost:1420",   # `npm run tauri dev` (Vite devUrl)
        "http://127.0.0.1:1420",
    }
)


def _origin_allowed(websocket: WebSocket) -> bool:
    origin = websocket.headers.get("origin")
    if not origin:
        return True  # non-browser client — the token check still applies
    return origin in _ALLOWED_WS_ORIGINS


def _is_authorized(websocket: WebSocket) -> bool:
    """Gate the WebSocket. Two independent checks, both must pass.

    1. **Origin** — WS handshakes are exempt from same-origin policy, so
       without this any site the user happens to be browsing could open a
       socket to 127.0.0.1:8765.
    2. **Token** — the per-launch UUID Tauri passes as CF_SIDECAR_TOKEN,
       compared in constant time.

    FAILS CLOSED. A missing token refuses every connection rather than waving
    them through: this process holds the vault index, every stored call
    transcript, and both API keys, so "the env var didn't propagate" must not
    silently unlock the only door. Set CF_ALLOW_INSECURE_WS=1 to run token-less
    for local development (uvicorn standalone, benchmarks).
    """
    if not _origin_allowed(websocket):
        log.warning(
            "Rejected WebSocket from disallowed origin %r",
            websocket.headers.get("origin"),
        )
        return False

    expected = state.sidecar_token
    if not expected:
        if state.allow_insecure_ws:
            log.warning(
                "CF_SIDECAR_TOKEN unset and CF_ALLOW_INSECURE_WS is on — "
                "accepting UNAUTHENTICATED connections. Never ship this."
            )
            return True
        log.error(
            "CF_SIDECAR_TOKEN is not set — refusing all connections. Tauri "
            "sets it automatically; for standalone runs set it yourself or "
            "use CF_ALLOW_INSECURE_WS=1."
        )
        return False

    supplied = websocket.query_params.get("token")
    if not supplied:
        return False

    return secrets.compare_digest(supplied, expected)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
FORCED_EXIT_AFTER_SEC = 5


def exit_when_parent_closes_stdin(server: uvicorn.Server) -> None:
    """Shut down once the app that launched us is gone.

    The Tauri shell holds the write end of our stdin for its whole life, so
    EOF means it exited, cleanly or not. Without this the sidecar outlives the
    app and the next launch can't bind port 8765.
    """
    if sys.stdin is None:
        log.warning("No stdin; the sidecar won't exit with the app")
        return

    def watch() -> None:
        try:
            sys.stdin.buffer.read()
        except (OSError, ValueError):
            pass
        log.info("App exited (stdin closed); shutting down")
        server.should_exit = True
        time.sleep(FORCED_EXIT_AFTER_SEC)
        log.warning("Graceful shutdown stalled; exiting now")
        os._exit(0)

    threading.Thread(target=watch, name="parent-watch", daemon=True).start()


if __name__ == "__main__":
    # Pass the app object directly (NOT the "main:app" string) so the
    # binary works both as `python main.py` and as a frozen PyInstaller
    # bundle. The string form needs `main` to be importable from
    # sys.path, which it isn't inside the bundle.
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=8765,
            log_level="info",
            ws="websockets",
        )
    )
    if os.environ.get("CF_EXIT_WITH_PARENT") == "1":
        exit_when_parent_closes_stdin(server)
    server.run()
