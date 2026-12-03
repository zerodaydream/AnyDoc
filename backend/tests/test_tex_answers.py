"""LaTeX in answers: single-escaped commands repaired, streamed text stays monotonic, LaTeX quotes still validate."""

import json

import pytest

from backend.answering.engine import AnswerSession
from backend.answering.tex import repair_escapes
from backend.grounding.validator import EvidenceBlock

# As PDFium reads an arXiv equation whose LaTeX source is in the text layer (main.pdf, equation 9).
EQUATION = (
    r"\begin {aligned} \mathcal {L}_{\text {CE}}^{H} &= -\frac {1}{K} \sum _{i=1}^K \sum _{j=1}^K y_{i,j} "
    r"\log (p_{i,j}^h), \\ \mathcal {L}_{\text {CE}}^{L} &= -\frac {1}{K} \sum _{i=1}^K \sum _{j=1}^K y_{i,j} "
    r"\log (p_{i,j}^l), \end {aligned}"
)
INTRO = "We define the similarity score along the HQ axis. The cross-entropy losses are then defined as"


@pytest.fixture
def blocks() -> dict[str, EvidenceBlock]:
    words: list[list[float]] = []
    return {
        "b0": EvidenceBlock("pdf:5:0:aa", "pdf", INTRO, 5, {"words": words}),
        "b1": EvidenceBlock("pdf:5:1:bb", "pdf", EQUATION, 5, {"words": words}),
    }


def test_single_escaped_commands_are_restored() -> None:
    broken = json.loads('"\\frac{1}{K} \\text{CE} \\begin{x} \\right) \\nabla f \\neq 0"'.replace("\\\\", "\\"))
    assert "\f" in broken and "\t" in broken  # what the model's JSON really decodes to
    assert repair_escapes(broken) == r"\frac{1}{K} \text{CE} \begin{x} \right) \nabla f \neq 0"


def test_real_line_breaks_are_kept() -> None:
    text = "Steps:\n- first\nNext the equation\n\\nabla"
    assert repair_escapes(text) == text  # "\nNext" is a line break; an already escaped \nabla is untouched


def _stream(obj: dict[str, object], step: int = 5) -> str:
    """The model's JSON with the commands single-escaped, as Gemini sometimes writes them."""
    return json.dumps(obj).replace("\\\\frac", "\\frac").replace("\\\\text", "\\text").replace("\\\\begin", "\\begin")


def test_latex_answer_streams_monotonic_and_validates(blocks: dict[str, EvidenceBlock]) -> None:
    text = r"The losses are defined as follows. \[ \mathcal{L}_{\text{CE}}^{H} = -\frac{1}{K} \sum y_{i,j} \]"
    answer: dict[str, object] = {
        "status": "answered",
        "segments": [
            {
                "text": text,
                "evidence": [
                    {"block_id": "b0", "quote": "The cross-entropy losses are then defined as"},
                    {"block_id": "b1", "quote": EQUATION[:60]},
                ],
            }
        ],
    }
    raw = _stream(answer)
    s = AnswerSession(blocks, 90)
    events = [e for i in range(0, len(raw), 5) for e in s.feed(raw[: i + 5])]
    status, tail = s.finish(raw)
    events += tail
    streamed = "".join(e["data"]["text"] for e in events if e["event"] == "text_delta")
    assert streamed == text  # repaired, and never a wrong character sent early
    assert status == "answered"
    assert not [e for e in events if e["event"] == "segment_retracted"]
    assert len([e for e in events if e["event"] == "citation"]) == 2


def test_a_number_the_equation_lacks_is_still_refused(blocks: dict[str, EvidenceBlock]) -> None:
    seg = {"text": r"\[ \mathcal{L} = -\frac{1}{7K} \]", "evidence": [{"block_id": "b1", "quote": EQUATION[:60]}]}
    s = AnswerSession(blocks, 90)
    _, events = s.finish(json.dumps({"status": "answered", "segments": [seg]}))
    assert {"event": "segment_retracted", "data": {"segment": 0, "reason": "unverified_number"}} in events
