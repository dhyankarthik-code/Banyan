"""
Obsidian vault parser.

Reads all .md files, extracts:
  - Document content (stripped of wikilinks / frontmatter syntax)
  - Frontmatter metadata (tags, aliases, created, etc.)
  - Wikilink edges [[Note Title]] → builds a NetworkX graph

The graph is used by LlamaIndex PropertyGraphIndex for hybrid RAG.
"""

import hashlib
import logging
import os
import re
from pathlib import Path
from typing import Iterable, Iterator, Optional

import frontmatter
import networkx as nx
from llama_index.core import Document

log = logging.getLogger("cf-sidecar.vault-parser")

# Match [[Note Title]] and [[Note Title|Display Text]]
WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:\|[^\]]*)?\]\]")

# Directories never worth indexing: VCS/editor/runtime metadata, dependency
# trees, and GENERATED artifacts. graphify-out is the big one — a knowledge-
# graph dump that on a real vault is 80%+ of the .md file count AND is
# regenerated on every /graphify run, which used to flip the vault fingerprint
# and force a full re-embed of the whole vault on every single session start.
EXCLUDED_DIR_NAMES = frozenset(
    {
        ".git", ".obsidian", ".trash", ".venv", "venv",
        "node_modules", "__pycache__", ".idea", ".vscode",
        "graphify-out", ".cache",
    }
)


def _is_excluded_dir(name: str) -> bool:
    # Our explicit list plus any dotted dir (covers .git, .obsidian, .trash, …).
    return name in EXCLUDED_DIR_NAMES or name.startswith(".")


def _is_indexable_note(filename: str) -> bool:
    """The single definition of "a note the index sees". Obsidian treats only
    ``.md`` as notes. Every walk (indexing, fingerprinting, the Vault-browser
    tree) MUST share this predicate — the browser listing a file the RAG
    engine will never answer from is a lie to the user."""
    return filename.lower().endswith(".md")


def iter_markdown_files(vault_path: str) -> Iterator[Path]:
    """Yield every indexable ``.md`` file under the vault, PRUNING excluded
    dirs so huge/generated trees (node_modules, graphify-out, .git) are never
    even walked — not just filtered after the fact."""
    root = Path(vault_path)
    for dirpath, dirnames, filenames in os.walk(root):
        # Prune in place so os.walk does not descend into excluded subtrees.
        dirnames[:] = [d for d in dirnames if not _is_excluded_dir(d)]
        for fn in filenames:
            if _is_indexable_note(fn):
                yield Path(dirpath) / fn


def compute_vault_file_map(vault_path: str) -> dict[str, str]:
    """Map of ``{relative_posix_path: "mtime_ns:size"}`` for every indexable
    note. Drives both the global fingerprint and INCREMENTAL reindexing
    (per-file change detection). Only stats the filesystem — no contents read,
    excluded dirs skipped — so it stays fast on large vaults."""
    root = Path(vault_path)
    out: dict[str, str] = {}
    for fp in iter_markdown_files(vault_path):
        try:
            st = fp.stat()
        except OSError:
            # A file vanished mid-walk (rare). Skip it; the next start will
            # re-scan and catch up.
            continue
        rel = fp.relative_to(root).as_posix()
        out[rel] = f"{st.st_mtime_ns}:{st.st_size}"
    return out


def fingerprint_from_map(file_map: dict[str, str]) -> str:
    """Stable hash of a vault file map. Changes when any note is added,
    removed, renamed, or edited (mtime/size move)."""
    entries = [f"{rel}\0{sig}" for rel, sig in sorted(file_map.items())]
    return hashlib.sha256("\n".join(entries).encode("utf-8")).hexdigest()


def compute_vault_fingerprint(vault_path: str) -> str:
    """Cheap content-free fingerprint of a vault (excludes junk/generated dirs)."""
    return fingerprint_from_map(compute_vault_file_map(vault_path))


# Bounds for the Vault-browser tree walk (mirrors the old frontend walk):
# cap the file count and folder depth so a huge vault can't stall the UI or
# bloat the WS message. 800 files ≈ a few tens of KB of JSON.
MAX_TREE_FILES = 800
MAX_TREE_DEPTH = 4
TREE_ROOT_GROUP = "Vault root"


def vault_tree(vault_path: str) -> list[dict]:
    """Markdown notes grouped by top-level folder, for the Vault browser UI.

    Served from the sidecar (not the webview) because Tauri's fs plugin is
    default-deny and the vault can live anywhere on disk — the sidecar already
    has the read access and the junk-dir pruning. Bounded by MAX_TREE_FILES /
    MAX_TREE_DEPTH; uses the same EXCLUDED_DIR pruning as indexing, so the
    browser shows the same universe of notes the index does.

    Returns ``[{"name": folder, "notes": [filename, ...]}, ...]`` with folders
    sorted alphabetically and the vault root last (matching the old UI order).
    """
    root = Path(vault_path)
    groups: dict[str, list[str]] = {}
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        depth = 0 if rel == Path(".") else len(rel.parts)
        if depth > MAX_TREE_DEPTH:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if not _is_excluded_dir(d)]
        group = TREE_ROOT_GROUP if depth == 0 else rel.parts[0]
        for fn in sorted(filenames):
            # Same predicate as indexing — the browser must never list a
            # file the engine won't answer from (e.g. .markdown).
            if not _is_indexable_note(fn):
                continue
            groups.setdefault(group, []).append(fn)
            count += 1
            if count >= MAX_TREE_FILES:
                break
        if count >= MAX_TREE_FILES:
            break

    def _order(name: str) -> tuple[int, str]:
        return (1, "") if name == TREE_ROOT_GROUP else (0, name.lower())

    return [
        {"name": name, "notes": sorted(groups[name], key=str.lower)}
        for name in sorted(groups, key=_order)
    ]


