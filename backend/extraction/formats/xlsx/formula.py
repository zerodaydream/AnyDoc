"""Excel formula text -> syntax tree. Our own small parser (TECHNOLOGY_EVALUATION D14): no code is generated or
executed, a formula is only ever walked by evaluate.py.

Grammar (Excel precedence, lowest first): comparison (= <> < > <= >=), & , + -, * /, ^, postfix %, prefix - +.
Operands: numbers, "text" ("" = a quote), TRUE/FALSE, error literals, references (A1, $A$1, A1:B5, A:A, 3:3, with an
optional Sheet! or 'Sheet name'! prefix), defined names, function calls (an `_xlfn.` / `_xlws.` prefix is dropped).
Not read (the cell is reported as not computed): array constants {1,2}, structured references Table1[Col], external
workbooks [1]Sheet!A1, reference unions and intersections, 3-D references Sheet1:Sheet3!A1.

Trees are tuples, cheap to build and walk:
    ("num", 1.0) ("str", "a") ("bool", True) ("err", "#N/A") ("name", "RATE")
    ("ref", sheet | None, r0, c0, r1, c1)       rows 1-based, cols 0-based, inclusive
    ("call", "SUM", [args])  ("neg", x)  ("pct", x)  ("op", "+", a, b)
"""

import re
from dataclasses import dataclass
from typing import Any

from backend.extraction.formats.xlsx.values import ERRORS

MAX_ROW = 1_048_576
MAX_COL = 16_383
MAX_LENGTH = 8192  # Excel's own limit on formula length

Node = tuple[Any, ...]


class Unsupported(Exception):
    """The formula uses something EveryDoc doesn't compute. The message says what, in plain words."""


_SHEET = r"(?:'(?:[^']|'')+'|[A-Za-z_À-￿][\w.À-￿]*)!"
_CELL = r"\$?[A-Za-z]{1,3}\$?[0-9]+"
_TOKENS = re.compile(
    rf"""
    (?P<ws>\s+)
  | (?P<str>"(?:[^"]|"")*")
  | (?P<err>{"|".join(re.escape(e) for e in sorted(ERRORS, key=len, reverse=True))})
  | (?P<ref>(?P<sheet>{_SHEET})?(?:
        (?P<cells>{_CELL}(?::{_CELL})?)
      | (?P<cols>\$?[A-Za-z]{{1,3}}:\$?[A-Za-z]{{1,3}})
      | (?P<rows>\$?[0-9]+:\$?[0-9]+)
    )(?![\w(\[]))
  | (?P<num>(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?)
  | (?P<func>(?:_xlfn\.|_xlws\.)?[A-Za-z_][\w.]*(?=\())
  | (?P<name>(?P<nsheet>{_SHEET})?[A-Za-z_\\][\w.]*)
  | (?P<op><=|>=|<>|[-+*/^&=<>%(),:;{{}}\[\]!])
    """,
    re.X,
)
_PART = re.compile(r"(\$?)([A-Za-z]{1,3})?(\$?)([0-9]+)?")


@dataclass(slots=True)
class Token:
    kind: str  # str err ref num func name op
    text: str
    start: int
    sheet: str | None = None  # for refs and names: the sheet prefix, unquoted


def _unquote_sheet(prefix: str | None) -> str | None:
    if not prefix:
        return None
    s = prefix[:-1]
    return s[1:-1].replace("''", "'") if s.startswith("'") else s


def tokenize(text: str) -> list[Token]:
    if len(text) > MAX_LENGTH:
        raise Unsupported("the formula is longer than Excel allows")
    out: list[Token] = []
    i = 0
    while i < len(text):
        m = _TOKENS.match(text, i)
        if not m or m.end() == i:
            raise Unsupported(f"the formula has text EveryDoc can't read at position {i + 1}")
        kind = m.lastgroup
        if kind in ("sheet", "cells", "cols", "rows"):
            kind = "ref"
        if kind == "nsheet":
            kind = "name"
        assert kind is not None
        if kind != "ws":
            sheet = m.group("sheet") if kind == "ref" else m.group("nsheet") if kind == "name" else None
            out.append(Token(kind, m.group(), i, _unquote_sheet(sheet)))
        i = m.end()
    return out


