"""
Unit tests for the vault fingerprint + persisted-index reuse logic.

These cover the cheap fingerprint helper and the meta.json bookkeeping that
lets a session LOAD the persisted vector index instead of re-embedding the
whole vault every time. They deliberately avoid touching real embeddings, the
LLM, or the network â€” the only filesystem touched is a pytest tmp_path.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Make `sidecar/` importable when tests run from the repo root.
SIDECAR_DIR = Path(__file__).resolve().parent.parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from vault_parser import (  # noqa: E402
    compute_vault_file_map,
    compute_vault_fingerprint,
)


def _make_vault(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        fp = root / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")


@pytest.mark.unit
def test_fingerprint_is_stable_for_unchanged_vault(tmp_path: Path) -> None:
    _make_vault(tmp_path, {"a.md": "alpha", "sub/b.md": "beta"})
    first = compute_vault_fingerprint(str(tmp_path))
    second = compute_vault_fingerprint(str(tmp_path))
    assert first == second


@pytest.mark.unit
def test_fingerprint_changes_when_a_note_is_added(tmp_path: Path) -> None:
    _make_vault(tmp_path, {"a.md": "alpha"})
    before = compute_vault_fingerprint(str(tmp_path))
    _make_vault(tmp_path, {"c.md": "gamma"})
    after = compute_vault_fingerprint(str(tmp_path))
    assert before != after


@pytest.mark.unit
def test_fingerprint_changes_when_a_note_is_edited(tmp_path: Path) -> None:
    _make_vault(tmp_path, {"a.md": "alpha"})
    before = compute_vault_fingerprint(str(tmp_path))
    # Rewrite with different content + size; stat mtime/size move.
    (tmp_path / "a.md").write_text("alpha plus much more text", encoding="utf-8")
    after = compute_vault_fingerprint(str(tmp_path))
    assert before != after


@pytest.mark.unit
def test_fingerprint_changes_when_a_note_is_removed(tmp_path: Path) -> None:
    _make_vault(tmp_path, {"a.md": "alpha", "b.md": "beta"})
    before = compute_vault_fingerprint(str(tmp_path))
    (tmp_path / "b.md").unlink()
    after = compute_vault_fingerprint(str(tmp_path))
    assert before != after


@pytest.mark.unit
def test_fingerprint_ignores_non_markdown(tmp_path: Path) -> None:
    _make_vault(tmp_path, {"a.md": "alpha"})
    before = compute_vault_fingerprint(str(tmp_path))
    (tmp_path / "image.png").write_bytes(b"\x89PNG not markdown")
    (tmp_path / "notes.txt").write_text("scratch", encoding="utf-8")
    after = compute_vault_fingerprint(str(tmp_path))
    assert before == after


@pytest.mark.unit
def test_fingerprint_empty_vault_is_deterministic(tmp_path: Path) -> None:
    assert compute_vault_fingerprint(str(tmp_path)) == compute_vault_fingerprint(
        str(tmp_path)
    )


@pytest.mark.unit
def test_fingerprint_excludes_junk_and_generated_dirs(tmp_path: Path) -> None:
    """Files inside excluded dirs (generated graphify-out, node_modules, .git,
    .obsidian) must not affect the fingerprint or the file map â€” they are the
    bulk of a real vault and used to force a full re-embed every session."""
    _make_vault(tmp_path, {"a.md": "alpha", "knowledge/b.md": "beta"})
    before = compute_vault_fingerprint(str(tmp_path))
    map_before = compute_vault_file_map(str(tmp_path))

    _make_vault(
        tmp_path,
        {
            "graphify-out/GRAPH_REPORT.md": "generated report",
            "graphify-out/cluster-1.md": "generated cluster",
            "node_modules/pkg/README.md": "dependency readme",
            ".git/HEAD.md": "vcs",
            ".obsidian/workspace.md": "editor config",
            ".trash/deleted.md": "trashed",
        },
    )

    after = compute_vault_fingerprint(str(tmp_path))
    map_after = compute_vault_file_map(str(tmp_path))

    assert before == after
    assert set(map_before) == set(map_after) == {"a.md", "knowledge/b.md"}


@pytest.mark.unit
async def test_load_or_build_incremental_when_files_map_present(
    rag_engine_in_tmp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A persisted index whose meta carries a per-file map must take the
    INCREMENTAL path on change â€” re-embedding only the delta, never a full
    rebuild (parser.load_documents is not consulted)."""
    rag = rag_engine_in_tmp
    import os

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("hello", encoding="utf-8")

    os.makedirs(rag.VECTOR_DIR, exist_ok=True)
    with open(rag._INDEX_MARKER, "w", encoding="utf-8") as fh:
        fh.write("{}")
    # Previous build's meta: stale fingerprint + a per-file map that no longer
    # matches the current note (so the note reads as "changed").
    rag._write_meta(
        {
            "vault_path": str(vault),
            "fingerprint": "stale",
            "files": {"note.md": "0:0"},
        }
    )

    engine = rag.CFRagEngine(openai_api_key="")
    captured: dict = {"maps": None}

    def _fake_incremental(vault_path, parser, old_map, new_map, on_progress=None) -> str:
        captured["maps"] = (old_map, new_map)
        return "+0 ~1 -0"

    async def _fail_build(*a, **k):  # pragma: no cover - must not be called
        raise AssertionError("full rebuild must not run when incremental applies")

    monkeypatch.setattr(engine, "_apply_incremental", _fake_incremental)
    monkeypatch.setattr(engine, "build_index", _fail_build)
    parser = _FakeParser()

    rebuilt = await engine.load_or_build(str(vault), parser)

    assert rebuilt is True
    assert captured["maps"] is not None
    assert parser.load_called is False
    # meta refreshed with the real fingerprint + the live file map.
    meta = rag._read_meta()
    assert meta["fingerprint"] == rag.compute_vault_fingerprint(str(vault))
    assert "note.md" in meta["files"]


