"""
CF RAG Engine — vector-only retrieval.

Why vector-only: LightRAG's knowledge-graph build extracts entities with an LLM
call per chunk (~5k tokens each), which burns rate limit and money on any
hosted LLM. Here, indexing uses LOCAL embeddings only (sentence-transformers
all-MiniLM-L6-v2) — zero LLM calls — and the hosted LLM makes just ONE short
synthesis call per question.

Stack:
  - Embeddings:  all-MiniLM-L6-v2 via HuggingFaceEmbedding (local, free)
  - Index:       LlamaIndex VectorStoreIndex (persisted to CF_DATA_DIR)
  - LLM:         OpenAI — gpt-4.1-nano live answers, gpt-4.1-mini summaries.
                 Switched from Groq llama-3.1-8b-instant on 2026-07-14 (product call:
                 paid OpenAI credits beat Groq free-tier rate limits). NOTE:
                 measured TTFT ~650-750ms vs Groq's ~50-70ms, so the 800ms e2e
                 budget is now tight — revisit if live answers feel slow.

Graph / multi-hop retrieval can return later; the live path stays vector-only.
"""

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterator, Callable, Iterable, Optional

# Progress callback: (notes_done, notes_total) -> None. Fired on the WORKER
# thread during a rebuild/incremental embed, so implementations must marshal
# back to the event loop themselves (see main.py's emitter).
ProgressFn = Callable[[int, int], None]

# Emit a progress tick at most every N notes during a full rebuild — enough to
# animate a bar without spamming the WS on a large vault.
_PROGRESS_EVERY = 5

from openai import AsyncOpenAI, RateLimitError
from llama_index.core import (
    Document,
    Settings,
    StorageContext,
    VectorStoreIndex,
    load_index_from_storage,
)
from llama_index.core.utils import set_global_tokenizer
from llama_index.embeddings.huggingface import HuggingFaceEmbedding

from vault_parser import (
    compute_vault_file_map,
    compute_vault_fingerprint,
    fingerprint_from_map,
)
from retrieval import (
    BM25Index,
    clean_query,
    reciprocal_rank_fusion,
    rerank,
)

log = logging.getLogger("cf-sidecar.rag")


class RateLimitedError(RuntimeError):
    """The answer model returned 429 on the LIVE path — the key works, the
    account is just throttled or out of quota. Raised instead of letting the
    SDK retry silently for 16s+ (which outlives the UI's 15s thinking
    watchdog, so the answer streamed into a question the UI had already
    abandoned)."""

# TTFT is the constraint on the live path — nano is the fastest OpenAI model
# (~650-750ms TTFT measured 2026-07-14). The summary path has no latency
# pressure, so it gets the smarter mini.
LIVE_MODEL = "gpt-4.1-nano"
SUMMARY_MODEL = "gpt-4.1-mini"
LIVE_MAX_TOKENS = 320
LIVE_TEMPERATURE = 0.1

EMBED_MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"

# Keep chunks small so the retrieved context per query stays small — prompt
# processing latency and token cost both scale with it (top_k chunks + prompt).
CHUNK_SIZE = 512
RETRIEVAL_TOP_K = 5

# Hybrid retrieval: each retriever contributes this many candidates, they are
# RRF-fused, and the cross-encoder reranks the fused pool down to
# RETRIEVAL_TOP_K. A wider pool costs a few ms of rerank but is what lets a
# chunk that vector search ranked 12th reach the answer.
CANDIDATE_TOP_K = 20

