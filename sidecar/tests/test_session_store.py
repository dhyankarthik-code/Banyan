"""Unit tests for the SQLite session store (no network, no audio, no LLM)."""

import threading

import pytest

from session_store import SessionStore


@pytest.fixture()
def store(tmp_path):
    s = SessionStore(str(tmp_path / "sessions.db"))
    yield s
    s.close()


@pytest.mark.unit
def test_full_session_roundtrip(store):
    sid = store.start_session(vault_path="D:/vault")
    assert sid >= 1

    store.add_utterance(sid, "Hello there")
    store.add_utterance(sid, "What is the pricing model?", is_question=True)
    store.add_answer(
        sid,
        "What is the pricing model?",
        "Pricing is per engagement.",
        ["Pricing principles.md", "Discount policy.md"],
    )
    store.end_session(sid, "Overview: a pricing discussion.")

    detail = store.get_session(sid)
    assert detail is not None
    assert detail["vault_path"] == "D:/vault"
    assert detail["utterances"] == 2
    assert detail["summary"].startswith("Overview")
    assert detail["ended_at"] is not None
    assert [u["text"] for u in detail["transcript"]] == [
        "Hello there",
        "What is the pricing model?",
    ]
    assert detail["transcript"][1]["is_question"] == 1
    assert detail["answers"][0]["sources"] == [
        "Pricing principles.md",
        "Discount policy.md",
    ]


@pytest.mark.unit
def test_list_sessions_orders_newest_first(store):
    first = store.start_session()
    second = store.start_session()
    sessions = store.list_sessions()
    assert [s["id"] for s in sessions] == [second, first]
    assert sessions[0]["has_summary"] == 0


@pytest.mark.unit
def test_persistence_across_reopen(tmp_path):
    db = str(tmp_path / "sessions.db")
    s1 = SessionStore(db)
    sid = s1.start_session()
    s1.add_utterance(sid, "survives restart")
    s1.end_session(sid, "done")
    s1.close()

    s2 = SessionStore(db)
    try:
        detail = s2.get_session(sid)
        assert detail is not None
        assert detail["transcript"][0]["text"] == "survives restart"
        assert detail["summary"] == "done"
    finally:
        s2.close()


@pytest.mark.unit
def test_get_missing_session_returns_none(store):
    assert store.get_session(99_999) is None


@pytest.mark.unit
def test_list_limit_is_clamped(store):
    for _ in range(5):
        store.start_session()
    assert len(store.list_sessions(limit=3)) == 3
    # absurd limits are clamped, not passed raw into SQL
    assert len(store.list_sessions(limit=-7)) == 1
    assert len(store.list_sessions(limit=10_000)) == 5


@pytest.mark.unit
def test_reads_work_from_another_thread(store):
    """Regression: history reads run via asyncio.to_thread (a worker thread)
    while the connection is created on the event-loop thread. SQLite rejects
    cross-thread use of a connection unless check_same_thread=False — this used
    to crash the 'Past sessions' surface with a thread-id mismatch."""
    sid = store.start_session("D:/vault")
    store.add_utterance(sid, "a question about pricing", is_question=True)
    store.add_answer(sid, "pricing?", "per engagement", ["Pricing.md"])
    store.end_session(sid, "Overview: pricing.")

    results: dict[str, object] = {}
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            results["list"] = store.list_sessions()
            results["detail"] = store.get_session(sid)
        except BaseException as e:  # noqa: BLE001 - capture for the assert
            errors.append(e)

    t = threading.Thread(target=worker)
    t.start()
    t.join()

    assert not errors, f"cross-thread read raised: {errors}"
    assert len(results["list"]) == 1  # type: ignore[arg-type]
    assert results["detail"]["summary"] == "Overview: pricing."  # type: ignore[index]
