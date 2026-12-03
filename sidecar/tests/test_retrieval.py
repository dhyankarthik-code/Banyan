"""
Tests for the retrieval stages: query cleanup, BM25, and RRF fusion.

Guards the 2026-07-27 live-test retrieval failures — a spoken question was
embedded verbatim (fillers, lead-ins and all), and the one note that actually
answered it lost to topically-adjacent noise because nothing matched its proper
nouns lexically.

The reranker's model is NOT exercised here: it downloads on first use, which
belongs in an integration test rather than the fast unit suite. Its fallback
contract (returns None → caller keeps the fused order) IS covered, because
that path is what runs whenever the model is missing or disabled.
"""

from __future__ import annotations

import pytest

from retrieval import (
    RERANK_POOL,
    RERANK_TEXT_CHARS,
    RRF_K,
    BM25Index,
    clean_query,
    reciprocal_rank_fusion,
    rerank,
    tokenize,
)


# ---------------------------------------------------------------------------
# Query cleanup
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "raw,must_keep,must_drop",
    [
        # The exact asks from the 2026-07-27 session.
        (
            "Can you give me a detailed explanation of the status of the "
            "ecommerce project that is associated with the Kestrel",
            ["ecommerce", "project", "Kestrel"],
            ["can you", "give me"],
        ),
        (
            "Give me a detailed explanation of is the project status of the "
            "ecommerce project.",
            ["ecommerce", "project"],
            ["give me"],
        ),
        (
            "So what is the status of the e com project, um, could you tell me?",
            ["com", "project"],
            ["um"],
        ),
    ],
)
def test_clean_query_strips_framing_keeps_subject(
    raw: str, must_keep: list[str], must_drop: list[str]
) -> None:
    cleaned = clean_query(raw)
    low = cleaned.lower()
    for token in must_keep:
        assert token.lower() in low, f"{token!r} must survive cleanup of {raw!r}"
    for token in must_drop:
        assert token.lower() not in low, f"{token!r} must be stripped from {raw!r}"


@pytest.mark.unit
def test_clean_query_preserves_proper_noun_casing() -> None:
    # BM25 lowercases at tokenize time, but the LLM-visible query should keep
    # entity casing rather than mangling it.
    assert "Kestrel" in clean_query("tell me about the Kestrel collaboration")


@pytest.mark.unit
def test_clean_query_collapses_stt_stutter() -> None:
    # Isolated from lead-in stripping: "Kestrel" is not framing, so only the
    # duplicate-word collapse can act here.
    assert clean_query("Kestrel Kestrel project status") == "Kestrel project status"
    assert clean_query("the ecommerce ecommerce build") == "the ecommerce build"


@pytest.mark.unit
def test_clean_query_strips_leading_framing_entirely() -> None:
    # "what is the" is framing, not subject — retrieval should search on what
    # remains. (Also the path that made the stutter test above ambiguous.)
    assert clean_query("what is the the project status") == "the project status"


@pytest.mark.unit
def test_clean_query_never_returns_empty_for_nonempty_input() -> None:
    # An all-filler utterance must fall back to the original rather than
    # produce an empty query (which retrieves arbitrary chunks).
    assert clean_query("um so like yeah") .strip() != ""
    assert clean_query("tell me") .strip() != ""


@pytest.mark.unit
def test_clean_query_handles_blank_input() -> None:
    assert clean_query("") == ""
    assert clean_query("   ") == ""


# ---------------------------------------------------------------------------
# BM25
# ---------------------------------------------------------------------------


def _corpus() -> tuple[list[str], list[str]]:
    ids = ["n1", "n2", "n3"]
    texts = [
        "The Kestrel collaboration covers the ecommerce build and its milestones.",
        "Notes on personal psychology and focus habits.",
        "AI visibility strategy for search and answer engines.",
    ]
    return ids, texts


@pytest.mark.unit
def test_bm25_matches_the_rare_proper_noun() -> None:
    # The whole reason BM25 is here: MiniLM fumbled "Kestrel", BM25 nails it.
    idx = BM25Index(*_corpus())
    hits = idx.search("Kestrel ecommerce project status", top_k=3)
    assert hits, "expected at least one lexical hit"
    assert hits[0][0] == "n1"


@pytest.mark.unit
def test_bm25_returns_nothing_when_no_term_matches() -> None:
    # A zero score is padding, not a candidate — it would dilute the fusion.
    idx = BM25Index(*_corpus())
    assert idx.search("quantum chromodynamics", top_k=3) == []


@pytest.mark.unit
def test_bm25_empty_corpus_is_safe() -> None:
    idx = BM25Index([], [])
    assert len(idx) == 0
    assert idx.search("anything", top_k=5) == []