@pytest.mark.unit
async def test_build_index_progress_path_embeds_and_persists(
    rag_engine_in_tmp,
) -> None:
    """The onboarding progress path â€” `build_index(on_progress=...)` â€” really
    embeds via per-note insert, reports monotonic ticks ending at total,
    persists a loadable index, and answers a retrieval. Guards the
    `VectorStoreIndex(nodes=[])` + `insert()` build that replaces the batched
    `from_documents` whenever progress is requested (U2). Embeds for real, so
    it loads the local model once."""
    rag = rag_engine_in_tmp
    from llama_index.core import Document

    docs = [
        Document(text="The latency budget for CF Software is 800ms.",
                 id_="a.md", metadata={"title": "a"}),
        Document(text="Deepgram Flux handles streaming speech to text.",
                 id_="b.md", metadata={"title": "b"}),
        Document(text="Groq runs LLaMA 3.1 8B Instant for the answer model.",
                 id_="c.md", metadata={"title": "c"}),
    ]
    ticks: list[tuple[int, int]] = []
    engine = rag.CFRagEngine(openai_api_key="")
    await engine.build_index(
        docs,
        meta={"vault_path": "/v", "fingerprint": "fp",
              "files": {"a.md": "1", "b.md": "1", "c.md": "1"}},
        on_progress=lambda done, total: ticks.append((done, total)),
    )

    # Progress fired, started at 0, ended at (total, total), never decreased.
    assert ticks, "no progress ticks â€” batched-insert path not taken"
    assert ticks[0][0] == 0
    assert ticks[-1] == (3, 3)
    assert [d for d, _ in ticks] == sorted(d for d, _ in ticks)

    # Persisted, with a real chunk count, and a fresh engine can load + answer.
    assert rag._index_exists()
    assert (rag._read_meta() or {}).get("chunks", 0) >= 3
    engine2 = rag.CFRagEngine(openai_api_key="")
    engine2._load_from_storage()
    nodes = engine2._index.as_retriever(similarity_top_k=1).retrieve(
        "what is the latency budget"
    )
    assert nodes and "800ms" in nodes[0].get_content()