# Confidence gate — two scales, because the two paths score differently.
#
# ABSTAIN_SIMILARITY_FLOOR grades MiniLM cosine (related vault content lands
# ~0.45-0.75, unrelated ~0.10-0.30) and applies when reranking is unavailable.
# ABSTAIN_RERANK_FLOOR grades the cross-encoder's calibrated 0-1 relevance,
# which separates "answers this question" from "shares vocabulary with it" far
# more sharply — so it can sit higher without over-abstaining.
# The rerank floor sits in the gap measured on the real vault (2026-07-27):
# notes that genuinely answer scored 0.82-0.99, everything else 0.00-0.12.
ABSTAIN_SIMILARITY_FLOOR = 0.30
ABSTAIN_RERANK_FLOOR = 0.20
ABSTAIN_ANSWER = (
    "Your vault doesn't seem to cover this — no closely matching notes found."
)

# How many trailing transcript lines the KNOWLEDGE path receives as light
# background. The full transcript is dominated by the question itself and
# pulls the model into describing the call instead of answering.
CONTEXT_TRANSCRIPT_LINES = 6


def _tail_lines(text: str, n: int) -> str:
    """Last `n` non-empty lines of `text` ("" when there are none)."""
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    return "\n".join(lines[-n:])

DATA_DIR = os.environ.get(
    "CF_DATA_DIR",
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data")),
)
VECTOR_DIR = os.path.join(DATA_DIR, "vector_index")
# Sidecar of the persisted index: which vault produced it and its fingerprint.
# Lets us LOAD the index on session start instead of re-embedding every time,
# rebuilding only when the vault actually changed.
META_PATH = os.path.join(VECTOR_DIR, "meta.json")
# A LlamaIndex persist writes docstore.json; its presence is our cheap signal
# that a real index exists on disk.
_INDEX_MARKER = os.path.join(VECTOR_DIR, "docstore.json")

# Routed prompts — the CODE picks which one applies (the `about_call` branch
# in stream_answer), so the model never has to juggle conditional rules.
# The old single prompt mixed "describe the call" and "answer from notes" in
# one instruction set; on the 2026-07-27 live test gpt-4.1-nano fell into
# describe mode on knowledge questions and returned useless paraphrases
# ("They are asking about the status of...") instead of answers.
KNOWLEDGE_SYSTEM_PROMPT = """You answer questions for someone on a live call, using ONLY the NOTES provided from their personal vault.

- Answer the question itself, directly, with concrete facts from the notes.
- NEVER describe or restate the question. Never write "They are asking about...". The user heard the question; they need the ANSWER.
- If the notes genuinely don't contain the answer, say exactly that in one short sentence (e.g. "Your vault has nothing on the ecommerce project status.") — never pad, never invent.

1-3 sentences. No preamble. Direct and useful."""

CALL_SYSTEM_PROMPT = """You answer questions about a live call using ONLY the transcript provided.

- Describe what is actually being discussed, in plain language.
- If asked what was just said or asked, report it faithfully.
- If the transcript is too thin to tell, say so in one short sentence.

1-3 sentences. No preamble."""

SUMMARY_SYSTEM_PROMPT = """You write a rich, detailed post-call briefing for the person who was on the call ("You" = the user, captured via microphone; "the other party"/"participant" arrives via system audio). The transcript mixes both speakers and contains speech-to-text noise — infer intent, never quote verbatim except short illustrative quotes where they add real signal. Be specific and concrete: name the actual products, people, dates, numbers, and commitments that came up. Do not pad, do not invent facts that aren't supported by the transcript.

TODAY'S DATE is provided in the user message. Use it to convert relative time phrases ("within a week", "next Saturday", "in three weeks") into concrete calendar dates for Action Items.

Output GitHub-flavored markdown ONLY, using exclusively these constructs: `#` (one H1 title), `###` (section headers), `-` bullets, two-space-indented `  -` nested bullets, `- [ ]` task checkboxes, and `**bold**` labels. NO tables, NO code fences, NO other markdown, NO preamble, NO sign-off.

Return EXACTLY this structure (omit a section's optional lines only where the rules say so; always keep all five `###` sections):

# <Short, specific title for the call>

### Executive Summary
- **<Theme label>:** <1-2 sentence point>
(3-5 bullets, each led by a bold thematic label capturing a distinct takeaway.)

### For You
- **Actionable Items:**
  - **<Label>:** <what You specifically must do>
  (one or more nested bullets covering everything You committed to or were asked to do.)
- **Direct Feedback:** <any feedback aimed at You during the call; OMIT this entire line if there was none>

### Topics Discussed
- **<Topic>**
  - <sub-point>
  (group the discussion into a few bold topics, each with indented sub-bullets. Use a short verbatim quote as a sub-bullet only when it is especially telling.)

### Action Items
- [ ] **<Owner>**: <task> — Due: <YYYY-MM-DD or "—"> (source: transcript)
(Owner is "You", "Unassigned", or a named person. Compute Due from relative phrases using TODAY'S DATE; use "—" when no timing was given. One checkbox per concrete commitment or follow-up.)

### Risks / Open Questions
- **<Label>:** <risk, concern, blocker, or unresolved question raised on the call>

Keep every line tight and information-dense."""

