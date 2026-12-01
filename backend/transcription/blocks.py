"""Transcript -> paragraphs -> IR blocks. Format-free: the format passes a location factory (as OCR's blocks do)."""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel

from backend.document_ir.models import IRBlock
from backend.transcription.types import Transcript, Word

PAUSE_MS = 2000  # a silence this long starts a new paragraph
SOFT_WORDS, SOFT_MS = 60, 40_000  # past either, a paragraph ends at the next sentence end
HARD_WORDS = 120  # and here regardless
_SENTENCE_END = (".", "?", "!")

ToLocation = Callable[[int, int, int, int], BaseModel]  # (start_ms, end_ms, first_word, end_word) -> location


@dataclass(slots=True)
class Paragraph:
    first: int  # index of its first word in the transcript
    words: list[Word]
    # Recogniser words each entry stands for, [first, end); None = one each, in order. A correction can stand for
    # several (or one word corrected into a phrase), so word indices stay those of the recogniser's transcript.
    ranges: list[tuple[int, int]] | None = None

    @property
    def speaker(self) -> int:
        return self.words[0].speaker


def paragraphs(words: list[Word]) -> list[Paragraph]:
    """Readable stretches: one speaker each, split at long pauses, and at sentence ends once long."""
    out: list[Paragraph] = []
    for i, w in enumerate(words):
        cur = out[-1] if out else None
        if cur is not None:
            last = cur.words[-1]
            long = len(cur.words) >= SOFT_WORDS or last.end - cur.words[0].start >= SOFT_MS
            if not (
                w.speaker != cur.speaker
                or w.start - last.end >= PAUSE_MS
                or len(cur.words) >= HARD_WORDS
                or (long and last.text.endswith(_SENTENCE_END))
            ):
                cur.words.append(w)
                continue
        out.append(Paragraph(i, [w]))
    return out


def speaker_label(speaker: int, names: dict[int, str] | None = None) -> str:
    """The name the owner gave this voice, else "Speaker 2"."""
    return (names or {}).get(speaker) or f"Speaker {speaker + 1}"


def paragraph_blocks(
    t: Transcript, paras: list[Paragraph], prefix: str, to_location: ToLocation, names: dict[int, str] | None = None
) -> list[IRBlock]:
    """One block per paragraph. With several voices (or a named one) the content starts "Speaker 2: ", so search,
    the model and quotes all see who spoke. format_metadata["words"] holds each word's [char_start, char_end,
    start_ms, end_ms, word_start, word_end]."""
    blocks: list[IRBlock] = []
    for p in paras:
        labelled = t.speakers > 1 or p.speaker in (names or {})
        label = speaker_label(p.speaker, names)
        lead = f"{label}: " if labelled else ""
        spans: list[list[int]] = []
        pos = len(lead)
        for j, w in enumerate(p.words):
            w0, w1 = p.ranges[j] if p.ranges else (p.first + j, p.first + j + 1)
            spans.append([pos, pos + len(w.text), w.start, w.end, w0, w1])
            pos += len(w.text) + 1
        content = lead + " ".join(w.text for w in p.words)
        digest = hashlib.sha1(content.encode(), usedforsecurity=False).hexdigest()[:8]
        start, end = p.words[0].start, p.words[-1].end
        blocks.append(
            IRBlock(
                block_id=f"{prefix}:{start}:{len(blocks)}:{digest}",
                ordinal=len(blocks),
                type="paragraph",
                content=content,
                page=None,
                source_location=to_location(start, end, spans[0][4], spans[-1][5]),
                format_metadata={
                    "words": spans,
                    "first": p.first,
                    **({"speaker": label} if labelled else {}),
                },
                confidence=round(sum(w.conf for w in p.words) / len(p.words), 3),
            )
        )
    return blocks
