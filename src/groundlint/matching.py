"""Deterministic checks of quotes and sentences against source text (no model).

Matching ignores case, spacing, punctuation and ligatures, so PDF extraction
quirks do not look like misquotes. Evidence is always cut from the source itself.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Iterator
from dataclasses import dataclass

from rapidfuzz import fuzz

from .models import Evidence, SourceDoc
from .textutil import Number, collapse, extract_numbers, split_sentences, squash, squash_with_map

EXACT = "exact"
ALTERED = "altered"
MISSING = "missing"

# Similarity (0-100) from which a quote counts as an altered version of a passage
# rather than something the source never said.
_ALTERED_FROM = 80.0
_ALTERED_FROM_SHORT = 85.0  # under 20 meaningful characters, chance matches are likelier
_MAX_ELLIPSIS_GAP = 1500  # meaningful characters an ellipsis may skip over

_EDITORIAL_LETTER = re.compile(r"\[(\w)\]")  # "[T]he": keep the letter
_OMISSION = re.compile(r"\[[^\]]*\]|\.{3,}|…")  # "...", "[…]", "[the firm]"
_DIGITS = re.compile(r"\d+(?:\.\d+)?")
_HEADING = re.compile(r"#{1,6}\s")  # Markdown

# Telling a figure that measures something from one that names it.
_PERCENT = re.compile(r"\s?(?:%|per ?cent\b)", re.IGNORECASE)
_CURRENCY = re.compile(r"[$€£¥₹]\s?$")
_WORD_BEFORE = re.compile(r"([A-Za-z]+)\.?[\s#-]*$")
_YEAR = re.compile(r"(?:19|20)\d\d")
_LABEL_WORDS = frozenset(
    "version v figure fig table chapter section page phase stage type model part level tier "
    "series release step appendix volume vol issue article item no number gen generation class "
    "grade episode season room route building option rule".split()
)
_YEAR_MARKERS = frozenset("the a an its their our this that fiscal fy calendar year".split())
# Capitalised only because they start a sentence, or months: not names.
_NOT_NAMES = frozenset(
    "about over nearly only around almost some just roughly approximately more less at up the a "
    "an in on of with for its their our his her all these those there here we they it and or but "
    "by to from since until january february march april may june july august september october "
    "november december".split()
)


@dataclass
class QuoteMatch:
    quote: str
    status: str  # EXACT, ALTERED or MISSING
    score: float = 0.0
    evidence: Evidence | None = None


def _is_label(text: str, number: Number) -> bool:
    """Whether the figure says which thing is meant ("Version 3") rather than how much."""
    before = text[: number.start]
    if number.scaled or _CURRENCY.search(before) or _PERCENT.match(text, number.end):
        return False
    previous = _WORD_BEFORE.search(before)
    if not previous:
        return False
    word, lower = previous[1], previous[1].lower()
    if lower in _LABEL_WORDS or (lower in _YEAR_MARKERS and _YEAR.fullmatch(number.raw)):
        return True
    return lower not in _NOT_NAMES and any(c.isupper() for c in word)


def _cuts_token(raw: str, start: int, end: int, digits_only: bool) -> bool:
    """Does ``raw[start:end]`` begin or finish in the middle of a word or number?

    PDF text sometimes loses the space between words, so for PDFs only numbers
    are protected (``310`` must not match inside ``1,310``).
    """
    if start > 0:
        before, first = raw[start - 1], raw[start]
        if first.isdigit() and before.isdigit():
            return True
        if first.isdigit() and before in ".," and start > 1 and raw[start - 2].isdigit():
            return True
        if not digits_only and first.isalnum() and before.isalnum():
            return True
    if end < len(raw):
        last, after = raw[end - 1], raw[end]
        if last.isdigit() and after.isdigit():
            return True
        if last.isdigit() and after in ".," and end + 1 < len(raw) and raw[end + 1].isdigit():
            return True
        if not digits_only and last.isalnum() and after.isalnum():
            return True
    return False


class _Indexed:
    def __init__(self, document: SourceDoc):
        self.document = document
        self.page_starts: list[int] = []
        offset = 0
        for page in document.pages:
            self.page_starts.append(offset)
            offset += len(page.text) + 1
        self.raw = "\n".join(page.text for page in document.pages)
        self.squashed, self.positions = squash_with_map(self.raw)

    def evidence(self, start: int, end: int) -> Evidence:
        """The source text around ``raw[start:end]``, widened to whole sentences."""
        line_start = self.raw.rfind("\n", 0, start) + 1
        line_end = self.raw.find("\n", end)
        line = self.raw[line_start : line_end if line_end >= 0 else len(self.raw)]
        a, b = start - line_start, end - line_start
        # A fuzzy match may spill a few characters into a neighbouring sentence.
        spans = [
            (s, e)
            for s, e in split_sentences(line)
            if min(e, b) - max(s, a) >= min(12, b - a, (e - s) // 2)
        ]
        low, high = (spans[0][0], spans[-1][1]) if spans else (a, b)
        if high - low > 600:  # a huge "sentence": show a window around the match
            low, high = max(low, a - 120), min(high, b + 120)
            snippet = f"…{line[low:high].strip()}…"
        else:
            snippet = line[low:high]
        if self.document.kind == "text":  # leave out headings that a long quote ran across
            rows = snippet.split("\n")
            snippet = "\n".join([r for r in rows if not _HEADING.match(r)] or rows)
        page = self.document.pages[bisect.bisect_right(self.page_starts, start) - 1].number
        return Evidence(self.document.name, collapse(snippet), page, self.document.url)

    def _occurrences(self, segment: str, start: int) -> Iterator[int]:
        digits_only = self.document.kind in ("pdf", "web-pdf")
        index = self.squashed.find(segment, start)
        while index >= 0:
            first = self.positions[index]
            last = self.positions[index + len(segment) - 1]
            # "31 per cent" is indexed as "31%", which does not end where the words do.
            percent_word = segment.endswith("%") and self.raw[last] != "%"
            end = len(self.raw) if percent_word else last + 1
            if not _cuts_token(self.raw, first, end, digits_only):
                yield index
            index = self.squashed.find(segment, index + 1)

    def find(self, segments: list[str]) -> tuple[int, int] | None:
        """Find the segments in order. Returns a span of ``raw``."""
        for anchor in self._occurrences(segments[0], 0):
            cursor = anchor + len(segments[0])
            for segment in segments[1:]:
                found = next(self._occurrences(segment, cursor), None)
                if found is None or found - cursor > _MAX_ELLIPSIS_GAP:
                    break
                cursor = found + len(segment)
            else:
                return self.positions[anchor], self.positions[cursor - 1] + 1
        return None

    def closest(self, needle: str) -> tuple[float, int, int] | None:
        """Best approximate match as ``(score, start, end)``, if it is close enough."""
        if not self.squashed or len(needle) > len(self.squashed) * 1.2:
            return None
        cutoff = _ALTERED_FROM if len(needle) >= 20 else _ALTERED_FROM_SHORT
        found = fuzz.partial_ratio_alignment(needle, self.squashed, score_cutoff=cutoff)
        if found is None or found.dest_end <= found.dest_start:
            return None
        return found.score, self.positions[found.dest_start], self.positions[found.dest_end - 1] + 1


class Corpus:
    """A set of documents that can be searched for quotes and sentences."""

    def __init__(self, documents: list[SourceDoc]):
        self._documents = [_Indexed(d) for d in documents]
        self._by_text: dict[str, tuple[_Indexed, int, int]] | None = None
        self._by_shape: dict[str, list[tuple[_Indexed, int, int]]] = {}

    def find_quote(self, quote: str) -> QuoteMatch:
        parts = _OMISSION.split(_EDITORIAL_LETTER.sub(r"\1", quote))
        segments = [s for s in map(squash, parts) if s]
        if not segments:
            return QuoteMatch(quote, MISSING)
        for document in self._documents:
            if span := document.find(segments):
                return QuoteMatch(quote, EXACT, 100.0, document.evidence(*span))
        needle = "".join(segments)
        candidates = [
            (found, number)
            for number, document in enumerate(self._documents)
            if (found := document.closest(needle))
        ]
        if not candidates:
            return QuoteMatch(quote, MISSING)
        (score, start, end), number = max(candidates, key=lambda c: c[0][0])
        return QuoteMatch(quote, ALTERED, score, self._documents[number].evidence(start, end))

    def find_sentence(self, text: str) -> Evidence | None:
        """A source sentence that says exactly this."""
        key = squash(text)
        if len(key) < 20 and len(text.split()) < 4:
            return None
        hit = self._sentence_index().get(key)
        return hit[0].evidence(hit[1], hit[2]) if hit else None

    def find_number_conflict(self, text: str) -> Evidence | None:
        """A source sentence identical to ``text`` except for one figure.

        Deliberately cautious, because a wrong "contradicted" does more harm than
        leaving the claim to the model: no verdict when the figure is a label
        ("Version 3", "the 2023 budget") or the sources list several values.
        """
        claimed = extract_numbers(text)
        if not claimed or len(text.split()) < 6:
            return None
        self._sentence_index()
        alike = {}
        for document, start, end in self._by_shape.get(_DIGITS.sub("#", squash(text)), []):
            stated = extract_numbers(document.raw[start:end])
            if len(stated) == len(claimed):
                alike[tuple(n.value for n in stated)] = (stated, document, start, end)
        if len(alike) != 1:
            return None
        stated, document, start, end = next(iter(alike.values()))
        differing = [a for a, b in zip(claimed, stated, strict=True) if not a.matches(b)]
        if len(differing) != 1 or _is_label(text, differing[0]):
            return None
        return document.evidence(start, end)

    def _sentence_index(self) -> dict[str, tuple[_Indexed, int, int]]:
        if self._by_text is None:
            self._by_text = {}
            for document in self._documents:
                offset = 0
                for line in document.raw.split("\n"):
                    for a, b in split_sentences(line):
                        squashed = squash(line[a:b])
                        entry = (document, offset + a, offset + b)
                        self._by_text.setdefault(squashed, entry)
                        self._by_shape.setdefault(_DIGITS.sub("#", squashed), []).append(entry)
                    offset += len(line) + 1
        return self._by_text
