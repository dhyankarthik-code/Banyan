"""
Smoke-test the PyInstaller-bundled cf-sidecar binary.

Boots the .exe (or .bin on macOS), waits for HTTP 200 on /docs, opens a
WebSocket and confirms `sidecar_ready` arrives, then indexes the fixture
vault. `sidecar_ready` fires before torch, transformers and
sentence-transformers are imported, so only the index step proves the
embedding stack survived freezing; the reranker check does the same for
onnxruntime and flashrank. Used in the release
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
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import websockets

SIDECAR_DIR = Path(__file__).resolve().parent.parent
BINARY_NAME = "cf-sidecar.exe" if platform.system() == "Windows" else "cf-sidecar"
BINARY_PATH = SIDECAR_DIR / "dist" / BINARY_NAME
FIXTURE_VAULT = SIDECAR_DIR / "tests" / "fixtures" / "fake_vault"

# Mint a token and pass it in exactly the way lib.rs does. The WS gate fails
# closed, so a token-less connect is refused by design — and boots the smoke
# test into testing the real authenticated path, which is what a release gate
# should be proving.
SMOKE_TOKEN = secrets.token_hex(16)

HTTP_URL = "http://127.0.0.1:8765/docs"
WS_URL = f"ws://127.0.0.1:8765/ws?token={SMOKE_TOKEN}"

HTTP_TIMEOUT_SEC = 60   # bundled torch + sentence-transformers takes a while to import
WS_TIMEOUT_SEC = 5
INDEX_TIMEOUT_SEC = 300  # first run downloads the embedding model
RERANKER_TIMEOUT_SEC = 180  # first run downloads the reranker model
EXIT_TIMEOUT_SEC = 15  # the sidecar forces its exit 5s after stdin closes
IS_WINDOWS = platform.system() == "Windows"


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


async def next_of(ws, kinds: tuple[str, ...], deadline: float) -> dict:
    while True:
        remaining = deadline - time.time()
        if remaining <= 0:
            raise TimeoutError(f"no {kinds} message in time")
        payload = json.loads(await asyncio.wait_for(ws.recv(), timeout=remaining))
        if payload.get("type") == "error":
            raise AssertionError(f"sidecar error: {payload!r}")
        if payload.get("type") in kinds:
            return payload


async def assert_indexes_fixture_vault() -> None:
    # The sidecar's event loop stalls while the heavy stack loads, so our
    # keepalive pings would go unanswered and close the socket mid-build.
    async with websockets.connect(WS_URL, ping_interval=None, open_timeout=30) as ws:
        await ws.send(json.dumps({"type": "set_vault_path", "path": str(FIXTURE_VAULT)}))
        await ws.send(json.dumps({"type": "prepare_index"}))
        deadline = time.time() + INDEX_TIMEOUT_SEC
        await next_of(ws, ("indexing_done",), deadline)
        # indexing_done also fires for an empty index.
        await ws.send(json.dumps({"type": "vault_stats", "path": str(FIXTURE_VAULT)}))
        stats = await next_of(ws, ("vault_stats",), time.time() + 30)
        if not stats.get("indexed") or not stats.get("chunks"):
            raise AssertionError(f"index is empty: {stats!r}")


def assert_reranker_loads(log_path: Path) -> None:
    # A reranker that fails to load only logs and falls back, so the log is
    # the one place a broken onnxruntime or flashrank bundle shows up.
    deadline = time.time() + RERANKER_TIMEOUT_SEC
    while time.time() < deadline:
        text = read_log(log_path)
        for bad in ("Reranker unavailable", "Warm-up failed"):
            if bad in text:
                raise AssertionError(f"sidecar logged {bad!r}")
        if "Reranker loaded" in text:
            return
        time.sleep(1)
    raise TimeoutError(f"reranker did not load within {RERANKER_TIMEOUT_SEC}s")


def assert_exits_when_app_closes(proc: subprocess.Popen) -> None:
    # lib.rs holds the sidecar's stdin open for the app's whole life, so
    # closing it here is what the app quitting or crashing looks like. The
    # onefile bootloader exits only after its child does, so waiting on it
    # covers both processes.
    proc.stdin.close()
    proc.wait(timeout=EXIT_TIMEOUT_SEC)
    try:
        urlopen(HTTP_URL, timeout=2)
    except (URLError, OSError):
        return
    raise AssertionError("something still serves port 8765 after the sidecar exited")


def read_log(log_path: Path) -> str:
    # A separate handle, so the child's shared write position never moves.
    return log_path.read_bytes().decode("utf-8", errors="replace")


def stop(proc: subprocess.Popen) -> None:
    # A PyInstaller onefile binary is a bootloader plus a child that runs the
    # app. Stopping only the bootloader leaves the child on port 8765, so
    # stop the whole tree (Windows) or process group (macOS, Linux).
    if proc.poll() is not None:
        return
    if IS_WINDOWS:
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            capture_output=True,
        )
    else:
        os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if not IS_WINDOWS:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.kill()


def main() -> int:
    if not BINARY_PATH.exists():
        print(f"FAIL: bundled binary not found at {BINARY_PATH}", file=sys.stderr)
        return 1

    size_mb = BINARY_PATH.stat().st_size / (1024 * 1024)
    print(f"Booting {BINARY_PATH.name} ({size_mb:.0f} MB)...")
    data_dir = Path(tempfile.mkdtemp(prefix="cf-smoke-"))
    log_path = data_dir / "sidecar.log"
    # A file, not a pipe: an unread pipe fills during the index build and
    # blocks the sidecar on its next log write.
    log = open(log_path, "wb")
    proc = subprocess.Popen(
        [str(BINARY_PATH)],
        stdin=subprocess.PIPE,
        stdout=log,
        stderr=subprocess.STDOUT,
        env={
            **os.environ,
            "CF_SIDECAR_TOKEN": SMOKE_TOKEN,
            "CF_DATA_DIR": str(data_dir),
            "CF_EXIT_WITH_PARENT": "1",
        },
        start_new_session=not IS_WINDOWS,
    )
    try:
        wait_for_http(HTTP_URL, HTTP_TIMEOUT_SEC)
        print("HTTP /docs returned 200.")

        asyncio.run(wait_for_ws_ready())
        print("WebSocket /ws emitted sidecar_ready.")

        asyncio.run(assert_ws_rejects_bad_token())
        print("WebSocket /ws refuses missing and wrong tokens.")

        asyncio.run(assert_indexes_fixture_vault())
        print("Indexed the fixture vault.")

        assert_reranker_loads(log_path)
        print("Reranker loaded.")

        assert_exits_when_app_closes(proc)
        print("Exited when its stdin closed (the app quitting).")

        print(
            "PASS: bundled sidecar boots, serves IPC, enforces auth, indexes, reranks, "
            "and exits with the app."
        )
        return 0
    except Exception as e:
        print(f"FAIL: {e}", file=sys.stderr)
        # Surface the binary's stdout/stderr so CI logs show the cause.
        stop(proc)
        out = read_log(log_path)
        if out:
            print("---- bundled sidecar output ----", file=sys.stderr)
            print(out, file=sys.stderr)
        return 1
    finally:
        stop(proc)
        log.close()
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
