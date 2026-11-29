"""JSON / JSON Lines text -> a flat tree of nodes with exact spans. The viewer (viewers/json/json.ts) mirrors it.

Rules (identical in both languages, checked by a parity fixture):
- Bytes decode like TXT (formats/text/decode.py); offsets are code points into that text, lines 1-based.
- RFC 8259 values. Tolerated (owner decision, the file is then "jsonc"): `//` and `/* */` comments wherever
  whitespace may stand, and one trailing comma before `]` or `}`. NaN, Infinity, single quotes and unquoted keys fail.
- JSON Lines: every non-blank line is one complete value; they become the elements of a virtual root array that
  spans the whole text. Comments are not allowed there.
- A node's span is its value only (a member's key is recorded separately). Duplicate keys are kept as separate nodes.
- Paths are RFC 9535 normalised paths in the dot form people read: `$.a.b[0]`, `$['two words']`.

Iterative (no recursion), depth-capped. Pure functions, no DB, no network: runs inside the parsing sandbox.
"""

import json.decoder
import re
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass, field
from json.decoder import JSONDecodeError

from backend.core.errors import InvalidFile

# The stdlib's C string scanner (decodes escapes, rejects raw control characters); typeshed doesn't list it.
scanstring: Callable[[str, int, bool], tuple[str, int]] = json.decoder.scanstring  # type: ignore[attr-defined]

MAX_DEPTH = 256
MAX_NODES = 2_000_000

_WS = re.compile(r"[ \t\n\r]*")
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_LITERALS = (("true", "bool"), ("false", "bool"), ("null", "null"))
_CLOSE = {"object": "}", "array": "]"}


@dataclass(slots=True)
class Node:
    kind: str  # object | array | string | number | bool | null
    start: int
    end: int  # exclusive; a container's end is set when it closes
    parent: int  # -1 for the root
    key: str | None = None  # member name; None for array elements and the root
    index: int = 0  # position among the parent's children
    value: str = ""  # decoded text of a string; the source text of a number, true, false, null
    children: list[int] = field(default_factory=list)


@dataclass(slots=True)
class Doc:
    text: str
    nodes: list[Node]
    lines_mode: bool  # JSON Lines: nodes[0] is the virtual root array
    comments: int = 0
    trailing_commas: int = 0
    duplicate_keys: int = 0
    max_depth: int = 0
    _starts: list[int] = field(default_factory=list)

    @property
    def syntax(self) -> str:
        if self.lines_mode:
            return "jsonl"
        return "jsonc" if self.comments or self.trailing_commas else "json"

    def line(self, pos: int) -> int:
        """1-based line of code-point offset `pos`."""
        if not self._starts:
            self._starts = [0] + [m.end() for m in re.finditer("\n", self.text)]
        return bisect_right(self._starts, pos)

    @property
    def line_count(self) -> int:
        return self.text.count("\n") + (0 if self.text.endswith("\n") or not self.text else 1)

    def path(self, i: int) -> str:
        steps: list[str] = []
        while (n := self.nodes[i]).parent >= 0:
            steps.append(step(n.key) if n.key is not None else f"[{n.index}]")
            i = n.parent
        return "$" + "".join(reversed(steps))

    def span(self, i: int) -> list[int]:
        """[char_start, char_end, line_start, line_end] of node i."""
        n = self.nodes[i]
        return [n.start, n.end, self.line(n.start), self.line(max(n.start, n.end - 1))]


def step(key: str) -> str:
    """One member step of a path: `.name` for identifiers, else `['...']` with RFC 9535 escapes."""
    if _IDENT.fullmatch(key):
        return f".{key}"
    esc = key.replace("\\", "\\\\").replace("'", "\\'")
    esc = "".join(c if c >= " " else f"\\u{ord(c):04x}" for c in esc)
    return f"['{esc}']"


