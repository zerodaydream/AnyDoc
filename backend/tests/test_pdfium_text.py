"""PDFium UTF-16 code units -> Python characters (surrogate pairs from math italic letters, emoji)."""

import pytest

from backend.extraction import pdfium_text


@pytest.mark.parametrize(
    ("units", "want"),
    [
        ([0x61, 0xD835, 0xDC65, 0x62], ["a", "𝑥", None, "b"]),  # math italic x, as in arXiv PDFs
        ([0xDC65, 0x61], ["�", "a"]),  # a lone low half
        ([0x61, 0xD835], ["a", "�"]),  # a high half at the end
        ([0x00], [""]),
    ],
)
def test_surrogate_pairs_are_joined(monkeypatch: pytest.MonkeyPatch, units: list[int], want: list[str | None]) -> None:
    monkeypatch.setattr("backend.extraction.pdfium_text.raw.FPDFText_GetUnicode", lambda _tp, i: units[i])
    got = [pdfium_text.char_at(None, i, len(units)) for i in range(len(units))]
    assert got == want
    "".join(c for c in got if c).encode()  # no lone surrogates left: UTF-8 encodes