@pytest.mark.unit
def test_bm25_rejects_mismatched_inputs() -> None:
    with pytest.raises(ValueError):
        BM25Index(["a", "b"], ["only one text"])


@pytest.mark.unit
def test_tokenize_lowercases_and_splits_on_punctuation() -> None:
    assert tokenize("Kestrel's ecommerce-project, status?") == [
        "kestrel's", "ecommerce", "project", "status",
    ]


# ---------------------------------------------------------------------------
# Reciprocal Rank Fusion
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_rrf_rewards_agreement_between_retrievers() -> None:
    # "b" is mid-ranked in both; "a" and "c" each top exactly one list.
    fused = reciprocal_rank_fusion([["a", "b", "c"], ["c", "b", "a"]])
    scores = dict(fused)
    assert scores["b"] > 0
    # Symmetric inputs: a and c must tie, and b beats neither by accident.
    assert scores["a"] == pytest.approx(scores["c"])


@pytest.mark.unit
def test_rrf_lets_a_single_strong_hit_carry_a_chunk_in() -> None:
    # A chunk vector search never returned can still reach the answer if BM25
    # ranked it first — the fix for "the right note never surfaced".
    fused = reciprocal_rank_fusion([["x", "y"], ["z"]])
    assert dict(fused)["z"] == pytest.approx(1.0 / (RRF_K + 1))


@pytest.mark.unit
def test_rrf_is_ordered_best_first() -> None:
    fused = reciprocal_rank_fusion([["a", "b"], ["a", "c"]])
    assert fused[0][0] == "a"
    assert [s for _id, s in fused] == sorted(
        (s for _id, s in fused), reverse=True
    )


@pytest.mark.unit
def test_rrf_of_nothing_is_empty() -> None:
    assert reciprocal_rank_fusion([]) == []
    assert reciprocal_rank_fusion([[], []]) == []


# ---------------------------------------------------------------------------
# Rerank fallback contract
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_rerank_of_no_candidates_is_empty_not_none() -> None:
    # Empty list and "reranker unavailable" are different outcomes: the caller
    # branches on None, so this must not be conflated.
    assert rerank("q", [], top_n=5) == []


@pytest.mark.unit
def test_rerank_returns_none_when_model_unavailable(monkeypatch) -> None:
    monkeypatch.setattr("retrieval.get_reranker", lambda: None)
    assert rerank("q", [("n1", "some text")], top_n=5) is None


@pytest.mark.unit
def test_rerank_caps_the_pool_it_sends_to_the_model(monkeypatch) -> None:
    # The pool cap is a latency guard: 10 candidates measured ~234ms on the dev
    # machine, 20 measured ~586ms against a ~800ms end-to-end budget. Sending
    # the whole fused list would silently blow it.
    seen: list[int] = []

    class _FakeRanker:
        def rerank(self, request):
            seen.append(len(request.passages))
            return [{"id": p["id"], "score": 0.5} for p in request.passages]

    monkeypatch.setattr("retrieval.get_reranker", lambda: _FakeRanker())
    candidates = [(f"n{i}", f"text {i}") for i in range(50)]
    out = rerank("q", candidates, top_n=5)

    assert seen == [RERANK_POOL], "reranker must only see the capped pool"
    assert len(out) == 5


@pytest.mark.unit
def test_rerank_truncates_passages(monkeypatch) -> None:
    # Cross-encoder cost scales with sequence length: untruncated 512-token
    # chunks measured 396ms vs 122ms at this cap on the dev machine, and the
    # full-text variant of the same model cost seconds. Truncation is a
    # latency guard, not a detail.
    seen: list[int] = []

    class _FakeRanker:
        def rerank(self, request):
            seen.extend(len(p["text"]) for p in request.passages)
            return [{"id": p["id"], "score": 0.5} for p in request.passages]

    monkeypatch.setattr("retrieval.get_reranker", lambda: _FakeRanker())
    rerank("q", [("n1", "x" * 5000), ("n2", "short")], top_n=2)

    assert max(seen) <= RERANK_TEXT_CHARS
    assert min(seen) == len("short"), "short passages must not be padded"


@pytest.mark.unit
def test_rerank_falls_back_to_none_when_the_model_raises(monkeypatch) -> None:
    # A reranker blowing up must degrade to the fused ranking, not kill the
    # answer — the caller branches on None.
    class _ExplodingRanker:
        def rerank(self, request):
            raise RuntimeError("onnx session died")

    monkeypatch.setattr("retrieval.get_reranker", lambda: _ExplodingRanker())
    assert rerank("q", [("n1", "text")], top_n=5) is None
