"""Owner corrections over the recogniser's transcript: rebuild transcript blocks with corrected words and speaker
names. The recogniser's transcript.json stays as it is; corrections keep its word indices, so times still fit."""

import gzip
import json
from typing import Any

from backend.core.errors import AppError
from backend.document_ir.models import IRBlock
from backend.extraction.formats.audio.extractor import audio_location
from backend.transcription.blocks import Paragraph, ToLocation, paragraph_blocks
from backend.transcription.types import Transcript, Word

MAX_TEXT, MAX_WORDS, MAX_NAME = 200, 60, 40  # one correction's text and span; a speaker name
EDITED_CONF = 1.0  # a word the owner wrote is not a recogniser guess


class BadCorrection(AppError):
    status_code = 422


def correct(
    source: bytes,
    edits: list[dict[str, Any]],
    names: dict[int, str],
    prefix: str = "aud",
    to_location: ToLocation = audio_location,
) -> tuple[list[dict[str, Any]], list[IRBlock]]:
    """Validate corrections against transcript.json, drop those that restore the recogniser's words, and build the
    transcript blocks (video passes its own id prefix and location). `edits` are {start, end, text} over recogniser
    word indices [start, end), not overlapping."""
    doc = json.loads(gzip.decompress(source))
    paras = doc["paragraphs"]
    bounds: list[tuple[int, int]] = []
    first = 0
    for p in paras:
        bounds.append((first, first + len(p["words"])))
        first += len(p["words"])
    words = [w for p in paras for w in p["words"]]
    speakers = int(doc.get("speakers") or 1)

    kept: list[dict[str, Any]] = []
    for edit in sorted(edits, key=lambda e: e["start"]):
        start, end, text = edit["start"], edit["end"], " ".join(str(edit["text"]).split())
        if not any(a <= start < end <= b for a, b in bounds):
            raise BadCorrection("bad_range", "A correction must cover words of one paragraph.")
        if end - start > MAX_WORDS or len(text) > MAX_TEXT:
            raise BadCorrection("too_long", f"A correction replaces up to {MAX_WORDS} words, {MAX_TEXT} characters.")
        if kept and start < kept[-1]["end"]:
            raise BadCorrection("overlap", "Corrections overlap.")
        if text != " ".join(w[0] for w in words[start:end]):
            kept.append({"start": start, "end": end, "text": text})
    for k, name in names.items():
        if not 0 <= k < speakers or not 0 < len(name) <= MAX_NAME:
            raise BadCorrection("bad_speaker", f"A speaker name has 1 to {MAX_NAME} characters.")

    by_start = {e["start"]: e for e in kept}
    out: list[Paragraph] = []
    for p, (a, b) in zip(paras, bounds, strict=True):
        units: list[Word] = []
        ranges: list[tuple[int, int]] = []
        i = a
        while i < b:
            e = by_start.get(i)
            j = e["end"] if e else i + 1
            if e is None:
                t, s, en, c = words[i]
                units.append(Word(t, s, en, c, p["speaker"] or 0))
            elif e["text"]:  # an empty correction removes the words
                units.append(Word(e["text"], words[i][1], words[j - 1][2], EDITED_CONF, p["speaker"] or 0))
            if e is None or e["text"]:
                ranges.append((i, j))
            i = j
        if units:
            out.append(Paragraph(a, units, ranges))
    t = Transcript(words=[], duration=int(doc["duration"]), speakers=speakers, language=doc.get("language", "en"))
    return kept, paragraph_blocks(t, out, prefix, to_location, names)
