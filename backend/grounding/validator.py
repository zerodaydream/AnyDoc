"""Citation validation (ARCHITECTURE §8). Only citations that pass reach the client."""

import re
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz

from backend.extraction.registry import describe, locate
from backend.grounding.normalize import normalize

MIN_FUZZY_QUOTE = 12
LOW_CONFIDENCE = 0.8
_NUM = re.compile(r"(?<![\w.])[-−]?\d[\d,]*(?:\.\d+)?%?")
_WORD = re.compile(r"[^\W_]{3,}")
_LETTER = re.compile(r"[^\W\d_]")  # a prose quote with no letter ("(7)", "42%") shows the reader nothing
_DATA = frozenset(["csv", "xlsx", "json", "xml"])  # data formats: a bare value ("42") is real evidence
_STOP = frozenset(
    [
        "the",
        "and",
        "for",
        "are",
        "was",
        "were",
        "with",
        "that",
        "this",
        "from",
        "have",
        "has",
        "had",
        "not",
        "but",
        "its",
        "their",
        "they",
        "them",
        "which",
        "what",
        "when",
        "where",
        "who",
        "will",
        "would",
        "can",
        "could",
        "should",
        "may",
        "might",
        "also",
        "into",
        "than",
        "then",
        "there",
        "these",
        "those",
        "such",
        "been",
        "being",
        "more",
        "most",
        "other",
        "some",
        "only",
        "over",
        "each",
        "about",
        "after",
        "before",
        "between",
        "both",
        "does",
        "did",
        "very",
    ]
)


@dataclass(frozen=True, slots=True)
class EvidenceBlock:
    block_id: str
    kind: str
    content: str
    page: int | None
    format_metadata: dict[str, Any]
    confidence: float | None = None


@dataclass(slots=True)
class Citation:
    block_id: str
    quote: str  # the verbatim span from OUR block text, not the model's string
    page: int | None
    location: dict[str, Any]
    ref: str  # "page 7", "lines 12–14": derived from location, for people and prompts
    match: str  # exact | normalized | fuzzy
    score: float
    flags: list[str] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        return {
            "block_id": self.block_id,
            "quote": self.quote,
            "page": self.page,
            "location": self.location,
            "ref": self.ref,
            "match": self.match,
            "score": round(self.score, 1),
            "flags": self.flags,
        }


@dataclass(slots=True)
class SegmentVerdict:
    citations: list[Citation]
    rejected: list[dict[str, str]]  # {block_id, reason} — logged, never shown as citations
    ok: bool
    reason: str | None = None


def _snap(content: str, start: int, end: int) -> tuple[int, int]:
    """Widen a span cut inside a word or LaTeX command: "mathcal {L}…p_{i,j}^" becomes "\\mathcal {L}…p_{i,j}^h"."""
    while start > 0 and content[start].isalpha() and (content[start - 1].isalpha() or content[start - 1] == "\\"):
        start -= 1
    while end < len(content) and (
        content[end - 1] in "\\^_" or (content[end - 1].isalpha() and content[end].isalpha())
    ):
        end += 1
    return start, end


def match_quote(quote: str, content: str, fuzzy_min: float) -> tuple[int, int, str, float] | None:
    """Find quote in content. Returns raw (start, end, method, score) or None; the span never cuts a word in two."""
    m = _match(quote, content, fuzzy_min)
    return None if m is None else (*_snap(content, m[0], m[1]), m[2], m[3])


def _match(quote: str, content: str, fuzzy_min: float) -> tuple[int, int, str, float] | None:
    q = quote.strip()
    if not q:
        return None
    i = content.find(q)
    if i >= 0:
        return i, i + len(q), "exact", 100.0
    qn, _ = normalize(q)
    cn, cmap = normalize(content)
    if not qn or not cn:
        return None
    j = cn.find(qn)
    if j >= 0:
        return cmap[j], cmap[j + len(qn) - 1] + 1, "normalized", 100.0
    if len(qn) < MIN_FUZZY_QUOTE:
        return None
    al = fuzz.partial_ratio_alignment(qn, cn, score_cutoff=fuzzy_min)
    if al is None or al.dest_end <= al.dest_start:
        return None
    return cmap[al.dest_start], cmap[al.dest_end - 1] + 1, "fuzzy", al.score


def numbers_in(text: str) -> set[str]:
    return {m.group().replace(",", "").replace("−", "-").rstrip("%") for m in _NUM.finditer(text)}


def _content_words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.casefold()) if w not in _STOP}


def validate_segment(
    text: str, evidence: list[dict[str, str]], blocks: dict[str, EvidenceBlock], fuzzy_min: float
) -> SegmentVerdict:
    """`blocks` maps the id shown to the model -> block. It must hold only this version's, caller-owned blocks."""
    citations: list[Citation] = []
    rejected: list[dict[str, str]] = []
    for ev in evidence:
        bid, quote = str(ev.get("block_id", "")), str(ev.get("quote", ""))
        block = blocks.get(bid)
        if block is None:
            rejected.append({"block_id": bid, "reason": "unknown_block"})
            continue
        if block.kind not in _DATA and not _LETTER.search(quote):
            rejected.append({"block_id": bid, "reason": "quote_without_words"})
            continue
        m = match_quote(quote, block.content, fuzzy_min)
        if m is None:
            rejected.append({"block_id": bid, "reason": "quote_not_found"})
            continue
        start, end, method, score = m
        flags = []
        if block.confidence is not None and block.confidence < LOW_CONFIDENCE:
            flags.append("low_confidence")
        if block.format_metadata.get("origin") == "vision":  # an AI reading of a picture, not the document's text
            flags.append("ai_vision")
        # A reading of a region the reader selected has no IR geometry: it cites the whole region they drew.
        fixed = block.format_metadata.get("fixed_location")
        location = fixed or locate(block.kind, block.content, block.page, block.format_metadata, start, end)
        citations.append(
            Citation(
                block.block_id,
                block.content[start:end],
                block.page,
                location,
                describe(location),
                method,
                score,
                flags,
            )
        )

    if not citations:
        return SegmentVerdict([], rejected, ok=False, reason="no_valid_evidence")

    by_id = {b.block_id: b for b in blocks.values()}
    cited_text = " ".join(by_id[c.block_id].content for c in citations)
    missing = numbers_in(text) - numbers_in(cited_text)
    if missing:
        return SegmentVerdict([], rejected, ok=False, reason="unverified_number")

    seg_words = _content_words(text)
    if seg_words and len(seg_words & _content_words(cited_text)) / len(seg_words) < 0.2:
        for c in citations:
            c.flags.append("weak_support")
    # Deduplicate identical spans the model cited twice.
    unique = list({(c.block_id, c.quote): c for c in citations}.values())
    return SegmentVerdict(unique, rejected, ok=True)