@pytest.fixture()
def rag_engine_in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Import rag_engine with CF_DATA_DIR pointed at a tmp dir so meta.json /
    VECTOR_DIR live in isolation. Returns the freshly-imported module."""
    import importlib

    monkeypatch.setenv("CF_DATA_DIR", str(tmp_path / "data"))
    if "rag_engine" in sys.modules:
        del sys.modules["rag_engine"]
    rag_engine = importlib.import_module("rag_engine")
    yield rag_engine
    # Leave a clean slate for any later test that imports rag_engine fresh.
    if "rag_engine" in sys.modules:
        del sys.modules["rag_engine"]


@pytest.mark.unit
def test_meta_roundtrip(rag_engine_in_tmp) -> None:
    rag = rag_engine_in_tmp
    assert rag._read_meta() is None  # nothing written yet
    rag._write_meta({"vault_path": "/v", "fingerprint": "abc123"})
    assert rag._read_meta() == {"vault_path": "/v", "fingerprint": "abc123"}


@pytest.mark.unit
def test_read_meta_tolerates_corrupt_file(rag_engine_in_tmp) -> None:
    rag = rag_engine_in_tmp
    import os

    os.makedirs(rag.VECTOR_DIR, exist_ok=True)
    with open(rag.META_PATH, "w", encoding="utf-8") as fh:
        fh.write("{ not json")
    assert rag._read_meta() is None


@pytest.mark.unit
def test_index_stats_legacy_meta_reports_not_indexed(rag_engine_in_tmp) -> None:
    """A pre-files-map meta.json must NOT claim indexed â€” that rendered as
    the misleading '0 notes indexed' in the Vault browser for every install
    upgrading across the meta format change."""
    rag = rag_engine_in_tmp
    import os

    os.makedirs(rag.VECTOR_DIR, exist_ok=True)
    with open(rag._INDEX_MARKER, "w", encoding="utf-8") as fh:
        fh.write("{}")
    # Legacy shape: vault_path + fingerprint only, no files map.
    rag._write_meta({"vault_path": "/v", "fingerprint": "abc123"})

    stats = rag.index_stats("/v")
    assert stats["indexed"] is False
    assert stats["notes"] == 0
    assert stats["chunks"] is None
    assert stats["indexed_at"] is None


@pytest.mark.unit
def test_index_stats_new_meta_reports_counts(rag_engine_in_tmp) -> None:
    rag = rag_engine_in_tmp
    import os

    os.makedirs(rag.VECTOR_DIR, exist_ok=True)
    with open(rag._INDEX_MARKER, "w", encoding="utf-8") as fh:
        fh.write("{}")
    rag._write_meta(
        {
            "vault_path": "/v",
            "fingerprint": "abc123",
            "files": {"a.md": "1:2", "b.md": "3:4"},
            "chunks": 7,
            "indexed_at": "2026-07-05T00:00:00+00:00",
        }
    )

    stats = rag.index_stats("/v")
    assert stats["indexed"] is True
    assert stats["notes"] == 2
    assert stats["chunks"] == 7
    assert stats["indexed_at"] == "2026-07-05T00:00:00+00:00"


@pytest.mark.unit
def test_index_exists_reflects_marker(rag_engine_in_tmp) -> None:
    rag = rag_engine_in_tmp
    import os

    assert rag._index_exists() is False
    os.makedirs(rag.VECTOR_DIR, exist_ok=True)
    with open(rag._INDEX_MARKER, "w", encoding="utf-8") as fh:
        fh.write("{}")
    assert rag._index_exists() is True


class _FakeParser:
    """Stand-in for ObsidianVaultParser. Records whether the rebuild path
    (which calls load_documents) was taken."""

    def __init__(self) -> None:
        self.load_called = False

    def load_documents(self) -> list:
        self.load_called = True
        return []

    def iter_notes(self):
        return iter(())

    def iter_edges(self):
        return iter(())


@pytest.mark.unit
async def test_load_or_build_rebuilds_on_first_run(
    rag_engine_in_tmp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No persisted index â†’ load_or_build must rebuild (returns True) and the
    parser must be consulted."""
    rag = rag_engine_in_tmp
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("hello", encoding="utf-8")

    engine = rag.CFRagEngine(openai_api_key="")
    built = {"called": False}

    async def _fake_build(documents, notes=None, edges=None, meta=None, on_progress=None):
        built["called"] = True
        # Simulate persistence: drop the index marker + write meta so a
        # subsequent call can take the load path.
        import os

        os.makedirs(rag.VECTOR_DIR, exist_ok=True)
        with open(rag._INDEX_MARKER, "w", encoding="utf-8") as fh:
            fh.write("{}")
        if meta is not None:
            rag._write_meta(meta)

    monkeypatch.setattr(engine, "build_index", _fake_build)
    parser = _FakeParser()

    rebuilt = await engine.load_or_build(str(vault), parser)

    assert rebuilt is True
    assert built["called"] is True
    assert parser.load_called is True
    # meta.json now records the current fingerprint for this vault.
    meta = rag._read_meta()
    assert meta is not None
    assert meta["vault_path"] == str(vault)
    assert meta["fingerprint"] == rag.compute_vault_fingerprint(str(vault))


