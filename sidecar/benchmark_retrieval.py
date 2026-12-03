"""
Retrieval regression benchmark against a real, indexed vault.

Not part of the pytest suite: it builds an embedding index and (for
reranking) downloads a model, so it is a manual check to run after touching
anything in `retrieval.py` or the gating constants in `rag_engine.py`.

By default it indexes the bundled fixture vault (`tests/fixtures/fake_vault`)
into a throwaway data dir, so anyone can run it. The golden set below is
written for that vault; point `--vault` at your own notes only together with
your own golden set.

Each case asserts the VERDICT (answer vs abstain) and, for answers, that an
expected note appears in the cited sources. It deliberately does NOT assert
exact scores — those move with the model, and pinning them would make this a
change-detector instead of a regression test.

Usage:
  python benchmark_retrieval.py                 # fixture vault, temp index
  CF_RERANK_PROFILE=accurate python benchmark_retrieval.py

Exit code is 0 when every case matches, 1 otherwise, so it can gate a release.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
import warnings
from dataclasses import dataclass, field
from pathlib import Path

warnings.filterwarnings("ignore")

HERE = Path(__file__).resolve().parent
DEFAULT_VAULT = HERE / "tests" / "fixtures" / "fake_vault"
DEFAULT_DATA_DIR = HERE / ".bench-data"


@dataclass(frozen=True)
class Case:
    """One golden-set question.

    `expect_answer=False` means the vault genuinely cannot answer this and the
    engine must abstain — a wrong answer here is worse than no answer.
    `expect_sources` are substrings; any one matching a cited source passes.
    """

    question: str
    expect_answer: bool
    expect_sources: tuple[str, ...] = field(default=())
    note: str = ""
    # True when the outcome is known to differ between reranker profiles. Such
    # a case reports WARN instead of FAIL so the benchmark stays usable as a
    # release gate on the fast profile, while still surfacing the difference.
    profile_sensitive: bool = False


GOLDEN_SET: tuple[Case, ...] = (
    # --- Questions the fixture vault answers --------------------------------
    Case(
        "so um what monthly fee did we agree for the acme q3 deal",
        expect_answer=True,
        expect_sources=("Acme Q3 deal",),
        note="Spoken-style filler; query cleanup should strip the lead-in.",
    ),
    Case(
        "what is the standard retainer scope cap",
        expect_answer=True,
        expect_sources=("Retainer terms",),
    ),
    Case(
        "which outside counsel does our legal review",
        expect_answer=True,
        expect_sources=("Legal review",),
        note="Answer hinges on a rare proper noun (Hartwell & Lin) — BM25's job.",
    ),
    Case(
        "how much can discounts stack up to",
        expect_answer=True,
        expect_sources=("Discount policy",),
    ),
    # --- Must abstain: nothing in the vault covers these --------------------
    Case("what is the capital of mongolia", expect_answer=False),
    Case("how do i change a car tyre", expect_answer=False),
)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--verbose", "-v", action="store_true", help="show every cited source"
    )
    ap.add_argument(
        "--vault", default=str(DEFAULT_VAULT),
        help="vault to index (default: the bundled fixture vault)",
    )
    args = ap.parse_args()

    os.environ.setdefault("CF_DATA_DIR", str(DEFAULT_DATA_DIR))
    vault = str(Path(args.vault).resolve())
    print(f"vault: {vault}")
    print(f"data:  {os.environ['CF_DATA_DIR']}")

    # Imported only after CF_DATA_DIR is set: rag_engine resolves its storage
    # paths at import time.
    import rag_engine
    import vault_parser
    from retrieval import RERANK_MODEL_ID, clean_query, warm_reranker

    engine = rag_engine.CFRagEngine("sk-benchmark-no-calls")
    t0 = time.time()
    asyncio.run(engine.load_or_build(vault, vault_parser.ObsidianVaultParser(vault)))
    engine._ensure_index()
    engine._ensure_bm25()
    warm_reranker()
    print(f"warm-up: {time.time() - t0:.1f}s   reranker: {RERANK_MODEL_ID}")

    # One throwaway query so the first real case isn't paying cold-path cost.
    engine._retrieve_hybrid("warm up")

    failures: list[str] = []
    warnings_: list[str] = []
    timings: list[float] = []

    print(f"\n{'':4} {'verdict':8} {'ms':>5} {'conf':>6}  question")
    print("-" * 78)

    for case in GOLDEN_SET:
        t = time.time()
        nodes, confidence, scale = engine._retrieve_hybrid(case.question)
        elapsed_ms = (time.time() - t) * 1000
        timings.append(elapsed_ms)

        floor = (
            rag_engine.ABSTAIN_RERANK_FLOOR
            if scale == "rerank"
            else rag_engine.ABSTAIN_SIMILARITY_FLOOR
        )
        answered = confidence >= floor
        sources = [rag_engine._node_source(n) for n in nodes] if answered else []

        problem = ""
        if answered != case.expect_answer:
            problem = f"expected {'ANSWER' if case.expect_answer else 'ABSTAIN'}"
        elif answered and case.expect_sources:
            if not any(
                want in src for want in case.expect_sources for src in sources
            ):
                problem = f"no source matching {case.expect_sources}"

        if problem and case.profile_sensitive:
            warnings_.append(f"{case.question[:60]!r}: {problem}")
            mark = "WARN"
        elif problem:
            failures.append(f"{case.question[:60]!r}: {problem}")
            mark = "FAIL"
        else:
            mark = "ok"

        verdict = "ANSWER" if answered else "ABSTAIN"
        print(
            f"{mark:4} {verdict:8} {elapsed_ms:5.0f} {confidence:6.3f}  "
            f"{case.question[:52]}"
        )
        if problem:
            print(f"{'':4} |- {problem}; got {sources}")
        elif args.verbose:
            print(f"{'':4} |-cleaned: {clean_query(case.question)[:64]}")
            if sources:
                print(f"{'':4} |-sources: {sources}")

    timings.sort()
    median = timings[len(timings) // 2]
    print("-" * 78)
    print(f"retrieval: median {median:.0f}ms   max {timings[-1]:.0f}ms")

    if warnings_:
        print(f"\n{len(warnings_)} profile-sensitive case(s) diverged:")
        for w in warnings_:
            print(f"  - {w}")
        print("  (expected on the fast profile; CF_RERANK_PROFILE=accurate fixes)")

    if failures:
        print(f"\n{len(failures)}/{len(GOLDEN_SET)} FAILED:")
        for f in failures:
            print(f"  - {f}")
        return 1

    print(f"\n{len(GOLDEN_SET) - len(warnings_)}/{len(GOLDEN_SET)} cases passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
