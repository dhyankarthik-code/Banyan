from __future__ import annotations

import io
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
def test_missing_key_reports_missing() -> None:
    assert kv.validate_deepgram(None) == kv.KeyResult("missing", None)


@pytest.mark.unit
def test_deepgram_sends_its_token_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    def fake_urlopen(req, timeout=None):
        captured["auth"] = req.get_header("Authorization")
        return _FakeResponse(200)

    monkeypatch.setattr(kv.urllib.request, "urlopen", fake_urlopen)
    assert kv.validate_deepgram("dgkey") == kv.KeyResult("valid", 200)
    assert captured["auth"] == "Token dgkey"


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
    assert kv.validate_deepgram("dgkey") == kv.KeyResult(expected_state, code)


@pytest.mark.unit
def test_network_failure_reports_error_not_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_urlopen(req, timeout=None):
        raise urllib.error.URLError("dns down")

    monkeypatch.setattr(kv.urllib.request, "urlopen", fake_urlopen)
    assert kv.validate_deepgram("dgkey") == kv.KeyResult("error", None)
