"""Retriever: BM25 over overlapping code chunks. No embeddings, no external service."""
import re
from dataclasses import dataclass

from rank_bm25 import BM25Plus

from .guard import is_doc

CHUNK_LINES = 40
OVERLAP = 8
STOP = set("a an and are as at be by can for from has have in into is it its of on or our "
           "that the their this to use used uses using via was with you your all any each "
           "support supports supported provides built".split())


def tokenize(text: str) -> list[str]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    out = []
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if word in STOP or len(word) < 2:
            continue
        # Tiny stemmer so "exports"/"exporting" meet "export".
        for suffix in ("ing", "ed", "es", "s"):
            if word.endswith(suffix) and len(word) - len(suffix) >= 4:
                word = word[: -len(suffix)]
                break
        out.append(word)
        # "sqlite3" must also match "SQLite", and "oauth2" match "OAuth".
        stem = word.rstrip("0123456789")
        if stem != word and len(stem) >= 3:
            out.append(stem)
    return out


@dataclass
class Chunk:
    path: str
    start: int
    end: int
    text: str


class Index:
    def __init__(self, files: dict[str, str]):
        self.chunks: list[Chunk] = []
        for path, content in files.items():
            if is_doc(path):
                continue
            lines = content.splitlines()
            for i in range(0, max(len(lines), 1), CHUNK_LINES - OVERLAP):
                part = lines[i:i + CHUNK_LINES]
                if any(line.strip() for line in part):
                    self.chunks.append(Chunk(path, i + 1, i + len(part), "\n".join(part)))
                if i + CHUNK_LINES >= len(lines):
                    break
        corpus = [tokenize(c.path + "\n" + c.text) or ["_"] for c in self.chunks]
        self._sets = [set(tokens) for tokens in corpus]
        self._bm25 = BM25Plus(corpus) if corpus else None

    def search(self, query: str, k: int = 6, exclude: set[tuple[str, int]] = frozenset()) -> list[Chunk]:
        terms = tokenize(query)
        if not self._bm25 or not terms:
            return []
        scores = self._bm25.get_scores(terms)
        wanted = set(terms)
        ranked = sorted(range(len(scores)), key=lambda i: -scores[i])
        hits = [self.chunks[i] for i in ranked
                if wanted & self._sets[i] and (self.chunks[i].path, self.chunks[i].start) not in exclude]
        return hits[:k]
