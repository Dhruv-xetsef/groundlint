"""Pick the source passages most relevant to a claim.

Plain BM25 over sentence-aware chunks: no embeddings, no extra downloads.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

from .models import SourceDoc
from .textutil import extract_numbers, sentences, tokenize

_K1 = 1.5
_B = 0.75
_NUMBER_BONUS = 1.5  # a passage with the claim's figures is worth reading


@dataclass(frozen=True)
class Chunk:
    source: str
    text: str
    page: int | None = None
    url: str | None = None


def _pieces(text: str, size: int) -> Iterator[str]:
    for sentence in sentences(text):
        while len(sentence) > size:  # text without punctuation, e.g. a flattened table
            cut = sentence.rfind(" ", 0, size)
            cut = cut if cut > size // 2 else size
            yield sentence[:cut]
            sentence = sentence[cut:].lstrip()
        if sentence:
            yield sentence


def chunk_document(document: SourceDoc, size: int = 900) -> list[Chunk]:
    """Split a document into passages of about ``size`` characters that keep page numbers.

    Each sentence or heading gets its own line, so a heading never runs into the
    sentence after it when evidence is quoted back.
    """
    chunks: list[Chunk] = []
    for page in document.pages:
        current: list[str] = []
        length = 0
        for sentence in _pieces(page.text, size):
            if current and length + len(sentence) > size:
                chunks.append(Chunk(document.name, "\n".join(current), page.number, document.url))
                # One sentence of overlap keeps "It ..." next to what it refers to.
                current = current[-1:] if len(current[-1]) <= size // 3 else []
                length = sum(len(s) + 1 for s in current)
            current.append(sentence)
            length += len(sentence) + 1
        if current:
            chunks.append(Chunk(document.name, "\n".join(current), page.number, document.url))
    return chunks


class Retriever:
    def __init__(self, chunks: list[Chunk]):
        self.chunks = chunks
        self._counts = [Counter(tokenize(c.text)) for c in chunks]
        self._lengths = [sum(counts.values()) for counts in self._counts]
        self._average = sum(self._lengths) / len(chunks) if chunks else 1.0
        self._numbers = [extract_numbers(c.text) for c in chunks]
        frequency = Counter(term for counts in self._counts for term in counts)
        self._idf = {
            term: math.log(1 + (len(chunks) - df + 0.5) / (df + 0.5))
            for term, df in frequency.items()
        }

    def search(self, query: str, limit: int = 4) -> list[Chunk]:
        terms = set(tokenize(query))
        wanted = extract_numbers(query)
        scored = []
        for index, counts in enumerate(self._counts):
            norm = _K1 * (1 - _B + _B * self._lengths[index] / (self._average or 1.0))
            score = sum(
                self._idf[t] * counts[t] * (_K1 + 1) / (counts[t] + norm)
                for t in terms
                if t in counts
            )
            score += _NUMBER_BONUS * sum(
                any(n.matches(other) for other in self._numbers[index]) for n in wanted
            )
            if score > 0:
                scored.append((-score, index))
        if not scored:  # nothing shares a word: let the judge read the opening passages
            return self.chunks[:limit]
        return [self.chunks[index] for _, index in sorted(scored)[:limit]]
