"""
Adversarial probe for the sidecar WebSocket gate.

Run it against a LIVE sidecar (the app, or `uvicorn main:app` with
CF_SIDECAR_TOKEN set) to confirm the auth gate holds from outside the process.
The in-process tests in sidecar/tests/test_websocket_protocol.py cover the same
ground, but this one proves it over a real socket — which is what an attacker
has.

    python ws_probe.py                 # expect every case to be REFUSED
    python ws_probe.py <valid-token>   # also verify the good token still works

Exit code is non-zero if any connection that should have been refused got in.
"""

import asyncio
import sys

import websockets

BASE = "ws://127.0.0.1:8765/ws"

# Every one of these must be refused. Each corresponds to a specific control:
# the token check, the constant-time compare, and the Origin allowlist.
MUST_REFUSE = [
    ("no token", BASE, None),
    ("wrong token", f"{BASE}?token=wrong", None),
    ("empty token", f"{BASE}?token=", None),
    ("foreign browser origin", BASE, "https://evil.example"),
]


async def _try(url: str, origin: str | None) -> tuple[bool, str]:
    """Attempt a connection. Returns (connected, detail)."""
    kwargs = {"open_timeout": 5}
    if origin is not None:
        kwargs["origin"] = origin
    try:
        async with websockets.connect(url, **kwargs) as ws:
            msg = await asyncio.wait_for(ws.recv(), timeout=5)
            return True, str(msg)[:80]
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {str(e)[:90]}"


async def main() -> int:
    valid_token = sys.argv[1] if len(sys.argv) > 1 else None
    failures = 0

    print("Cases that MUST be refused:")
    for label, url, origin in MUST_REFUSE:
        connected, detail = await _try(url, origin)
        if connected:
            failures += 1
            print(f"  FAIL  {label:24} CONNECTED -> {detail}")
        else:
            print(f"  ok    {label:24} refused ({detail})")

    if valid_token:
        print("\nCase that MUST succeed:")
        connected, detail = await _try(f"{BASE}?token={valid_token}", None)
        if connected:
            print(f"  ok    {'valid token':24} connected -> {detail}")
        else:
            failures += 1
            print(f"  FAIL  {'valid token':24} refused ({detail})")
    else:
        print("\n(pass the live token as argv[1] to also check the happy path)")

    print(
        f"\n{'FAILED' if failures else 'PASSED'} — {failures} unexpected result(s)"
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