def _col(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n - 1


def _letters(col: int) -> str:
    s, n = "", col + 1
    while n:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


def sheet_ref(name: str) -> str:
    """How Excel writes a sheet in a reference: Sales, 'Q3 2026'."""
    plain = bool(name) and name.replace("_", "").isalnum() and not name[0].isdigit()
    return name if plain else "'" + name.replace("'", "''") + "'"


def _ref_body(tok: Token) -> str:
    """The reference without its sheet prefix."""
    body = tok.text
    if tok.sheet is not None:
        body = body[body.rindex("!") + 1 :]
    return body


def shift_formula(text: str, dr: int, dc: int) -> str:
    """A shared formula's text as it reads in a cell `dr` rows and `dc` columns from the defining cell: relative
    parts of references move, `$` parts stay. A reference pushed off the sheet becomes #REF!."""
    if not dr and not dc:
        return text
    try:
        tokens = tokenize(text)
    except Unsupported:
        return text
    out, last = [], 0
    for t in tokens:
        if t.kind != "ref":
            continue
        body = _ref_body(t)
        moved: list[str | None] = []
        for part in body.split(":"):
            m = _PART.fullmatch(part)
            assert m is not None
            ca, letters, ra, digits = m.group(1), m.group(2), m.group(3), m.group(4)
            s: str | None = ""
            if letters:
                c = _col(letters) + (0 if ca else dc)
                s = ca + _letters(c) if 0 <= c <= MAX_COL else None
            if s is not None and digits:
                r = int(digits) + (0 if ra else dr)
                s = None if not 1 <= r <= MAX_ROW else s + ra + str(r)
            moved.append(s)
        prefix = t.text[: len(t.text) - len(body)]
        new = "#REF!" if any(p is None for p in moved) else prefix + ":".join(p for p in moved if p is not None)
        out.append(text[last : t.start] + new)
        last = t.start + len(t.text)
    out.append(text[last:])
    return "".join(out)


def _ref_node(tok: Token) -> Node:
    body = _ref_body(tok).replace("$", "")
    a, _, b = body.partition(":")
    b = b or a
    ma, mb = _PART.fullmatch(a), _PART.fullmatch(b)
    assert ma is not None and mb is not None
    _, la, _, da = ma.groups()
    _, lb, _, db = mb.groups()
    c0 = _col(la) if la else 0
    c1 = _col(lb) if lb else MAX_COL
    r0 = int(da) if da else 1
    r1 = int(db) if db else MAX_ROW
    if not (1 <= r0 <= MAX_ROW and 1 <= r1 <= MAX_ROW and c0 <= MAX_COL and c1 <= MAX_COL):
        return ("err", "#REF!")
    return ("ref", tok.sheet, min(r0, r1), min(c0, c1), max(r0, r1), max(c0, c1))


_BINARY = {"=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1, "&": 2, "+": 3, "-": 3, "*": 4, "/": 4, "^": 5}


class _Parser:
    def __init__(self, tokens: list[Token]) -> None:
        self.toks, self.i = tokens, 0

    def peek(self) -> Token | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self) -> Token:
        tok = self.peek()
        if tok is None:
            raise Unsupported("the formula ends too early")
        self.i += 1
        return tok

    def expect(self, text: str) -> None:
        tok = self.take()
        if tok.text != text:
            raise Unsupported(f"the formula has {tok.text!r} where {text!r} was expected")

    def expr(self, min_prec: int = 0) -> Node:
        left = self.unary()
        while True:
            tok = self.peek()
            if tok is None or tok.kind != "op":
                return left
            if tok.text == "%":
                self.i += 1
                left = ("pct", left)
                continue
            prec = _BINARY.get(tok.text)
            if prec is None or prec <= min_prec:
                return left
            self.i += 1
            # left-associative everywhere, ^ included (Excel: 2^3^2 = 64)
            left = ("op", tok.text, left, self.expr(prec))

    def unary(self) -> Node:
        """Prefix minus binds tighter than ^ in Excel: -2^2 = 4."""
        tok = self.peek()
        if tok is not None and tok.kind == "op" and tok.text in ("-", "+"):
            self.i += 1
            operand = self.unary_operand()
            return ("neg", operand) if tok.text == "-" else operand
        return self.primary()

    def unary_operand(self) -> Node:
        node = self.unary()
        while (tok := self.peek()) is not None and tok.kind == "op" and tok.text == "%":
            self.i += 1
            node = ("pct", node)
        return node

    def primary(self) -> Node:
        tok = self.take()
        if tok.kind == "num":
            return ("num", float(tok.text))
        if tok.kind == "str":
            return ("str", tok.text[1:-1].replace('""', '"'))
        if tok.kind == "err":
            return ("err", tok.text)
        if tok.kind == "ref":
            nxt = self.peek()
            if nxt is not None and nxt.text in (":", "!"):
                raise Unsupported("the formula uses a reference form EveryDoc doesn't read (3-D or joined ranges)")
            return _ref_node(tok)
        if tok.kind == "func":
            name = tok.text.upper().removeprefix("_XLFN.").removeprefix("_XLWS.")
            self.expect("(")
            args: list[Node] = []
            if (nxt := self.peek()) is not None and nxt.text == ")":
                self.i += 1
                return ("call", name, args)
            while True:
                nxt = self.peek()
                if nxt is not None and nxt.text in (",", ")"):
                    args.append(("missing",))  # an omitted argument: IF(A1,,2)
                else:
                    args.append(self.expr())
                sep = self.take()
                if sep.text == ")":
                    return ("call", name, args)
                if sep.kind == "ref":
                    raise Unsupported("the formula uses a reference union or intersection")
                if sep.text != ",":
                    raise Unsupported(f"the formula has {sep.text!r} inside a function's arguments")
        if tok.kind == "name":
            upper = tok.text.upper()
            if tok.sheet is None and upper in ("TRUE", "FALSE"):
                return ("bool", upper == "TRUE")
            if (nxt := self.peek()) is not None and nxt.text == "[":
                raise Unsupported("the formula uses a table reference (Table[Column])")
            return ("name", upper if tok.sheet is None else f"{tok.sheet.upper()}!{upper.rsplit('!', 1)[-1]}")
        if tok.text == "(":
            node = self.expr()
            self.expect(")")
            return node
        if tok.text == "{":
            raise Unsupported("the formula uses an array constant {…}")
        if tok.text == "[":
            raise Unsupported("the formula refers to another workbook")
        raise Unsupported(f"the formula has {tok.text!r} where a value was expected")


def parse(text: str) -> Node:
    """Formula text (without "=") -> tree. Raises Unsupported."""
    p = _Parser(tokenize(text.lstrip("=")))
    node = p.expr()
    if p.peek() is not None:
        tok = p.take()
        if tok.text == "," or tok.kind == "ref":
            raise Unsupported("the formula uses a reference union or intersection")
        raise Unsupported(f"the formula has {tok.text!r} after its end")
    return node
