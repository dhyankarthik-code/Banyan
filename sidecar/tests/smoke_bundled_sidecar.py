"""
Smoke-test the PyInstaller-bundled cf-sidecar binary.

Boots the .exe (or .bin on macOS), waits for HTTP 200 on /docs, opens a
WebSocket and confirms `sidecar_ready` arrives. Used in the release
workflow as the gate before signing + publishing — if the bundle is
broken (missing hidden import, frozen-import path bug, etc.) we want to
catch it in CI, not in user installers.

Run from sidecar/:
  python tests/smoke_bundled_sidecar.py
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import secrets
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

import websockets

SIDECAR_DIR = Path(__file__).resolve().parent.parent
BINARY_NAME = "cf-sidecar.exe" if platform.system() == "Windows" else "cf-sidecar"
BINARY_PATH = SIDECAR_DIR / "dist" / BINARY_NAME

# Mint a token and pass it in exactly the way lib.rs does. The WS gate fails
# closed, so a token-less connect is refused by design — and boots the smoke
# test into testing the real authenticated path, which is what a release gate
# should be proving.
SMOKE_TOKEN = secrets.token_hex(16)

HTTP_URL = "http://127.0.0.1:8765/docs"
WS_URL = f"ws://127.0.0.1:8765/ws?token={SMOKE_TOKEN}"

HTTP_TIMEOUT_SEC = 60   # bundled torch + sentence-transformers takes a while to import
WS_TIMEOUT_SEC = 5


def wait_for_http(url: str, timeout: float) -> None:
    deadline = time.time() + timeout
    last_err: Exception | None = None
    while time.time() < deadline:
        try:
            with urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return
        except Exception as e:
            last_err = e
            time.sleep(1)
    raise TimeoutError(f"sidecar /docs not responding after {timeout}s; last={last_err!r}")


async def wait_for_ws_ready() -> None:
    async with websockets.connect(WS_URL) as ws:
        msg = await asyncio.wait_for(ws.recv(), timeout=WS_TIMEOUT_SEC)
        payload = json.loads(msg)
        assert payload.get("type") == "sidecar_ready", f"unexpected first ws msg: {payload!r}"


async def assert_ws_rejects_bad_token() -> None:
    """The bundled binary must refuse an unauthenticated connection.

    Verified against the real .exe, not just the in-process test client — a
    frozen-import or env-propagation bug that silently disabled the gate would
    otherwise ship. Any connection failure counts as a pass; the failure mode
    we care about is a connection that SUCCEEDS.
    """
    for label, url in (
        ("no token", "ws://127.0.0.1:8765/ws"),
        ("wrong token", "ws://127.0.0.1:8765/ws?token=wrong"),
    ):
        try:
            async with websockets.connect(
                url, open_timeout=WS_TIMEOUT_SEC
            ) as ws:
                await asyncio.wait_for(ws.recv(), timeout=WS_TIMEOUT_SEC)
        except Exception:
            continue  # refused, as required
        raise AssertionError(
            f"SECURITY: bundled sidecar accepted a connection with {label}"
        )


def main() -> int:
    if not BINARY_PATH.exists():
        print(f"FAIL: bundled binary not found at {BINARY_PATH}", file=sys.stderr)
        return 1

    size_mb = BINARY_PATH.stat().st_size / (1024 * 1024)
    print(f"Booting {BINARY_PATH.name} ({size_mb:.0f} MB)...")
    proc = subprocess.Popen(
        [str(BINARY_PATH)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env={**os.environ, "CF_SIDECAR_TOKEN": SMOKE_TOKEN},
    )
    try:
        wait_for_http(HTTP_URL, HTTP_TIMEOUT_SEC)
        print("HTTP /docs returned 200.")

        asyncio.run(wait_for_ws_ready())
        print("WebSocket /ws emitted sidecar_ready.")

        asyncio.run(assert_ws_rejects_bad_token())
        print("WebSocket /ws refuses missing and wrong tokens.")

        print("PASS: bundled sidecar boots, serves IPC, and enforces auth.")
        return 0
    except Exception as e:
        print(f"FAIL: {e}", file=sys.stderr)
        # Surface the binary's stdout/stderr so CI logs show the cause.
        try:
            out = proc.stdout.read() if proc.stdout else ""
        except Exception:
            out = ""
        if out:
            print("---- bundled sidecar output ----", file=sys.stderr)
            print(out, file=sys.stderr)
        return 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
