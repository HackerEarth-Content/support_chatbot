"""Keyword retrieval over KB sections: BM25 (Okapi) built in memory from the active snapshot.

BM25 is one of the systems compared in Phase 0 and the keyword half of the hybrid
retriever. The recruiter KB is ~900 sections, so an in-memory index rebuilt per snapshot is
milliseconds and needs no search service.
"""

from __future__ import annotations

import math
import re
from collections import Counter

from services.knowledge_base import section_id

_K1 = 1.2
_B = 0.75
_TITLE_WEIGHT = 3  # titles and headings are short and precise; repeat them to weight them
_QUESTION_WEIGHT = 2
_LINK_TARGET = re.compile(r"\]\([^)]*\)")
_WORD = re.compile(r"[a-z0-9]+")
_STOP_WORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "do", "does", "for", "from",
    "has", "have", "how", "i", "if", "in", "is", "it", "its", "me", "my", "no", "not", "of", "on",
    "or", "our", "please", "so", "that", "the", "their", "them", "then", "there", "these", "this",
    "to", "us", "was", "we", "what", "when", "where", "which", "who", "why", "will", "with",
    "you", "your", "hi", "hello", "thanks", "thank", "regards", "team", "hackerearth",
})  # fmt: skip


def tokenize(text: str) -> list[str]:
    # shortcut: plural-only stemming; try a real stemmer if Recall@3 misses on word forms.
    words = _WORD.findall(_LINK_TARGET.sub("]", text.lower()))
    return [
        word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word
        for word in words
        if word not in _STOP_WORDS
    ]


class Bm25Index:
    """Built from load_recruiter_sections() rows; search() returns section ids, best first."""

    def __init__(self, sections: list[dict]) -> None:
        self._section_ids = [
            section_id(row["article_id"], row["section_index"]) for row in sections
        ]
        self._term_counts = [
            Counter(
                tokenize(f"{row['title']} {row['heading']} ") * _TITLE_WEIGHT
                + tokenize(f"{row['category_path'] or ''} {row['body_markdown']}")
                # Enrichment: questions in users' own words, the strongest keyword signal.
                + tokenize(" ".join(row.get("example_questions") or [])) * _QUESTION_WEIGHT
            )
            for row in sections
        ]
        self._lengths = [sum(counts.values()) for counts in self._term_counts]
        self._average_length = sum(self._lengths) / max(len(self._lengths), 1)
        document_frequency = Counter(term for counts in self._term_counts for term in counts)
        total = len(sections)
        self._idf = {
            term: math.log(1 + (total - frequency + 0.5) / (frequency + 0.5))
            for term, frequency in document_frequency.items()
        }

    def search(self, query: str, limit: int) -> list[str]:
        query_terms = set(tokenize(query)) & self._idf.keys()
        scores = []
        for position, counts in enumerate(self._term_counts):
            length_norm = _K1 * (1 - _B + _B * self._lengths[position] / self._average_length)
            score = sum(
                self._idf[term] * counts[term] * (_K1 + 1) / (counts[term] + length_norm)
                for term in query_terms
                if term in counts
            )
            if score > 0:
                scores.append((score, position))
        scores.sort(key=lambda pair: (-pair[0], pair[1]))
        return [self._section_ids[position] for _, position in scores[:limit]]
