"""
Unit tests for key_validation — the HTTP-status → KeyState mapping.

Locks the F2 audit fix (carried through the 2026-07-14 Groq→OpenAI swap): the
LLM key must be validated against chat.completions (the endpoint the live path
actually uses), a 429 counts as a WORKING key (it authenticated, it's just
throttled), and only 401/403 mean "rejected".
Network is never touched — urlopen is monkeypatched.
"""

from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

SIDECAR_DIR = Path(__file__).resolve().parent.parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

import key_validation as kv  # noqa: E402


class _FakeResponse:
    def __init__(self, status: int):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url="https://api.example.com", code=code, msg="err", hdrs=None, fp=io.BytesIO(b"")
    )


@pytest.mark.unit
def test_missing_keys_report_missing() -> None:
    assert kv.validate_deepgram(None) == kv.KeyResult("missing", None)
    assert kv.validate_openai("") == kv.KeyResult("missing", None)


@pytest.mark.unit
def test_openai_validates_via_chat_completions(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["body"] = json.loads(req.data.decode("utf-8"))
        captured["auth"] = req.get_header("Authorization")
        return _FakeResponse(200)

    monkeypatch.setattr(kv.urllib.request, "urlopen", fake_urlopen)
    result = kv.validate_openai("sk-test")

    assert result == kv.KeyResult("valid", 200)
    # The fix: chat.completions (what the live path uses), NOT /v1/models.
    assert captured["url"].endswith("/chat/completions")
    assert captured["body"]["model"] == kv._OPENAI_VALIDATION_MODEL
    assert captured["body"]["max_tokens"] == 1
    assert captured["auth"] == "Bearer sk-test"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("code", "expected_state"),
    [
        (401, "invalid"),
        (403, "invalid"),
        (429, "valid"),  # authenticated, just throttled — a WORKING key
        (500, "error"),  # indeterminate — never blame the user's key
        (404, "error"),
    ],
)
def test_http_status_mapping(
    monkeypatch: pytest.MonkeyPatch, code: int, expected_state: str
) -> None:
    def fake_urlopen(req, timeout=None):
        raise _http_error(code)

    monkeypatch.setattr(kv.urllib.request, "urlopen", fake_urlopen)
    assert kv.validate_openai("sk-test") == kv.KeyResult(expected_state, code)


@pytest.mark.unit
def test_network_failure_reports_error_not_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_urlopen(req, timeout=None):
        raise urllib.error.URLError("dns down")

    monkeypatch.setattr(kv.urllib.request, "urlopen", fake_urlopen)
    assert kv.validate_deepgram("dgkey") == kv.KeyResult("error", None)
