"""Repair LaTeX commands the model escaped once inside its JSON answer (`"\\frac"` decodes as form feed + "rac").

Control characters never belong in answer text or quotes, so each is turned back into its backslash command. A
newline is repaired only before a known command name (`\\nabla`, `\\neq`); every other newline is a real line break.
"""

import re

_CONTROL = {"\b": "\\b", "\f": "\\f", "\t": "\\t", "\r": "\\r", "\v": "\\v"}
_CONTROL_RE = re.compile("[\b\f\t\r\v]")
_NEWLINE_CMD = re.compile(r"\n(abla|eq|eg|u|ot|otin|ewline|i|leq|geq|mid|exists|subseteq|ormalsize)(?![A-Za-z])")


def repair_escapes(text: str) -> str:
    """Text with single-escaped LaTeX commands restored. Deterministic on every prefix, so streaming stays monotonic."""
    if not text:
        return text
    text = _CONTROL_RE.sub(lambda m: _CONTROL[m.group()], text)
    return _NEWLINE_CMD.sub(lambda m: "\\n" + m.group(1), text)