SUMMARY_MAX_TOKENS = 1400
SUMMARY_TEMPERATURE = 0.3

# Local embedding model, loaded once and shared across engine instances.
_embed_model: HuggingFaceEmbedding | None = None

_tokenizer_installed = False


def _install_local_tokenizer() -> None:
    """Register the MiniLM tokenizer as llama-index's global tokenizer.

    llama-index's default tokenizer is tiktoken's cl100k_base, which needs the
    dynamically-discovered `tiktoken_ext` plugin package — PyInstaller doesn't
    collect it, so the bundled sidecar died at index time with "Unknown
    encoding cl100k_base" — plus a network fetch of the BPE file on first use.
    The MiniLM tokenizer already ships with the embedding model on disk. Token
    counts only drive chunk sizing here, and MiniLM's wordpiece counts run at
    or above cl100k's, so chunks stay at-or-under CHUNK_SIZE and the prompt
    token budget is unaffected.
    """
    global _tokenizer_installed
    if _tokenizer_installed:
        return
    from transformers import AutoTokenizer

    tok = AutoTokenizer.from_pretrained(EMBED_MODEL_ID)
    # Counting runs over whole notes; lift the cap so encode() doesn't warn
    # about texts longer than the model's 512-token inference limit.
    tok.model_max_length = 10**9
    set_global_tokenizer(lambda text: tok.encode(text, add_special_tokens=False))
    _tokenizer_installed = True


def _get_embed_model() -> HuggingFaceEmbedding:
    global _embed_model
    if _embed_model is None:
        _install_local_tokenizer()
        _embed_model = HuggingFaceEmbedding(model_name=EMBED_MODEL_ID)
    return _embed_model


def _node_source(node) -> str:
    """Human-readable source label from a retrieved node's metadata."""
    meta = getattr(node, "metadata", None) or {}
    return meta.get("title") or meta.get("source") or "vault"


class _LexicalHit:
    """Adapter giving a raw docstore node the `NodeWithScore` surface the rest
    of the answer path expects.

    BM25 can surface a chunk that vector search never returned, so it has no
    similarity score — `score` is None, which the cosine fallback treats as
    "contributes no confidence" while still letting the chunk be reranked and
    cited.
    """

    __slots__ = ("node", "score")

    def __init__(self, node) -> None:
        self.node = node
        self.score = None

    @property
    def metadata(self) -> dict:
        return getattr(self.node, "metadata", None) or {}

    def get_content(self) -> str:
        return self.node.get_content()


# Cues that a question is about the live call rather than the vault. This
# GATES RETRIEVAL: a cue hit means we skip the vault entirely and answer from
# the transcript alone (vault chunks derail the 8B model on call questions).
# So cues must be anchored phrases that rarely appear in vault-knowledge
# questions — bare words like "summarize" or "the call" false-positive on
# things like "summarize the quarterly report" / "the call center metrics"
# and would silently bypass the vault.
_CONVERSATION_CUES = (
    "they talking", "he talking", "she talking", "talking about",
    "this call", "this meeting", "this conversation",
    "just said", "just say", "just mention", "just ask",
    "summarize this", "summarise this", "recap this", "recap the call",
    "what's going on", "what is going on",
    "what did they", "what are they", "what're they",
    "what did he", "what did she", "what is he", "what is she",
    "who said", "who is speaking", "being discussed",
    "what's happening", "what is happening", "said just now", "right now",
)


