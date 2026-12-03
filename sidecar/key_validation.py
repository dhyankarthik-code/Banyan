"""
API-key validation via lightweight REST auth checks.

Runs in the sidecar (not the webview) on purpose: the Tauri CSP restricts the
frontend's connect-src to localhost + fonts, so the UI cannot call
api.deepgram.com / api.openai.com directly. The sidecar has no such restriction.

Each check hits an authenticated endpoint and maps the HTTP status to a typed
result so a rejected key is caught the moment it's entered — instead of
surfacing later as a dead session with no transcript.

OpenAI is validated with a 1-token chat.completions call, NOT `/v1/models`:
some perfectly working keys get 403 on the models listing (scope-restricted
project keys) while chat — the only endpoint we actually use — works fine.
Validate what we use. A 429 counts as VALID: the key authenticated, it's just
throttled or out of quota (a real problem, but not a *wrong key* problem).
"""

import json
import urllib.error
import urllib.request
from typing import Literal, NamedTuple

KeyState = Literal["valid", "invalid", "missing", "error"]

_DEEPGRAM_URL = "https://api.deepgram.com/v1/projects"
_OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"
# Same model the live path uses — validating a key against a model it can't
# access would be another false negative.
_OPENAI_VALIDATION_MODEL = "gpt-4.1-nano"
_TIMEOUT_S = 12


class KeyResult(NamedTuple):
    state: KeyState
    # HTTP status code when we got a response, else None (network error/missing).
    code: int | None


def _check(url: str, auth_header: str, payload: bytes | None = None) -> KeyResult:
    headers = {"Authorization": auth_header}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=payload, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:
            return KeyResult("valid" if resp.status < 400 else "invalid", resp.status)
    except urllib.error.HTTPError as e:
        # Only 401/403 mean "your key was rejected". 429 means the key
        # authenticated but is rate-limited — that's a WORKING key. Anything
        # else (5xx, 404 from an API change) is indeterminate, not the user's
        # fault — report "error" so the UI says "couldn't verify", not "wrong".
        if e.code in (401, 403):
            return KeyResult("invalid", e.code)
        if e.code == 429:
            return KeyResult("valid", e.code)
        return KeyResult("error", e.code)
    except Exception:
        # DNS/timeout/offline — distinct from "rejected" so the UI can say
        # "couldn't reach the API" rather than "your key is wrong".
        return KeyResult("error", None)


def validate_deepgram(key: str | None) -> KeyResult:
    if not key:
        return KeyResult("missing", None)
    return _check(_DEEPGRAM_URL, f"Token {key}")


def validate_openai(key: str | None) -> KeyResult:
    if not key:
        return KeyResult("missing", None)
    payload = json.dumps(
        {
            "model": _OPENAI_VALIDATION_MODEL,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
        }
    ).encode("utf-8")
    return _check(_OPENAI_CHAT_URL, f"Bearer {key}", payload)
