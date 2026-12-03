"""PDFium text-page characters as Python text. Shared by the formats that read PDFium text (PDF, PPTX renders).

PDFium reports UTF-16 code units: a character outside the BMP (math italic 𝑥, emoji) arrives as two surrogate
halves at consecutive indexes with the same box. They are joined here; a lone half becomes U+FFFD.
"""

from typing import Any

import pypdfium2.raw as raw

_HIGH = range(0xD800, 0xDC00)
_LOW = range(0xDC00, 0xE000)


def char_at(textpage: Any, i: int, count: int) -> str | None:
    """Character at index `i` ("" for PDFium's 0), or None for the second half of a pair already joined at i - 1."""
    cp = raw.FPDFText_GetUnicode(textpage, i)
    if cp in _LOW:
        return None if i and raw.FPDFText_GetUnicode(textpage, i - 1) in _HIGH else "�"
    if cp in _HIGH:
        low = raw.FPDFText_GetUnicode(textpage, i + 1) if i + 1 < count else 0
        return chr(0x10000 + ((cp - 0xD800) << 10) + (low - 0xDC00)) if low in _LOW else "�"
    return chr(cp) if cp else ""