class _Parser:
    def __init__(self, text: str, *, comments: bool) -> None:
        self.text, self.n = text, len(text)
        self.allow_comments = comments
        self.nodes: list[Node] = []
        self.comments = self.trailing = self.duplicates = self.depth = 0

    def fail(self, pos: int, what: str) -> InvalidFile:
        line = self.text.count("\n", 0, pos) + 1
        col = pos - (self.text.rfind("\n", 0, pos) + 1) + 1
        return InvalidFile("malformed_json", f"This file isn't valid JSON: {what} (line {line:,}, column {col:,}).")

    def ws(self, pos: int) -> int:
        text = self.text
        while True:
            m = _WS.match(text, pos)
            assert m is not None
            pos = m.end()
            if not self.allow_comments or not text.startswith("/", pos):
                return pos
            if text.startswith("//", pos):
                nl = text.find("\n", pos)
                pos = self.n if nl < 0 else nl
            elif text.startswith("/*", pos):
                close = text.find("*/", pos + 2)
                if close < 0:
                    raise self.fail(pos, "a /* comment is never closed")
                pos = close + 2
            else:
                return pos
            self.comments += 1

    def add(self, kind: str, start: int, end: int, parent: int, key: str | None) -> int:
        if len(self.nodes) >= MAX_NODES:
            raise InvalidFile("too_complex", f"This file has more than {MAX_NODES:,} values.")
        index = 0
        if parent >= 0:
            siblings = self.nodes[parent].children
            index = len(siblings)
            siblings.append(len(self.nodes))
        self.nodes.append(Node(kind, start, end, parent, key, index))
        return len(self.nodes) - 1

    def key(self, pos: int, seen: set[str]) -> tuple[str, int]:
        if not self.text.startswith('"', pos):
            raise self.fail(pos, "expected a quoted member name")
        try:
            key, pos = scanstring(self.text, pos + 1, True)
        except JSONDecodeError as e:
            raise self.fail(e.pos, e.msg.lower().replace(" starting at", "")) from None
        if key in seen:
            self.duplicates += 1
        seen.add(key)
        pos = self.ws(pos)
        if not self.text.startswith(":", pos):
            raise self.fail(pos, "expected ':' after a member name")
        return key, self.ws(pos + 1)

    def value(self, pos: int, parent: int, key: str | None) -> int:
        """Parse one value starting at `pos` (whitespace already skipped); return the offset after it."""
        text = self.text
        stack: list[tuple[int, set[str]]] = []  # open containers: (node, keys seen)
        base_depth = 0
        while True:
            if pos >= self.n:
                raise self.fail(pos, "the file ends in the middle of a value")
            c = text[pos]
            if c in "{[":
                kind = "object" if c == "{" else "array"
                node = self.add(kind, pos, -1, parent, key)
                stack.append((node, set()))
                self.depth = max(self.depth, base_depth + len(stack))
                if len(stack) > MAX_DEPTH:
                    raise InvalidFile("too_deep", f"This file nests values more than {MAX_DEPTH} levels deep.")
                pos = self.ws(pos + 1)
                if text.startswith(_CLOSE[kind], pos):  # empty container
                    self.nodes[node].end = pos + 1
                    stack.pop()
                    pos += 1
                else:
                    parent, key = node, None
                    if kind == "object":
                        key, pos = self.key(pos, stack[-1][1])
                    continue
            elif c == '"':
                try:
                    s, end = scanstring(text, pos + 1, True)
                except JSONDecodeError as e:
                    raise self.fail(e.pos, e.msg.lower().replace(" starting at", "")) from None
                self.nodes[self.add("string", pos, end, parent, key)].value = s
                pos = end
            else:
                m = _NUMBER.match(text, pos)
                if m:
                    kind, end = "number", m.end()
                else:
                    lit = next(((w, k) for w, k in _LITERALS if text.startswith(w, pos)), None)
                    if lit is None:
                        raise self.fail(pos, "expected a value")
                    kind, end = lit[1], pos + len(lit[0])
                if end < self.n and (text[end].isalnum() or text[end] in "._"):
                    raise self.fail(pos, "expected a value")
                self.nodes[self.add(kind, pos, end, parent, key)].value = text[pos:end]
                pos = end
            # After a value: close containers or move on to the next member/element.
            while stack:
                node, seen = stack[-1]
                kind = self.nodes[node].kind
                pos = self.ws(pos)
                if text.startswith(",", pos):
                    pos = self.ws(pos + 1)
                    if text.startswith(_CLOSE[kind], pos):
                        if not self.allow_comments:
                            raise self.fail(pos, f"a comma before '{_CLOSE[kind]}'")
                        self.trailing += 1
                    else:
                        parent, key = node, None
                        if kind == "object":
                            key, pos = self.key(pos, seen)
                        break
                if text.startswith(_CLOSE[kind], pos):
                    self.nodes[node].end = pos + 1
                    stack.pop()
                    pos += 1
                    continue
                if pos >= self.n:
                    raise self.fail(pos, f"the file ends before '{_CLOSE[kind]}'")
                raise self.fail(pos, f"expected ',' or '{_CLOSE[kind]}'")
            if not stack:
                return pos


def parse(text: str, *, lines_mode: bool = False) -> Doc:
    """Parse decoded text. Raises InvalidFile with the line and column of the first problem."""
    p = _Parser(text, comments=not lines_mode)
    if lines_mode:
        root = p.add("array", 0, len(text), -1, None)
        pos = 0
        while pos < p.n:
            nl = text.find("\n", pos)
            end = p.n if nl < 0 else nl
            start = _WS.match(text, pos).end()  # type: ignore[union-attr]
            if start < end:  # not a blank line
                after = p.value(start, root, None)
                rest = text[after:end] if after <= end else "\n"
                if after > end or rest.strip(" \t\r"):
                    raise p.fail(min(after, end), "each line must hold exactly one complete JSON value")
            pos = end + 1
        if not p.nodes[root].children:
            raise InvalidFile("empty", "This JSON Lines file has no values in it.")
    else:
        start = p.ws(0)
        if start >= p.n:
            raise InvalidFile("empty", "This JSON file has no value in it.")
        end = p.ws(p.value(start, -1, None))
        if end < p.n:
            raise p.fail(end, "more content after the end of the JSON value (one value per line? name it .jsonl)")
    return Doc(text, p.nodes, lines_mode, p.comments, p.trailing, p.duplicates, p.depth)
