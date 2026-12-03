"""
Tests for the CF_DATA_DIR env-var override in rag_engine.

The Tauri shell sets CF_DATA_DIR to app_data_dir/data when spawning the
sidecar. The sidecar must honour it instead of the relative dev fallback,
otherwise multiple installs share state and moves break indexes.
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

SIDECAR_DIR = Path(__file__).resolve().parent.parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))


@pytest.mark.unit
def test_cf_data_dir_env_overrides_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When CF_DATA_DIR is set at import time, paths point inside it."""
    target = tmp_path / "custom"
    monkeypatch.setenv("CF_DATA_DIR", str(target))

    # Force a fresh import so the module-level constants pick up the env.
    if "rag_engine" in sys.modules:
        del sys.modules["rag_engine"]
    rag_engine = importlib.import_module("rag_engine")

    assert rag_engine.DATA_DIR == str(target)
    # Vector-only engine: the persisted index dir must live under CF_DATA_DIR.
    assert rag_engine.VECTOR_DIR == os.path.join(str(target), "vector_index")


@pytest.mark.unit
def test_default_data_dir_when_env_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without CF_DATA_DIR the dev fallback resolves under sidecar/../data."""
    monkeypatch.delenv("CF_DATA_DIR", raising=False)

    if "rag_engine" in sys.modules:
        del sys.modules["rag_engine"]
    rag_engine = importlib.import_module("rag_engine")

    # Path is absolutised so we just check it's NOT the unset env value
    # and contains "data" as the leaf.
    assert rag_engine.DATA_DIR.endswith("data") or rag_engine.DATA_DIR.endswith("data" + os.sep)
    assert os.path.isabs(rag_engine.DATA_DIR)
