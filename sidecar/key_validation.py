import urllib.error
import urllib.request
from typing import Literal, NamedTuple

KeyState = Literal["valid", "invalid", "missing", "error"]

_DEEPGRAM_URL = "https://api.deepgram.com/v1/projects"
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