@pytest.mark.unit
async def test_load_or_build_loads_when_fingerprint_matches(
    rag_engine_in_tmp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A persisted index whose meta fingerprint matches the vault must be
    LOADED (returns False) without re-parsing or re-embedding."""
    rag = rag_engine_in_tmp
    import os

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("hello", encoding="utf-8")

    # Pretend a previous build left an index + matching meta on disk.
    os.makedirs(rag.VECTOR_DIR, exist_ok=True)
    with open(rag._INDEX_MARKER, "w", encoding="utf-8") as fh:
        fh.write("{}")
    rag._write_meta(
        {
            "vault_path": str(vault),
            "fingerprint": rag.compute_vault_fingerprint(str(vault)),
        }
    )

    engine = rag.CFRagEngine(openai_api_key="")
    loaded = {"called": False}

    def _fake_load() -> None:
        loaded["called"] = True

    async def _fail_build(*a, **k):  # pragma: no cover - must not be called
        raise AssertionError("build_index should not run on a fingerprint match")

    monkeypatch.setattr(engine, "_load_from_storage", _fake_load)
    monkeypatch.setattr(engine, "build_index", _fail_build)
    parser = _FakeParser()

    rebuilt = await engine.load_or_build(str(vault), parser)

    assert rebuilt is False
    assert loaded["called"] is True
    assert parser.load_called is False


@pytest.mark.unit
async def test_load_or_build_rebuilds_when_fingerprint_stale(
    rag_engine_in_tmp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A persisted index with a STALE fingerprint (vault edited since) must
    trigger a rebuild, not a load."""
    rag = rag_engine_in_tmp
    import os

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("hello", encoding="utf-8")

    os.makedirs(rag.VECTOR_DIR, exist_ok=True)
    with open(rag._INDEX_MARKER, "w", encoding="utf-8") as fh:
        fh.write("{}")
    rag._write_meta(
        {"vault_path": str(vault), "fingerprint": "stale-does-not-match"}
    )

    engine = rag.CFRagEngine(openai_api_key="")

    async def _fake_build(documents, notes=None, edges=None, meta=None, on_progress=None):
        if meta is not None:
            rag._write_meta(meta)

    monkeypatch.setattr(engine, "build_index", _fake_build)
    parser = _FakeParser()

    rebuilt = await engine.load_or_build(str(vault), parser)

    assert rebuilt is True
    assert parser.load_called is True


@pytest.mark.unit
async def test_load_or_build_rebuilds_when_vault_path_differs(
    rag_engine_in_tmp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Index persisted for a different vault_path must not be reused even if a
    fingerprint happened to match."""
    rag = rag_engine_in_tmp
    import os

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("hello", encoding="utf-8")

    os.makedirs(rag.VECTOR_DIR, exist_ok=True)
    with open(rag._INDEX_MARKER, "w", encoding="utf-8") as fh:
        fh.write("{}")
    rag._write_meta(
        {
            "vault_path": "/some/other/vault",
            "fingerprint": rag.compute_vault_fingerprint(str(vault)),
        }
    )

    engine = rag.CFRagEngine(openai_api_key="")

    async def _fake_build(documents, notes=None, edges=None, meta=None, on_progress=None):
        if meta is not None:
            rag._write_meta(meta)

    monkeypatch.setattr(engine, "build_index", _fake_build)
    parser = _FakeParser()

    rebuilt = await engine.load_or_build(str(vault), parser)

    assert rebuilt is True
    assert parser.load_called is True
