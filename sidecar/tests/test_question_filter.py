"""
Tests for the local question-gate added to transcriber.py.

Deepgram tells us when an utterance ended; this filter decides whether the
utterance is worth running through RAG + Groq. Goal: cut the false-positive
rate on side comments, statements, and acknowledgements during a call.
"""

from __future__ import annotations

import pytest

from transcriber import (
    _build_options,
    _looks_like_question,
    _question_similarity,
    _DEBOUNCE_SIMILARITY,
)


@pytest.mark.unit
@pytest.mark.parametrize(
    "text",
    [
        "what was the acme rate",
        "When did legal sign off",
        "where is the scope template stored",
        "Who is the northwind champion at acme",
        "why are we doing it this way",
        "how do we approach competitive deals",
        "which pricing structure applies here",
        "can you remind me of the retainer terms",
        "could you walk me through phoenix progress",
        "is the discount approved",
        "are we still on track",
        "do we work with manufacturers",
        "did we promise anything on data residency",
        "have we scoped it yet",
        "should we offer a discount on this one",
        "this is a statement that ends with a question?",
    ],
)
def test_obvious_questions_pass(text: str) -> None:
    assert _looks_like_question(text), f"expected question: {text!r}"


@pytest.mark.unit
@pytest.mark.parametrize(
    "text",
    [
        "yeah let's do that",
        "sounds good to me",
        "i think we should ship it",
        "the acme deal closed last week",
        "okay moving on",
        "alright cool",
        "let me check that and get back to you",
        "my point is that scope creep kills retainers",
    ],
)
def test_statements_filtered_out(text: str) -> None:
    assert not _looks_like_question(text), f"expected non-question: {text!r}"


@pytest.mark.unit
def test_empty_string_is_not_a_question() -> None:
    assert not _looks_like_question("")
    assert not _looks_like_question("   ")


@pytest.mark.unit
def test_long_monologue_starting_with_aux_verb_is_not_a_question() -> None:
    # A long statement that merely begins with "is"/"can" is a monologue, not
    # a question — this was firing spurious answers during continuous speech.
    monologue = (
        "is the thing we keep coming back to here that we really need to think "
        "about scope before we commit to anything on the retainer side of things"
    )
    assert not _looks_like_question(monologue)


@pytest.mark.unit
def test_long_utterance_with_question_mark_still_passes() -> None:
    # An explicit question mark overrides the length guard, in any language.
    long_q = (
        "so given everything we discussed about pricing and scope and the "
        "timeline, do you think we should still offer them the discount?"
    )
    assert _looks_like_question(long_q)


# ---------------------------------------------------------------------------
# Regression: utterances from the 2026-07-27 live test session. The old gate
# (single starter list + hard 14-word cap) silently dropped the imperative and
# long-modal asks below, which was reported as "it only answers what/why
# questions".
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "text",
    [
        # Imperative ask, ends in "." — dropped by the old gate.
        "Give me a detailed explanation of is the project status of the ecommerce project.",
        # 21-word person-directed modal ask, no "?" — over the old 14-word cap.
        "Can you give me a detailed explanation of the status of the ecommerce project that is associated with the Kestrel",
        # Imperative openers that must pass.
        "tell me about the pricing model we agreed with acme",
        "show me the onboarding checklist for new retainers",
        "explain how the discount approval process works here",
        "walk me through the phoenix migration timeline",
        # Politeness cue near the start, opener not in any starter list.
        "so please describe the current state of the ecommerce project",
    ],
)
def test_live_session_asks_pass(text: str) -> None:
    assert _looks_like_question(text), f"expected question: {text!r}"


@pytest.mark.unit
@pytest.mark.parametrize(
    "text",
    [
        # Bare aux opener on a long statement must STAY filtered (the original
        # spurious-answer bug) — person-directed check must not regress this.
        "is the thing we keep coming back to here that we really need to think about scope",
        # Imperative verbs mid-sentence don't make a statement a question.
        "we should give them the revised quote tomorrow",
        # "let me" is the speaker narrating, not asking.
        "let me give you some background on the account first",
    ],
)
def test_gate_v2_still_filters_statements(text: str) -> None:
    assert not _looks_like_question(text), f"expected non-question: {text!r}"


@pytest.mark.unit
def test_repeat_question_scores_above_debounce_bar() -> None:
    # Near-verbatim repeat (the 2026-07-27 session asked the same thing twice
    # in a row) → suppressed.
    a = "What is the status of the ecommerce project?"
    b = "What is the status of the ecommerce project"
    assert _question_similarity(a, b) >= _DEBOUNCE_SIMILARITY


@pytest.mark.unit
def test_rephrased_question_scores_below_debounce_bar() -> None:
    # Adding entities/detail is a NEW ask and must not be suppressed.
    a = "What is the status of the ecommerce project?"
    b = (
        "Can you give me a detailed explanation of the status of the "
        "ecommerce project that is associated with the Kestrel"
    )
    assert _question_similarity(a, b) < _DEBOUNCE_SIMILARITY


@pytest.mark.unit
def test_deepgram_utterance_end_uses_supported_minimum() -> None:
    assert _build_options("multi").to_dict()["utterance_end_ms"] == "1000"


@pytest.mark.unit
def test_build_options_passes_through_language() -> None:
    assert _build_options("ta").to_dict()["language"] == "ta"
    assert _build_options("multi").to_dict()["language"] == "multi"
