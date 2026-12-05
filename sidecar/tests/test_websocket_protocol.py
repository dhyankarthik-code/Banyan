"""
Smoke test for the Tauri <-> Sidecar WebSocket protocol.

Goal: lock the message contract so future refactors don't silently break IPC.
Covers:
  - sidecar accepts an authenticated connection and emits `sidecar_ready`
  - the auth gate FAILS CLOSED: no token configured means no connection
  - CF_ALLOW_INSECURE_WS is the only way to run token-less
  - browser origins that aren't the Tauri webview are rejected
  - unknown message types are tolerated (no disconnect, no crash)
  - `set_vault_path` updates state without raising, and rejects non-paths
  - `start_session` without a vault path emits an `error` with code `NO_VAULT_PATH`
  - `start_session` without a Deepgram key emits `error` with code `NO_DEEPGRAM_KEY`
  - `vault_stats` for an unindexed vault returns `indexed: False` with empty counts
  - `vault_tree` returns the pruned folder tree; missing vault reports ok=False
  - both vault messages refuse paths outside the configured vault root

These tests exercise main.py's WebSocket handler in-process via the FastAPI
TestClient, so audio capture and Deepgram are never actually started.

Every test connects through the real auth path (`_connect` appends the token)
rather than disabling it — the gate is load-bearing enough that the contract
tests should be proving it works, not routing around it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

# Make `sidecar/` importable when tests run from the repo root.
SIDECAR_DIR = Path(__file__).resolve().parent.parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from main import app, state  # noqa: E402

TEST_TOKEN = "test-token"


@pytest.fixture(autouse=True)
def reset_state() -> None:
    """Reset module-level AppState between tests."""
    state.vault_path = None
    state.audio_device = None
    state.deepgram_api_key = None
    state.llm_client = None
    state.sidecar_token = TEST_TOKEN
    state.allow_insecure_ws = False
    state.rag_engine = None
    state.session_active = False
    yield
    state.session_active = False


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def _connect(client: TestClient, token: str = TEST_TOKEN, **kwargs):
    """Open an authenticated WS the way the Tauri frontend does."""
    return client.websocket_connect(f"/ws?token={token}", **kwargs)


def _recv_json(ws) -> dict:
    return json.loads(ws.receive_text())


# ---------------------------------------------------------------------------
# Auth gate
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_sidecar_emits_ready_on_connect(client: TestClient) -> None:
    with _connect(client) as ws:
        msg = _recv_json(ws)
        assert msg == {"type": "sidecar_ready"}


@pytest.mark.unit
def test_sidecar_rejects_missing_token_when_required(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws"):
            pass

    assert exc.value.code == 1008


@pytest.mark.unit
def test_sidecar_rejects_wrong_token(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect) as exc:
        with _connect(client, token="not-the-token"):
            pass

    assert exc.value.code == 1008


@pytest.mark.unit
def test_auth_fails_closed_when_no_token_configured(client: TestClient) -> None:
    # The regression this locks: `if not expected: return True` used to wave
    # every connection through whenever CF_SIDECAR_TOKEN failed to propagate,
    # exposing transcripts and both API keys to anything on the machine.
    state.sidecar_token = None
    state.allow_insecure_ws = False

    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws"):
            pass

    assert exc.value.code == 1008


@pytest.mark.unit
def test_insecure_opt_in_allows_tokenless_connection(client: TestClient) -> None:
    # The documented dev escape hatch (uvicorn standalone, benchmarks) — and
    # the ONLY way to reach an unauthenticated socket.
    state.sidecar_token = None
    state.allow_insecure_ws = True

    with client.websocket_connect("/ws") as ws:
        assert _recv_json(ws) == {"type": "sidecar_ready"}


@pytest.mark.unit
def test_rejects_foreign_browser_origin(client: TestClient) -> None:
    # WS handshakes are exempt from same-origin policy, so a page the user is
    # browsing can reach 127.0.0.1. Browsers can't forge Origin — reject it
    # even when the token is correct.
    with pytest.raises(WebSocketDisconnect) as exc:
        with _connect(client, headers={"origin": "https://evil.example"}):
            pass

    assert exc.value.code == 1008


@pytest.mark.unit
def test_accepts_tauri_webview_origin(client: TestClient) -> None:
    with _connect(client, headers={"origin": "http://tauri.localhost"}) as ws:
        assert _recv_json(ws) == {"type": "sidecar_ready"}


# ---------------------------------------------------------------------------
# Message contract
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_unknown_message_type_does_not_crash(client: TestClient) -> None:
    with _connect(client) as ws:
        _recv_json(ws)  # consume sidecar_ready
        ws.send_text(json.dumps({"type": "wat", "foo": 1}))
        # Follow up with start_session — without a vault path the sidecar
        # echoes back NO_VAULT_PATH. Receiving that proves the unknown
        # message before it was tolerated and the handler is still alive.
        ws.send_text(json.dumps({"type": "start_session"}))
        msg = _recv_json(ws)
        assert msg["type"] == "error"
        assert msg["code"] == "NO_VAULT_PATH"


@pytest.mark.unit
def test_set_vault_path_invalidates_rag_engine(client: TestClient) -> None:
    state.rag_engine = object()  # placeholder non-None
    with _connect(client) as ws:
        _recv_json(ws)
        ws.send_text(json.dumps({"type": "set_vault_path", "path": "/v"}))
        # Round-trip: send another known message so we know the prior was processed.
        ws.send_text(json.dumps({"type": "set_audio_device", "device": "Stereo Mix"}))
    assert state.vault_path == "/v"
    assert state.rag_engine is None
    assert state.audio_device == "Stereo Mix"


@pytest.mark.unit
def test_set_vault_path_ignores_non_path_values(client: TestClient) -> None:
    # set_vault_path is the only place the walk root is established, so a
    # non-string (or blank) value must not become the root.
    state.vault_path = "/original"
    with _connect(client) as ws:
        _recv_json(ws)
        ws.send_text(json.dumps({"type": "set_vault_path", "path": {"evil": 1}}))
        ws.send_text(json.dumps({"type": "set_vault_path", "path": "   "}))
        ws.send_text(json.dumps({"type": "set_audio_device", "device": "x"}))
    assert state.vault_path == "/original"


@pytest.mark.unit
def test_start_session_without_vault_path_emits_error(client: TestClient) -> None:
    state.deepgram_api_key = "dg_test"
    with _connect(client) as ws:
        _recv_json(ws)  # sidecar_ready
        ws.send_text(json.dumps({"type": "start_session"}))
        msg = _recv_json(ws)
        assert msg["type"] == "error"
        assert msg["code"] == "NO_VAULT_PATH"


@pytest.mark.unit
def test_start_session_without_deepgram_key_emits_error(client: TestClient) -> None:
    state.vault_path = "/v"
    state.deepgram_api_key = None
    with _connect(client) as ws:
        _recv_json(ws)  # sidecar_ready
        ws.send_text(json.dumps({"type": "start_session"}))
        msg = _recv_json(ws)
        assert msg["type"] == "error"
        assert msg["code"] == "NO_DEEPGRAM_KEY"


_GROQ_CONFIG = {
    "provider": "groq",
    "base_url": "",
    "api_key": "gsk-test",
    "live_model": "llama-3.1-8b-instant",
    "summary_model": "",
}


@pytest.mark.unit
def test_set_llm_config_builds_the_answer_client(client: TestClient) -> None:
    with _connect(client) as ws:
        _recv_json(ws)
        ws.send_text(json.dumps({"type": "set_llm_config", **_GROQ_CONFIG}))
        ws.send_text(json.dumps({"type": "set_audio_device", "device": "loopback"}))
    settings = state.llm_client.settings
    assert settings.base_url == "https://api.groq.com/openai/v1"
    assert settings.summary_model == "llama-3.1-8b-instant"


@pytest.mark.unit
def test_set_llm_config_rejects_a_bad_config_and_clears_the_client(client: TestClient) -> None:
    with _connect(client) as ws:
        _recv_json(ws)
        ws.send_text(json.dumps({"type": "set_llm_config", **_GROQ_CONFIG, "api_key": ""}))
        msg = _recv_json(ws)
    assert msg["type"] == "error"
    assert msg["code"] == "LLM_CONFIG"
    assert state.llm_client is None


@pytest.mark.unit
def test_list_models_replies_with_models_and_recommendations(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import llm

    async def fake_list(settings):
        assert settings.provider == "groq"
        return llm.ModelList(
            models=[llm.ModelInfo("llama-3.1-8b-instant", "llama-3.1-8b-instant", 0)],
            recommended_live="llama-3.1-8b-instant",
            recommended_summary=None,
        )

    monkeypatch.setattr(llm, "list_models", fake_list)
    with _connect(client) as ws:
        _recv_json(ws)
        ws.send_text(json.dumps({"type": "list_models", "request_id": 7, **_GROQ_CONFIG}))
        msg = _recv_json(ws)

    assert msg == {
        "type": "models_listed",
        "request_id": 7,
        "ok": True,
        "models": [{"id": "llama-3.1-8b-instant", "label": "llama-3.1-8b-instant"}],
        "recommended": {"live": "llama-3.1-8b-instant", "summary": None},
    }


@pytest.mark.unit
def test_list_models_reports_provider_errors_by_code(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import llm

    async def rejected(_settings):
        raise llm.LlmError("auth", "Groq rejected this key.")

    monkeypatch.setattr(llm, "list_models", rejected)
    with _connect(client) as ws:
        _recv_json(ws)
        ws.send_text(json.dumps({"type": "list_models", "request_id": 8, **_GROQ_CONFIG}))
        msg = _recv_json(ws)

    assert msg["ok"] is False
    assert msg["error_code"] == "auth"
    assert msg["request_id"] == 8


@pytest.mark.unit
def test_test_model_reports_first_token_latency(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import llm

    async def fake_speed(_client, model):
        assert model == "llama-3.1-8b-instant"
        return llm.SpeedResult(ttft_ms=240, total_ms=310)

    monkeypatch.setattr(llm, "measure_speed", fake_speed)
    with _connect(client) as ws:
        _recv_json(ws)
        ws.send_text(json.dumps({
            "type": "test_model", "request_id": 9,
            "model": "llama-3.1-8b-instant", **_GROQ_CONFIG,
        }))
        msg = _recv_json(ws)

    assert msg == {
        "type": "model_tested", "request_id": 9, "ok": True,
        "ttft_ms": 240, "total_ms": 310,
    }
    assert state.llm_client is None, "a speed test must not change the saved config"


@pytest.mark.unit
def test_list_audio_devices_returns_enumeration(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The picker message returns whatever audio.list_devices() reports —
    # patched here so the test never touches real WASAPI/COM.
    import main as main_module

    fake = [
        {"index": "0", "name": "Speakers (loopback)", "channels": 2,
         "sample_rate": 48000, "loopback": True},
        {"index": "1", "name": "Mic", "channels": 2,
         "sample_rate": 48000, "loopback": False},
    ]
    monkeypatch.setattr(main_module, "list_devices", lambda: fake)

    with _connect(client) as ws:
        _recv_json(ws)  # sidecar_ready
        ws.send_text(json.dumps({"type": "list_audio_devices"}))
        msg = _recv_json(ws)

    assert msg["type"] == "audio_devices"
    assert msg["devices"] == fake


# ---------------------------------------------------------------------------
# Vault browser — confined to the configured vault root
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_vault_tree_returns_pruned_folder_tree(
    client: TestClient, tmp_path: Path
) -> None:
    # The tree groups notes by top-level folder, sorts the vault root last,
    # and prunes junk dirs — same universe of notes the index sees.
    (tmp_path / "Projects").mkdir()
    (tmp_path / "Projects" / "alpha.md").write_text("# a", encoding="utf-8")
    (tmp_path / "root-note.md").write_text("# r", encoding="utf-8")
    (tmp_path / ".obsidian").mkdir()
    (tmp_path / ".obsidian" / "junk.md").write_text("x", encoding="utf-8")
    # Not a note the index ingests (.md only) — must not appear in the tree.
    (tmp_path / "Projects" / "ignored.markdown").write_text("x", encoding="utf-8")

    state.vault_path = str(tmp_path)

    with _connect(client) as ws:
        _recv_json(ws)  # sidecar_ready
        ws.send_text(json.dumps({"type": "vault_tree", "path": str(tmp_path)}))
        msg = _recv_json(ws)

    assert msg["type"] == "vault_tree"
    assert msg["ok"] is True
    folders = {f["name"]: f["notes"] for f in msg["folders"]}
    assert folders["Projects"] == ["alpha.md"]
    assert folders["Vault root"] == ["root-note.md"]
    assert ".obsidian" not in folders
    # Vault root sorts last, named folders alphabetical before it.
    assert [f["name"] for f in msg["folders"]] == ["Projects", "Vault root"]


@pytest.mark.unit
def test_vault_tree_walks_subfolder_of_configured_root(
    client: TestClient, tmp_path: Path
) -> None:
    # Confinement allows descendants — a subfolder request is legitimate.
    sub = tmp_path / "Projects"
    sub.mkdir()
    (sub / "alpha.md").write_text("# a", encoding="utf-8")
    state.vault_path = str(tmp_path)

    with _connect(client) as ws:
        _recv_json(ws)
        ws.send_text(json.dumps({"type": "vault_tree", "path": str(sub)}))
        msg = _recv_json(ws)

    assert msg["ok"] is True


@pytest.mark.unit
def test_vault_tree_missing_vault_reports_not_ok(
    client: TestClient, tmp_path: Path
) -> None:
    # A configured-but-nonexistent vault must not error the browser —
    # ok=False renders the "browser unavailable" state instead.
    gone = str(tmp_path / "no-such-dir")
    state.vault_path = gone

    with _connect(client) as ws:
        _recv_json(ws)  # sidecar_ready
        ws.send_text(json.dumps({"type": "vault_tree", "path": gone}))
        msg = _recv_json(ws)

    assert msg["type"] == "vault_tree"
    assert msg["ok"] is False
    assert msg["folders"] == []


@pytest.mark.unit
def test_vault_tree_refuses_path_outside_vault(
    client: TestClient, tmp_path: Path
) -> None:
    # The finding this locks: vault_tree used to walk ANY path, making it a
    # directory-enumeration primitive over everything the user can read.
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("# n", encoding="utf-8")
    outside = tmp_path / "secrets"
    outside.mkdir()
    (outside / "private.md").write_text("# p", encoding="utf-8")

    state.vault_path = str(vault)

    with _connect(client) as ws:
        _recv_json(ws)
        ws.send_text(json.dumps({"type": "vault_tree", "path": str(outside)}))
        msg = _recv_json(ws)

    assert msg["type"] == "vault_tree"
    assert msg["ok"] is False
    assert msg["folders"] == []
    assert msg["vault_path"] == ""


@pytest.mark.unit
def test_vault_tree_refuses_traversal_out_of_vault(
    client: TestClient, tmp_path: Path
) -> None:
    # A prefix-match confinement check would let "vault/../secrets" through;
    # normpath before comparing is what stops it.
    vault = tmp_path / "vault"
    vault.mkdir()
    outside = tmp_path / "secrets"
    outside.mkdir()
    (outside / "private.md").write_text("# p", encoding="utf-8")

    state.vault_path = str(vault)
    traversal = str(vault / ".." / "secrets")

    with _connect(client) as ws:
        _recv_json(ws)
        ws.send_text(json.dumps({"type": "vault_tree", "path": traversal}))
        msg = _recv_json(ws)

    assert msg["ok"] is False
    assert msg["folders"] == []


@pytest.mark.unit
def test_vault_tree_refuses_when_no_vault_configured(client: TestClient) -> None:
    # No root configured means nothing is in scope — not "walk whatever you're
    # given".
    with _connect(client) as ws:
        _recv_json(ws)
        ws.send_text(json.dumps({"type": "vault_tree", "path": "/etc"}))
        msg = _recv_json(ws)

    assert msg["ok"] is False
    assert msg["folders"] == []


@pytest.mark.unit
def test_prepare_index_without_vault_path_emits_error(client: TestClient) -> None:
    # prepare_index (proactive, post-onboarding) with no vault set must surface
    # the same typed NO_VAULT_PATH error as start_session — not build anything.
    with _connect(client) as ws:
        _recv_json(ws)  # sidecar_ready
        ws.send_text(json.dumps({"type": "prepare_index"}))
        msg = _recv_json(ws)
    assert msg["type"] == "error"
    assert msg["code"] == "NO_VAULT_PATH"


@pytest.mark.unit
def test_vault_stats_for_unindexed_vault(client: TestClient) -> None:
    # A vault with no persisted index reports "not indexed" with empty counts
    # rather than leaking another vault's numbers or erroring the browser.
    state.vault_path = "/no/such/vault-xyz"
    with _connect(client) as ws:
        _recv_json(ws)  # sidecar_ready
        ws.send_text(
            json.dumps({"type": "vault_stats", "path": "/no/such/vault-xyz"})
        )
        msg = _recv_json(ws)
    assert msg["type"] == "vault_stats"
    assert msg["vault_path"] == "/no/such/vault-xyz"
    assert msg["indexed"] is False
    assert msg["notes"] == 0
    assert msg["chunks"] is None
    assert msg["indexed_at"] is None


@pytest.mark.unit
def test_vault_stats_refuses_path_outside_vault(
    client: TestClient, tmp_path: Path
) -> None:
    state.vault_path = str(tmp_path / "vault")

    with _connect(client) as ws:
        _recv_json(ws)
        ws.send_text(
            json.dumps({"type": "vault_stats", "path": str(tmp_path / "secrets")})
        )
        msg = _recv_json(ws)

    assert msg["type"] == "vault_stats"
    assert msg["indexed"] is False
    assert msg["vault_path"] == ""