def _is_scalar(v: object) -> bool:
    """LanceDB metadata only accepts str/int/float/bool/None."""
    return v is None or isinstance(v, (str, int, float, bool))


class ObsidianVaultParser:
    def __init__(self, vault_path: str):
        self.vault_path = Path(vault_path)
        self.graph = nx.DiGraph()
        self._note_map: dict[str, Path] = {}  # title → file path

    def load_documents(self) -> list[Document]:
        """
        Walk the vault, parse every .md file, return LlamaIndex Documents.
        Also builds self.graph with wikilink edges.
        """
        md_files = list(iter_markdown_files(str(self.vault_path)))
        log.info(f"Found {len(md_files)} notes in vault: {self.vault_path}")

        # Pass 1: build title → path map
        for fp in md_files:
            title = fp.stem  # filename without extension
            self._note_map[title.lower()] = fp

        # Pass 2: parse content + build graph
        documents: list[Document] = []
        for fp in md_files:
            doc = self._parse_file(fp)
            if doc:
                documents.append(doc)

        log.info(
            f"Parsed {len(documents)} documents. "
            f"Graph: {self.graph.number_of_nodes()} nodes, "
            f"{self.graph.number_of_edges()} edges"
        )
        return documents

    def _relpath(self, fp: Path) -> str:
        """Vault-relative posix path — the stable Document id used for
        incremental delete/insert."""
        try:
            return fp.relative_to(self.vault_path).as_posix()
        except ValueError:
            return fp.as_posix()

    def parse_file(self, fp: Path) -> Optional[Document]:
        """Parse a single note into a Document. Used by the incremental
        reindex path to (re)embed just the changed/added files."""
        return self._parse_file(fp)

    def _parse_file(self, fp: Path) -> Optional[Document]:
        try:
            post = frontmatter.load(str(fp))
        except Exception as e:
            log.warning(f"Failed to parse {fp}: {e}")
            return None

        content: str = post.content
        metadata: dict = dict(post.metadata)

        # Extract wikilinks and add graph edges
        title = fp.stem
        self.graph.add_node(title, path=str(fp))
        links = WIKILINK_RE.findall(content)
        for link in links:
            self.graph.add_edge(title, link)

        # Clean content: strip wikilink brackets but keep display text
        cleaned = WIKILINK_RE.sub(lambda m: m.group(1), content)

        # Build extra metadata for retrieval.
        metadata["source"] = str(fp)
        metadata["title"] = title

        # Expand tags from frontmatter (Obsidian supports tags: [tag1, tag2])
        # into a flat string before flattening — LanceDB only accepts
        # scalar metadata values.
        if "tags" in metadata and isinstance(metadata["tags"], list):
            metadata["tags_str"] = " ".join(str(t) for t in metadata["tags"])

        # Wikilinks list flattened to a space-separated string for the
        # same flat-metadata reason. The graph layer (KuzuGraphIndex)
        # holds the structured edges; this is just for retrieval-side
        # filtering and debug.
        metadata["wikilinks_str"] = " ".join(links)

        # Drop any non-scalar values left over (lists, dicts, dates, …).
        flat = {k: v for k, v in metadata.items() if _is_scalar(v)}

        return Document(
            text=cleaned,
            metadata=flat,
            # Vault-relative id (not the absolute path) so the persisted index
            # is portable and incremental reindex can address a single note.
            id_=self._relpath(fp),
        )

    def iter_notes(self) -> "Iterable[tuple[str, str]]":
        """Yield (title, path) for every parsed note. Stable iteration order."""
        for title, attrs in sorted(self.graph.nodes(data=True), key=lambda x: x[0]):
            path = attrs.get("path", "")
            if path:  # skip dangling targets that were referenced but never created
                yield title, path

    def iter_edges(self) -> "Iterable[tuple[str, str]]":
        """Yield (src_title, dst_title) for every wikilink edge."""
        yield from self.graph.edges()

    def get_linked_notes(self, title: str, depth: int = 1) -> list[str]:
        """Return all notes reachable from `title` within `depth` hops."""
        title_lower = title.lower()
        if title_lower not in self._note_map:
            return []

        # BFS up to depth
        visited: set[str] = set()
        frontier = {title}
        for _ in range(depth):
            next_frontier: set[str] = set()
            for node in frontier:
                for neighbor in self.graph.successors(node):
                    if neighbor not in visited:
                        next_frontier.add(neighbor)
                        visited.add(neighbor)
            frontier = next_frontier

        return list(visited)
