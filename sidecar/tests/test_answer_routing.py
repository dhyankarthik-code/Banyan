"""
Tests for the live answer path's routing + confidence gate (rag_engine).

Guards the 2026-07-27 live-test regressions:
  - knowledge questions got a paraphrase of the question instead of an answer
    (one prompt held both "describe the call" and "answer from notes" rules),
  - answers were synthesised from clearly unrelated notes instead of admitting
    the vault didn't cover the topic.

These are pure-logic tests: no index, no embeddings, no OpenAI. The retrieval
call inside stream_answer is stubbed so only the routing/gating decisions are
under test.
"""

from __future__ import annotations

import pytest

import rag_engine
from rag_engine import (
    ABSTAIN_ANSWER,
    ABSTAIN_SIMILARITY_FLOOR,
    CALL_SYSTEM_PROMPT,
    CONTEXT_TRANSCRIPT_LINES,
    KNOWLEDGE_SYSTEM_PROMPT,
    _is_about_conversation,
    _tail_lines,
)


class _FakeInner:
    """The `.node` a LlamaIndex NodeWithScore wraps."""

    def __init__(self, node_id: str, text: str, title: str) -> None:
        self.node_id = node_id
        self.metadata = {"title": title}
        self._text = text

    def get_content(self) -> str:
        return self._text


class _FakeNode:
    """Stand-in for a retrieved NodeWithScore, matching the surface the
    hybrid retrieval path actually touches (.node.node_id, .score, .metadata,
    .get_content())."""

    _counter = 0

    def __init__(self, text: str, score: float, title: str) -> None:
        _FakeNode._counter += 1
        self.node = _FakeInner(f"node-{_FakeNode._counter}", text, title)
        self.score = score

    @property
    def metadata(self) -> dict:
        return self.node.metadata

    def get_content(self) -> str:
        return self.node.get_content()


def _engine_with_nodes(monkeypatch, nodes: list[_FakeNode]):
    """A CFRagEngine whose retrieval returns `nodes` and whose OpenAI client is
    a fake that records the messages it was handed and streams back one token.

    Returns (engine, captured) where `captured` is a list that receives the
    `messages` payload of each chat call — empty when the model was never
    reached (the abstain path).
    """
    # Avoid loading the real embedding model in __init__.
    monkeypatch.setattr(rag_engine, "_get_embed_model", lambda: None)
    engine = rag_engine.CFRagEngine("sk-test")

    class _FakeRetriever:
        def retrieve(self, _query):
            return nodes

    class _FakeDocstore:
        docs = {n.node.node_id: n.node for n in nodes}

    class _FakeIndex:
        docstore = _FakeDocstore()

        def as_retriever(self, **_kw):
            return _FakeRetriever()

    monkeypatch.setattr(engine, "_ensure_index", lambda: _FakeIndex())
    # Isolate routing/gating from the reranker: with it disabled the gate
    # grades the cosine scores the fakes carry, which is what these tests set.
    monkeypatch.setattr(rag_engine, "rerank", lambda *_a, **_kw: None)

    captured: list[list[dict]] = []

    class _Delta:
        content = "ok"

    class _Choice:
        delta = _Delta()

    class _Chunk:
        choices = [_Choice()]

    class _FakeStream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            if getattr(self, "_done", False):
                raise StopAsyncIteration
            self._done = True
            return _Chunk()

    class _FakeCompletions:
        async def create(self, **kwargs):
            captured.append(kwargs["messages"])
            return _FakeStream()

    class _FakeChat:
        completions = _FakeCompletions()

    class _FakeClient:
        chat = _FakeChat()

        def with_options(self, **_kw):
            return self

    monkeypatch.setattr(engine, "_client", lambda: _FakeClient())
    return engine, captured


async def _collect(engine, captured, question: str, conversation: str = ""):
    """Drain stream_answer, returning (tokens, sources, messages_or_None)."""
    tokens: list[str] = []
    sources: list[str] = []
    async for token, src in engine.stream_answer(question, conversation):
        tokens.append(token)
        if src:
            sources = src
    return tokens, sources, (captured[0] if captured else None)


# ---------------------------------------------------------------------------
# Confidence gate / abstention
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_weak_retrieval_abstains_without_calling_the_model(monkeypatch) -> None:
    # The 2026-07-27 failure: an ecommerce-status question retrieved
    # personal_journal / seo_notes at low similarity and an answer was
    # synthesised anyway. Now it must abstain — and never reach OpenAI.
    weak = [
        _FakeNode("unrelated content", 0.12, "personal_journal"),
        _FakeNode("also unrelated", 0.09, "seo_notes"),
    ]
    engine, captured = _engine_with_nodes(monkeypatch, weak)

    tokens, sources, messages = await _collect(
        engine, captured, "what is the status of the ecommerce project"
    )

    assert messages is None, "model must not be called when abstaining"
    assert "".join(tokens) == ABSTAIN_ANSWER
    assert sources == []


@pytest.mark.unit
async def test_empty_retrieval_abstains(monkeypatch) -> None:
    engine, captured = _engine_with_nodes(monkeypatch, [])
    tokens, sources, messages = await _collect(
        engine, captured, "what is the retainer rate"
    )
    assert messages is None
    assert "".join(tokens) == ABSTAIN_ANSWER
    assert sources == []


