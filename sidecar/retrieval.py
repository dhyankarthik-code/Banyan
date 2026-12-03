"""
Retrieval stages for the live answer path: query cleanup → hybrid search →
rank fusion → cross-encoder rerank.

Why this exists (2026-07-27 live test): vector-only retrieval over raw STT text
returned notes with no bearing on the question — an "ecommerce project status"
ask pulled `personal_journal` and `seo_notes`, while the one genuinely
relevant note (`Kestrel_Collaboration_Plan`) only surfaced on the third, most
specific phrasing. Three causes, one stage each here:

  1. The query WAS the raw transcript, fillers and false starts included, so
     the embedding drifted off-topic       → `clean_query`
  2. MiniLM embeddings fumble rare proper nouns ("Kestrel", "ORBIX") that BM25
     matches exactly                        → `BM25Index` + `reciprocal_rank_fusion`
  3. Cosine similarity ranks topically-adjacent chunks above the answering one
                                            → `rerank`

Dependency note: BM25 uses `rank_bm25` (pure Python, numpy-only). Reranking
uses `flashrank` (ONNX runtime) rather than the sentence-transformers
CrossEncoder already in the stack — measured 3-4x faster for identical ranking
quality, which is what makes it affordable on the live path at all. Both are
new PyInstaller surface: rank_bm25 is trivially bundled, onnxruntime needs its
hook, and FlashRank's model is downloaded to CF_DATA_DIR at runtime.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Iterable, Optional, Sequence

log = logging.getLogger("cf-sidecar.retrieval")

# ---------------------------------------------------------------------------
# 1. Query cleanup — spoken question → retrieval query
# ---------------------------------------------------------------------------

# Disfluencies and hedges that carry no retrieval signal. Matched as whole
# words only, so "so" inside "solar" survives.
_FILLERS = {
    "um", "uh", "erm", "hmm", "ah", "oh", "eh", "like", "okay", "ok",
    "so", "well", "just", "actually", "basically", "literally", "really",
    "yeah", "yep", "right", "now", "then", "please", "kindly",
}

# Lead-ins that frame a question without describing its subject. Stripped from
# the FRONT only — "tell me about the Kestrel retainer" should retrieve on
# "Kestrel retainer", but a mid-sentence "can you" is left alone.
_LEAD_INS = (
    "can you give me a detailed explanation of",
    "could you give me a detailed explanation of",
    "give me a detailed explanation of",
    "can you walk me through",
    "could you walk me through",
    "can you tell me about",
    "could you tell me about",
    "can you explain",
    "could you explain",
    "walk me through",
    "tell me about",
    "give me",
    "tell me",
    "show me",
    "explain",
    "describe",
    "what is the status of",
    "what's the status of",
    "what is the",
    "what's the",
    "what are the",
    "do you know",
    "i want to know",
    "i would like to know",
)

_WORD_RE = re.compile(r"[A-Za-z0-9']+")


def clean_query(raw: str) -> str:
    """Turn a spoken utterance into a retrieval query.

    Strips lead-in framing, filler words, and immediate word repeats (STT
    stutter), while preserving casing of the remaining tokens so proper nouns
    stay intact for BM25. Falls back to the original text when cleanup would
    leave nothing — an over-aggressive strip must never produce an empty query.
    """
    if not raw or not raw.strip():
        return ""

    text = raw.strip().rstrip("?.!,")
    lowered = text.lower()

    # Peel lead-ins repeatedly: "can you give me a detailed explanation of the
    # status of X" sheds two layers before reaching the subject.
    changed = True
    while changed:
        changed = False
        stripped = lowered.lstrip()
        for lead in _LEAD_INS:
            if stripped.startswith(lead):
                cut = len(lowered) - len(stripped) + len(lead)
                text = text[cut:].lstrip()
                lowered = text.lower()
                changed = True
                break

    words = text.split()
    kept: list[str] = []
    for w in words:
        core = w.strip(".,!?\"'").lower()
        if core in _FILLERS:
            continue
        # Collapse immediate repeats ("the the project", "what what is").
        if kept and kept[-1].strip(".,!?\"'").lower() == core:
            continue
        kept.append(w)

    cleaned = " ".join(kept).strip()
    if not cleaned:
        # Everything was filler/lead-in — the raw text is a better query than
        # an empty string (which retrieves arbitrary chunks).
        return raw.strip()
    return cleaned


def tokenize(text: str) -> list[str]:
    """Lowercased word tokens for BM25 indexing and querying."""
    return [t.lower() for t in _WORD_RE.findall(text)]


# ---------------------------------------------------------------------------
# 2. BM25 lexical index
# ---------------------------------------------------------------------------


class BM25Index:
    """Lexical index over the vault's chunks, complementing vector search.

    Built from the same nodes the vector index holds, so both retrievers see
    an identical corpus. Construction is O(corpus); querying is O(corpus) with
    numpy inner loops — a few milliseconds at vault scale.
    """

    def __init__(self, node_ids: Sequence[str], texts: Sequence[str]) -> None:
        from rank_bm25 import BM25Okapi

        if len(node_ids) != len(texts):
            raise ValueError("node_ids and texts must be the same length")
        self._node_ids = list(node_ids)
        corpus = [tokenize(t) for t in texts]
        # BM25Okapi divides by average doc length; an all-empty corpus would
        # make that zero, so guard rather than build a landmine.
        self._usable = bool(corpus) and any(corpus)
        self._bm25 = BM25Okapi(corpus) if self._usable else None

    def __len__(self) -> int:
        return len(self._node_ids)

    def search(self, query: str, top_k: int) -> list[tuple[str, float]]:
        """Top-`top_k` (node_id, score) pairs, best first. Empty when unusable."""
        if not self._usable or top_k <= 0:
            return []
        tokens = tokenize(query)
        if not tokens:
            return []
        scores = self._bm25.get_scores(tokens)
        ranked = sorted(
            zip(self._node_ids, scores), key=lambda p: p[1], reverse=True
        )
        # A zero BM25 score means no query term appeared — that is not a
        # candidate, it is padding, and it dilutes the fusion.
        return [(nid, float(s)) for nid, s in ranked[:top_k] if s > 0.0]


# ---------------------------------------------------------------------------
# 3. Reciprocal Rank Fusion
# ---------------------------------------------------------------------------

# Industry-default damping constant. Rank-only fusion sidesteps the
# score-incompatibility problem between cosine similarity and BM25 scores,
# which have no common scale.
RRF_K = 60


def reciprocal_rank_fusion(
    rankings: Iterable[Sequence[str]], k: int = RRF_K
) -> list[tuple[str, float]]:
    """Fuse ranked id lists into one ordering by summed 1/(k + rank).

    Each input is a list of ids best-first. Ids absent from a ranking simply
    contribute nothing from it, so a strong hit in either retriever can carry
    a chunk into the final set.
    """
    fused: dict[str, float] = {}
    for ranking in rankings:
        for rank, node_id in enumerate(ranking):
            fused[node_id] = fused.get(node_id, 0.0) + 1.0 / (k + rank + 1)
    return sorted(fused.items(), key=lambda p: p[1], reverse=True)


# ---------------------------------------------------------------------------
# 4. Cross-encoder reranking (FlashRank / ONNX)
# ---------------------------------------------------------------------------

# Reranker config. There is a REAL speed/accuracy fork here, measured on the
# actual vault (627 chunks, ~1,670 chars each) on 2026-07-27 — do not change
# these constants without re-running `benchmark_retrieval.py`.
#
# Cross-encoder cost scales with both pool size and sequence length, so the
# obvious setup (MiniLM-L-12 over full 512-token chunks) costs 5.6 SECONDS —
# seven times the entire end-to-end budget.
#
#   config                                  | rerank | verdict
#   TinyBERT-L-2  pool 10, trunc 800        |  150ms | 6/7 golden cases
#   MiniLM-L-12   pool  5, trunc 400        |  738ms | 7/7 golden cases
#   MiniLM-L-12   pool  5, trunc 250        |  496ms | misses true positives
#   MiniLM-L-12   pool 10, trunc 800        | 2313ms | 7/7, unaffordable
#   MultiBERT-L-12                          | 6137ms | badly calibrated, reject
#
# TinyBERT is ~5x faster and agrees with MiniLM-L-12 on clearly-phrased
# questions, but it is POORLY CALIBRATED on vague ones: for a mangled
# "is the project status of the ecommerce project" it scored an irrelevant
# tech_stack chunk 0.991 — higher than it scored a genuinely correct match
# elsewhere (0.819). No confidence floor can separate those, so that miss
# cannot be tuned away; MiniLM-L-12 scores the same chunk 0.024.
#
# Default is the FAST config: the product thesis is latency, the live path is
# already over budget on LLM TTFT alone, and `KNOWLEDGE_SYSTEM_PROMPT` is a
# second line of defence (it instructs the model to say so when the notes
# don't answer). Set CF_RERANK_PROFILE=accurate to trade ~590ms for the
# calibration, or CF_RERANK=off to skip reranking entirely.
#
# Truncation note: 250 chars was measured as too aggressive — it dropped a
# true positive from 0.532 to 0.063, below the abstain floor. The answering
# content sits deeper in a chunk than the first sentence.
_PROFILE = os.environ.get("CF_RERANK_PROFILE", "fast").strip().lower()

if _PROFILE == "accurate":
    RERANK_MODEL_ID = "ms-marco-MiniLM-L-12-v2"
    RERANK_TEXT_CHARS = 400
    RERANK_POOL = 5
else:
    RERANK_MODEL_ID = "ms-marco-TinyBERT-L-2-v2"
    RERANK_TEXT_CHARS = 800
    RERANK_POOL = 10

# Where FlashRank unpacks its model. Must be writable in the bundled app, so
# it follows CF_DATA_DIR rather than the library's default (which resolves
# relative to the install directory).
_CACHE_DIR = os.path.join(
    os.environ.get(
        "CF_DATA_DIR",
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data")),
    ),
    "rerank_model",
)

# Reranking is on unless explicitly disabled — set CF_RERANK=off to fall back
# to the fused ranking (and the cosine confidence gate) on slow hardware.
RERANK_ENABLED = os.environ.get("CF_RERANK", "auto").strip().lower() != "off"

_reranker = None
_reranker_failed = False


def get_reranker():
    """Lazily load the reranker, or return None if unavailable/disabled.

    Reranking is an enhancement, not a hard requirement: if the model can't be
    fetched (offline first run, no cache) retrieval still works on the fused
    ranking alone. The failure is logged once, not per query.
    """
    global _reranker, _reranker_failed
    if not RERANK_ENABLED:
        return None
    if _reranker is not None or _reranker_failed:
        return _reranker
    try:
        from flashrank import Ranker

        os.makedirs(_CACHE_DIR, exist_ok=True)
        _reranker = Ranker(model_name=RERANK_MODEL_ID, cache_dir=_CACHE_DIR)
        log.info("Reranker loaded (%s)", RERANK_MODEL_ID)
    except Exception:  # noqa: BLE001
        _reranker_failed = True
        log.warning(
            "Reranker unavailable — falling back to fused ranking", exc_info=True
        )
    return _reranker


def warm_reranker() -> None:
    """Load the reranker ahead of the first question.

    Called during session prep so the model download and first load never land
    inside a live answer, where they would blow the latency budget outright.
    """
    get_reranker()


def rerank(
    query: str, candidates: Sequence[tuple[str, str]], top_n: int
) -> Optional[list[tuple[str, float]]]:
    """Rerank `(node_id, text)` candidates against `query`.

    Returns `(node_id, score)` pairs best-first, trimmed to `top_n`, or None
    when the reranker is unavailable so the caller can fall back to the fused
    order. Scores are calibrated 0-1 relevance, which the confidence gate
    thresholds on — far sharper than cosine at separating "answers this" from
    "shares vocabulary with this".
    """
    if not candidates:
        return []
    model = get_reranker()
    if model is None:
        return None
    try:
        from flashrank import RerankRequest

        passages = [
            {"id": nid, "text": text[:RERANK_TEXT_CHARS]}
            for nid, text in candidates[:RERANK_POOL]
        ]
        results = model.rerank(RerankRequest(query=query, passages=passages))
        scored = [(r["id"], float(r["score"])) for r in results]
        scored.sort(key=lambda p: p[1], reverse=True)
        return scored[:top_n]
    except Exception:  # noqa: BLE001
        log.warning("Rerank failed — falling back to fused ranking", exc_info=True)
        return None
