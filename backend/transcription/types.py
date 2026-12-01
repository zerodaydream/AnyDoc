"""Transcript types. Times are milliseconds from the start of the recording."""

from dataclasses import dataclass, field


@dataclass(slots=True)
class Word:
    text: str  # as the recogniser wrote it, with case and punctuation
    start: int
    end: int
    conf: float  # 0..1: exp(mean log-probability of its tokens)
    speaker: int = 0  # 0-based, numbered by first appearance; 0 when diarization is off or finds one voice


@dataclass(slots=True)
class SpeakerTurn:
    """A stretch of the recording where one speaker talks (from the diarizer)."""

    start: int
    end: int
    speaker: int

    @property
    def ms(self) -> int:
        return self.end - self.start


@dataclass(slots=True)
class Transcript:
    words: list[Word]
    duration: int
    speakers: int = 1  # distinct voices found
    language: str = "en"
    notes: dict[str, object] = field(default_factory=dict)  # engine names, counts: stored in document metadata