def _is_about_conversation(question: str) -> bool:
    q = question.lower()
    return any(cue in q for cue in _CONVERSATION_CUES)


# ---------------------------------------------------------------------------
# Persisted-index metadata (vault_path + fingerprint) — see load_or_build.
# ---------------------------------------------------------------------------
def _index_exists() -> bool:
    """True when a real persisted index sits in VECTOR_DIR."""
    return os.path.exists(_INDEX_MARKER)


def _read_meta() -> dict | None:
    """Read the persisted index metadata, or None if absent/unreadable."""
    try:
        with open(META_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_meta(meta: dict) -> None:
    """Persist index metadata next to the vector index."""
    os.makedirs(VECTOR_DIR, exist_ok=True)
    with open(META_PATH, "w", encoding="utf-8") as fh:
        json.dump(meta, fh)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def index_stats(vault_path: str) -> dict:
    """Authoritative stats about the persisted index for `vault_path`, read
    straight off disk — no engine instance and no active session required, so
    the Vault browser can query it any time.

    Reports what the RAG engine will actually answer from: the count of indexed
    notes (post-prune), embedded chunks, and when the index was last built. If
    no index exists for this vault (first run, vault moved, cleared), returns
    `indexed: False` with empty counts rather than another vault's numbers.

    A LEGACY meta.json (pre-`files`-map, written before 2026-07) also reports
    not-indexed: claiming "indexed" without a note count renders as the
    misleading "0 notes indexed" in the Vault browser. The index itself still
    loads fine — the next session start rewrites meta in the new format.
    """
    meta = _read_meta()
    usable = bool(
        _index_exists()
        and isinstance(meta, dict)
        and meta.get("vault_path") == vault_path
        and isinstance(meta.get("files"), dict)
    )
    if not usable:
        return {
            "vault_path": vault_path,
            "indexed": False,
            "notes": 0,
            "chunks": None,
            "indexed_at": None,
        }
    return {
        "vault_path": vault_path,
        "indexed": True,
        "notes": len(meta["files"]),
        "chunks": meta.get("chunks"),
        "indexed_at": meta.get("indexed_at"),
    }


class CFRagEngine:
    def __init__(self, openai_api_key: str):
        self._openai_api_key = openai_api_key
        self._openai: AsyncOpenAI | None = None
        self._index: VectorStoreIndex | None = None
        # Lexical half of hybrid retrieval, built lazily from the docstore on
        # first query and invalidated whenever the index changes.
        self._bm25: BM25Index | None = None
        os.makedirs(VECTOR_DIR, exist_ok=True)

        # Drive LlamaIndex with our local embeddings and NO LLM — we call the
        # answer model ourselves, so LlamaIndex must never reach OpenAI on its
        # own (its defaults would use different models and blow the budget).
        Settings.embed_model = _get_embed_model()
        Settings.llm = None
        Settings.chunk_size = CHUNK_SIZE

    # ------------------------------------------------------------------
    # OpenAI client — rebuilt whenever the key changes so a Settings update
    # actually takes effect without restarting the sidecar.
    # ------------------------------------------------------------------
    @property
    def openai_api_key(self) -> str:
        return self._openai_api_key

    @openai_api_key.setter
    def openai_api_key(self, value: str) -> None:
        self._openai_api_key = value or ""
        self._openai = None  # force re-create with the new key on next use

    def _client(self) -> AsyncOpenAI:
        if self._openai is None:
            self._openai = AsyncOpenAI(api_key=self._openai_api_key)
        return self._openai

    # ------------------------------------------------------------------
    # Indexing — local embeddings only (no LLM, no rate limit)
    # ------------------------------------------------------------------
    async def build_index(
        self,
        documents: list[Document],
        notes: Iterable[tuple[str, str]] | None = None,
        edges: Iterable[tuple[str, str]] | None = None,
        meta: dict | None = None,
        on_progress: Optional[ProgressFn] = None,
    ) -> None:
        """Build + persist a vector index from the vault. `notes`/`edges` (the
        wikilink graph) are accepted for interface compatibility but unused in
        the vector-only path. `meta` (vault_path + fingerprint) is persisted
        alongside the index so a later session can decide whether to reload it
        instead of re-embedding.

        When `on_progress` is given, documents are embedded one at a time so a
        real notes-done/total can be reported (the onboarding progress bar);
        otherwise the faster batched `from_documents` path is used. Both persist
        the identical index."""

        def _build() -> VectorStoreIndex:
            docs = [d for d in documents if d.text and d.text.strip()]
            if on_progress is None:
                idx = VectorStoreIndex.from_documents(docs, show_progress=False)
                idx.storage_context.persist(persist_dir=VECTOR_DIR)
                return idx
            # Progress path: start empty, insert per-note so each embed is
            # observable. Same insert() call the incremental path uses.
            total = len(docs)
            idx = VectorStoreIndex(nodes=[], show_progress=False)
            on_progress(0, total)
            for i, doc in enumerate(docs, 1):
                idx.insert(doc)
                if i == total or i % _PROGRESS_EVERY == 0:
                    on_progress(i, total)
            idx.storage_context.persist(persist_dir=VECTOR_DIR)
            return idx

        log.info("Building vector index (local embeddings) from %d docs...", len(documents))
        self._index = await asyncio.to_thread(_build)
        self._bm25 = None  # corpus changed — rebuild lexically on next query
        if meta is not None:
            _write_meta({**meta, **self._runtime_meta()})
        log.info("Vector index built and persisted to %s", VECTOR_DIR)

    async def load_or_build(
        self, vault_path: str, parser, on_progress: Optional[ProgressFn] = None
    ) -> bool:
        """Make the engine query-ready for `vault_path` as cheaply as possible.

        Three tiers, cheapest first:
          1. LOAD — index exists and the whole-vault fingerprint matches: just
             read it back, no embedding. Returns False.
          2. INCREMENTAL — index exists, same vault, but some notes changed and
             we have last run's per-file map: re-embed only the added/edited/
             removed notes. Returns True.
          3. REBUILD — first run, vault moved, legacy/corrupt meta, or a failed
             incremental: parse + embed the whole (pruned) vault. Returns True.

        The walk excludes junk/generated dirs (node_modules, .git, graphify-out,
        …), so neither the fingerprint nor the embed work is spent on files that
        aren't real knowledge.

        `parser` is an ObsidianVaultParser already constructed for this vault."""
        file_map = await asyncio.to_thread(compute_vault_file_map, vault_path)
        fingerprint = fingerprint_from_map(file_map)
        meta = _read_meta()
        same_vault = (
            _index_exists()
            and meta is not None
            and meta.get("vault_path") == vault_path
        )

        # 1) Fully cached — nothing changed since the last build. Just load.
        if same_vault and meta.get("fingerprint") == fingerprint:
            try:
                await asyncio.to_thread(self._load_from_storage)
                log.info("Loaded persisted vector index (fingerprint match) — no re-embed")
                return False
            except Exception:  # noqa: BLE001
                # A corrupt/partial index on disk shouldn't dead-end the
                # session; fall through and rebuild from the live vault.
                log.warning("Persisted index failed to load — rebuilding", exc_info=True)

        # 2) Some notes changed, but we have a per-file map from last time —
        # re-embed only the delta (add/edit/remove) instead of the whole vault.
        # Only when the changed surface is reasonable; a wholesale change falls
        # through to a clean rebuild.
        elif same_vault and isinstance(meta.get("files"), dict):
            try:
                applied = await asyncio.to_thread(
                    self._apply_incremental,
                    vault_path,
                    parser,
                    meta["files"],
                    file_map,
                    on_progress,
                )
                _write_meta(
                    {
                        "vault_path": vault_path,
                        "fingerprint": fingerprint,
                        "files": file_map,
                        **self._runtime_meta(),
                    }
                )
                log.info("Incremental reindex (%s) — no full re-embed", applied)
                return True
            except Exception:  # noqa: BLE001
                log.warning("Incremental reindex failed — full rebuild", exc_info=True)

        # 3) First run, vault moved, or no usable delta — full rebuild.
        documents = await asyncio.to_thread(parser.load_documents)
        notes = list(parser.iter_notes())
        edges = list(parser.iter_edges())
        await self.build_index(
            documents,
            notes,
            edges,
            meta={"vault_path": vault_path, "fingerprint": fingerprint, "files": file_map},
            on_progress=on_progress,
        )
        return True

    def _apply_incremental(
        self,
        vault_path: str,
        parser,
        old_map: dict,
        new_map: dict,
        on_progress: Optional[ProgressFn] = None,
    ) -> str:
        """Bring the persisted index up to date by touching only changed notes.

        Deletes the nodes for removed/edited files and (re)inserts added/edited
        ones, then persists. Runs on a worker thread (CPU embedding work).
        Returns a short "+added ~changed -removed" tag for the log.
        `on_progress(done, total)` ticks over the re-embedded (added+changed)
        notes so the UI shows movement even on a partial reindex."""
        index = self._ensure_index()
        old_keys = set(old_map)
        new_keys = set(new_map)
        added = new_keys - old_keys
        removed = old_keys - new_keys
        changed = {k for k in (old_keys & new_keys) if old_map[k] != new_map[k]}

        for rel in removed | changed:
            try:
                index.delete_ref_doc(rel, delete_from_docstore=True)
            except Exception:  # noqa: BLE001
                log.warning("Incremental delete failed for %s", rel, exc_info=True)

        root = Path(vault_path)
        to_embed = added | changed
        total = len(to_embed)
        if on_progress:
            on_progress(0, total)
        for i, rel in enumerate(to_embed, 1):
            doc = parser.parse_file(root / rel)
            if doc is not None and doc.text and doc.text.strip():
                index.insert(doc)
            if on_progress and (i == total or i % _PROGRESS_EVERY == 0):
                on_progress(i, total)

        index.storage_context.persist(persist_dir=VECTOR_DIR)
        self._bm25 = None  # corpus changed — rebuild lexically on next query
        return f"+{len(added)} ~{len(changed)} -{len(removed)}"

    def _runtime_meta(self) -> dict:
        """Stats known only at build time — persisted into meta so the Vault
        browser can read them back without loading the index. Chunk count comes
        from the docstore; best-effort (None) if it can't be read."""
        chunks = None
        try:
            if self._index is not None:
                chunks = len(self._index.docstore.docs)
        except Exception:  # noqa: BLE001
            chunks = None
        return {"chunks": chunks, "indexed_at": _now_iso()}

    def _load_from_storage(self) -> None:
        storage = StorageContext.from_defaults(persist_dir=VECTOR_DIR)
        self._index = load_index_from_storage(storage)
        self._bm25 = None  # corpus changed — rebuild lexically on next query

    def _ensure_index(self) -> VectorStoreIndex:
        if self._index is None:
            self._load_from_storage()
        assert self._index is not None
        return self._index

    # ------------------------------------------------------------------
    # Hybrid retrieval — vector + BM25, RRF-fused, cross-encoder reranked
    # ------------------------------------------------------------------
    def _ensure_bm25(self) -> BM25Index | None:
        """Build (once) the lexical index over the same chunks the vector index
        holds. Best-effort: a BM25 failure degrades to vector-only rather than
        breaking the answer path."""
        if self._bm25 is not None:
            return self._bm25
        try:
            index = self._ensure_index()
            docs = index.docstore.docs
            ids = list(docs.keys())
            texts = [docs[i].get_content() for i in ids]
            self._bm25 = BM25Index(ids, texts)
            log.info("BM25 index built over %d chunks", len(self._bm25))
        except Exception:  # noqa: BLE001
            log.warning("BM25 index unavailable — vector-only", exc_info=True)
            return None
        return self._bm25

    def _retrieve_hybrid(self, question: str) -> tuple[list, float, str]:
        """Retrieve the chunks that will ground the answer.

        Runs on a worker thread (embedding + rerank are CPU-bound). Returns
        `(nodes, confidence, scale)` where `scale` names which floor the caller
        should compare `confidence` against — "rerank" when the cross-encoder
        ran, "cosine" when we fell back to fused/vector ranking alone.
        """
        index = self._ensure_index()
        query = clean_query(question) or question

        vector_nodes = index.as_retriever(
            similarity_top_k=CANDIDATE_TOP_K
        ).retrieve(query)
        by_id = {n.node.node_id: n for n in vector_nodes}
        vector_ranking = [n.node.node_id for n in vector_nodes]

        bm25 = self._ensure_bm25()
        bm25_ranking: list[str] = []
        if bm25 is not None:
            hits = bm25.search(query, CANDIDATE_TOP_K)
            bm25_ranking = [nid for nid, _s in hits]
            # BM25 can surface a chunk vector search missed entirely; pull its
            # node out of the docstore so it can win the rerank.
            docs = index.docstore.docs
            for nid in bm25_ranking:
                if nid not in by_id and nid in docs:
                    by_id[nid] = _LexicalHit(docs[nid])

        fused = reciprocal_rank_fusion([vector_ranking, bm25_ranking])
        candidate_ids = [nid for nid, _s in fused if nid in by_id][:CANDIDATE_TOP_K]
        if not candidate_ids:
            return [], 0.0, "cosine"

        candidates = [
            (nid, by_id[nid].get_content() or "") for nid in candidate_ids
        ]
        reranked = rerank(query, candidates, RETRIEVAL_TOP_K)

        if reranked is not None:
            nodes = [by_id[nid] for nid, _s in reranked]
            best = reranked[0][1] if reranked else 0.0
            return nodes, best, "rerank"

        # Reranker unavailable: keep the fused order and gate on the best
        # vector cosine we actually saw (BM25-only hits have no cosine).
        nodes = [by_id[nid] for nid in candidate_ids[:RETRIEVAL_TOP_K]]
        best = max((n.score or 0.0) for n in vector_nodes) if vector_nodes else 0.0
        return nodes, best, "cosine"

    # ------------------------------------------------------------------
    # Query — retrieve top-k chunks locally, synthesize one short answer
    # ------------------------------------------------------------------
    async def stream_answer(
        self, question: str, conversation: str = ""
    ) -> AsyncIterator[tuple[str, list[str]]]:
        about_call = _is_about_conversation(question)

        # Only hit the vault for knowledge questions. For "what are they talking
        # about" the retrieved notes are noise that derails a small model into
        # fusing unrelated vault content into the answer, so we skip retrieval
        # entirely and answer purely from the transcript.
        nodes: list = []
        if not about_call:
            nodes, confidence, scale = await asyncio.to_thread(
                self._retrieve_hybrid, question
            )

            # Confidence gate: when even the BEST chunk is a weak match, the
            # honest answer is "not in your vault" — generating from junk
            # context is how the 2026-07-27 test got answers sourced from
            # personal_journal on an ecommerce-status question. Abstaining
            # locally also skips the OpenAI call entirely (faster + free).
            floor = (
                ABSTAIN_RERANK_FLOOR if scale == "rerank"
                else ABSTAIN_SIMILARITY_FLOOR
            )
            if confidence < floor:
                log.info(
                    "Abstaining: best %s score %.3f < %.2f",
                    scale, confidence, floor,
                )
                yield ABSTAIN_ANSWER, []
                yield "", []
                return

        # Vault chips only make sense for knowledge questions (nodes stays empty
        # for call questions, so this is naturally []).
        sources = list(dict.fromkeys(_node_source(n) for n in nodes))

        if about_call:
            conversation_block = conversation.strip() or "(nothing transcribed yet)"
            system_prompt = CALL_SYSTEM_PROMPT
            user_msg = (
                f"LIVE CALL TRANSCRIPT (most recent last):\n{conversation_block}\n\n"
                f"QUESTION (about the call): {question}"
            )
        else:
            system_prompt = KNOWLEDGE_SYSTEM_PROMPT
            notes_block = "\n\n".join(
                f"[{_node_source(n)}]\n{n.get_content()}" for n in nodes
            )
            # Only the TAIL of the transcript, and only as light context. The
            # full transcript poisoned knowledge answers: it is dominated by
            # the question itself (asked several ways), which pulled the model
            # into describing the call instead of answering from notes.
            recent = _tail_lines(conversation, CONTEXT_TRANSCRIPT_LINES)
            context_part = (
                f"\n\nRECENT CALL CONTEXT (background only, NOT a source):\n{recent}"
                if recent
                else ""
            )
            user_msg = (
                f"NOTES (from the user's vault — your ONLY source):\n{notes_block}"
                f"{context_part}\n\n"
                f"QUESTION: {question}"
            )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_msg},
        ]

        try:
            # max_retries=0 on the LIVE path: the SDK's silent 429 backoff
            # (16s+) outlives the UI's 15s thinking watchdog — fail fast and
            # tell the user instead. The summary path keeps default retries
            # (its spinner tolerates a backoff; see summarize_transcript).
            stream = await self._client().with_options(
                max_retries=0
            ).chat.completions.create(
                model=LIVE_MODEL,
                messages=messages,
                max_tokens=LIVE_MAX_TOKENS,
                temperature=LIVE_TEMPERATURE,
                stream=True,
            )
            async for chunk in stream:
                token = chunk.choices[0].delta.content or ""
                if token:
                    yield token, []
        except RateLimitError as e:
            log.warning("OpenAI rate-limited on live answer: %s", e)
            raise RateLimitedError(
                "The answer model is rate-limited right now (check your "
                "OpenAI quota). Wait ~30 seconds and ask again."
            ) from e
        except Exception as e:  # noqa: BLE001
            # Surface the real cause (bad key, network) instead of a crash.
            log.exception("OpenAI answer synthesis failed")
            raise RuntimeError(f"Answer model error: {e}") from e

        yield "", sources

    # ------------------------------------------------------------------
    # Post-call summary (one OpenAI call, no index access)
    # ------------------------------------------------------------------
    async def summarize_transcript(
        self, transcript: str, current_date: str = ""
    ) -> str:
        """Generate the rich markdown post-call summary.

        `current_date` (YYYY-MM-DD) is injected so the model can turn relative
        phrases like "next Saturday" into concrete Action Item due dates."""
        if not transcript.strip():
            return ""
        date_line = (
            f"TODAY'S DATE: {current_date}\n\n" if current_date else ""
        )
        resp = await self._client().chat.completions.create(
            model=SUMMARY_MODEL,
            messages=[
                {"role": "system", "content": SUMMARY_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": f"{date_line}Transcript:\n{transcript}",
                },
            ],
            max_tokens=SUMMARY_MAX_TOKENS,
            temperature=SUMMARY_TEMPERATURE,
            stream=False,
        )
        return (resp.choices[0].message.content or "").strip()
