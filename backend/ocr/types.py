"""OCR result types. Boxes are pixels (x0, y0, x1, y1), top-left origin, in the frame of the image that was read."""

from dataclasses import dataclass, field

Box = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class OcrWord:
    text: str
    conf: float  # mean recogniser confidence of its characters, 0..1
    box: Box


@dataclass(slots=True)
class OcrLine:
    words: list[OcrWord]
    box: Box
    conf: float  # the recogniser's score for the whole line

    @property
    def height(self) -> float:
        return max(1.0, self.box[3] - self.box[1])


@dataclass(slots=True)
class OcrParagraph:
    lines: list[OcrLine]
    heading: bool = False

    def spans(self) -> tuple[str, list[tuple[int, int, OcrWord]]]:
        """Paragraph text (words joined by single spaces) and each word's char span in it."""
        parts: list[str] = []
        spans: list[tuple[int, int, OcrWord]] = []
        pos = 0
        for ln in self.lines:
            for w in ln.words:
                if parts:
                    parts.append(" ")
                    pos += 1
                spans.append((pos, pos + len(w.text), w))
                parts.append(w.text)
                pos += len(w.text)
        return "".join(parts), spans

    @property
    def conf(self) -> float:
        words = [w for ln in self.lines for w in ln.words]
        return sum(w.conf for w in words) / len(words) if words else 0.0

    @property
    def box(self) -> Box:
        return union([ln.box for ln in self.lines])


@dataclass(slots=True)
class OcrPage:
    width: int
    height: int
    rotation: int  # degrees the content was turned (0/90/180/270, clockwise); boxes are already in the input frame
    paragraphs: list[OcrParagraph] = field(default_factory=list)
    unread: list[Box] = field(default_factory=list)  # ink the recogniser couldn't read: handwriting, signatures
    figures: list[Box] = field(default_factory=list)  # pictures inside the page (charts, photos, diagrams)
    blank: bool = False  # one flat colour: nothing to read or describe

    @property
    def text_chars(self) -> int:
        return sum(len(w.text) for p in self.paragraphs for ln in p.lines for w in ln.words)


def union(boxes: list[Box]) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