@pytest.mark.unit
async def test_strong_retrieval_proceeds_to_the_model(monkeypatch) -> None:
    strong = [_FakeNode("The retainer is $9k/month.", 0.71, "Kestrel_Collaboration_Plan")]
    engine, captured = _engine_with_nodes(monkeypatch, strong)

    _tokens, _sources, messages = await _collect(
        engine, captured, "what is the retainer rate"
    )

    assert messages is not None, "a confident match must reach the model"
    assert "$9k/month" in messages[1]["content"]


@pytest.mark.unit
async def test_rerank_score_drives_the_gate_when_reranking_runs(monkeypatch) -> None:
    # With reranking active the gate must grade the RERANK score, not cosine.
    # Here cosine looks fine (0.55) but the reranker says nothing is relevant —
    # exactly the 2026-07-27 case, where topically-adjacent notes scored
    # respectably on cosine and 0.00 on the cross-encoder.
    nodes = [_FakeNode("vaguely related prose", 0.55, "seo_notes")]
    engine, captured = _engine_with_nodes(monkeypatch, nodes)
    monkeypatch.setattr(
        rag_engine,
        "rerank",
        lambda _q, cands, _n: [(cands[0][0], 0.01)],
    )

    tokens, _s, messages = await _collect(
        engine, captured, "what is the ecommerce project status"
    )

    assert messages is None, "a confident-looking cosine must not override rerank"
    assert "".join(tokens) == ABSTAIN_ANSWER


@pytest.mark.unit
async def test_strong_rerank_answers_despite_modest_cosine(monkeypatch) -> None:
    # The mirror case: cosine below the cosine floor, but the reranker is
    # certain. Reranking is the better signal, so this must answer.
    nodes = [_FakeNode("Ecommerce build is in QA.", 0.22, "Kestrel_Collaboration_Plan")]
    engine, captured = _engine_with_nodes(monkeypatch, nodes)
    monkeypatch.setattr(
        rag_engine,
        "rerank",
        lambda _q, cands, _n: [(cands[0][0], 0.98)],
    )

    _t, _s, messages = await _collect(
        engine, captured, "what is the ecommerce project status"
    )

    assert messages is not None
    assert "in QA" in messages[1]["content"]


@pytest.mark.unit
async def test_score_at_the_floor_is_answered_not_abstained(monkeypatch) -> None:
    # The floor is inclusive on the answering side — guards an off-by-one that
    # would silently abstain on borderline-but-usable matches.
    at_floor = [_FakeNode("borderline note", ABSTAIN_SIMILARITY_FLOOR, "notes")]
    engine, captured = _engine_with_nodes(monkeypatch, at_floor)
    _tokens, _sources, messages = await _collect(engine, captured, "what is the plan")
    assert messages is not None


# ---------------------------------------------------------------------------
# Prompt routing
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_knowledge_question_uses_the_knowledge_prompt(monkeypatch) -> None:
    nodes = [_FakeNode("Ecommerce project is in QA.", 0.66, "Kestrel_Collaboration_Plan")]
    engine, captured = _engine_with_nodes(monkeypatch, nodes)

    _t, _s, messages = await _collect(
        engine, captured, "what is the status of the ecommerce project", "some transcript"
    )

    assert messages[0]["content"] == KNOWLEDGE_SYSTEM_PROMPT
    # The anti-paraphrase instruction is the whole point of the split.
    assert "NEVER describe or restate the question" in messages[0]["content"]


@pytest.mark.unit
async def test_call_question_uses_the_call_prompt_and_skips_retrieval(
    monkeypatch,
) -> None:
    # Retrieval returning junk must be irrelevant here: a call question never
    # touches the vault, so the abstain gate must not fire either.
    junk = [_FakeNode("irrelevant", 0.01, "whatever")]
    engine, captured = _engine_with_nodes(monkeypatch, junk)

    _t, _s, messages = await _collect(
        engine, captured, "what are they talking about", "Speaker: pricing and timelines"
    )

    assert messages[0]["content"] == CALL_SYSTEM_PROMPT
    assert "pricing and timelines" in messages[1]["content"]


@pytest.mark.unit
def test_conversation_cue_detection() -> None:
    assert _is_about_conversation("what are they talking about")
    assert _is_about_conversation("summarize this call please")
    assert not _is_about_conversation("what is the status of the ecommerce project")


# ---------------------------------------------------------------------------
# Transcript trimming on the knowledge path
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_knowledge_path_trims_the_transcript(monkeypatch) -> None:
    # The full transcript poisoned knowledge answers: it was dominated by the
    # question asked five ways, pulling the model into describing the call.
    nodes = [_FakeNode("Project is in QA.", 0.66, "plan")]
    engine, captured = _engine_with_nodes(monkeypatch, nodes)
    transcript = "\n".join(f"line {i}" for i in range(1, 21))

    _t, _s, messages = await _collect(
        engine, captured, "what is the ecommerce project status", transcript
    )

    user_msg = messages[1]["content"]
    assert "line 20" in user_msg, "most recent context must survive"
    assert "line 1\n" not in user_msg, "old transcript must be trimmed away"
    assert "NOT a source" in user_msg, "context must be marked non-authoritative"


@pytest.mark.unit
def test_tail_lines_keeps_only_the_last_n_nonempty_lines() -> None:
    text = "a\n\nb\nc\n\nd"
    assert _tail_lines(text, 2) == "c\nd"
    assert _tail_lines("", 5) == ""
    assert _tail_lines("   \n  ", 5) == ""


@pytest.mark.unit
def test_context_transcript_lines_is_a_small_window() -> None:
    # A large window reintroduces the poisoning this guards against.
    assert 1 <= CONTEXT_TRANSCRIPT_LINES <= 10
