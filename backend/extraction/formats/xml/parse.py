"""XML text -> a flat tree of element, attribute and text nodes with exact spans. The viewer (viewers/xml/xml.ts)
mirrors it; a parity fixture checks both node by node.

Rules (identical in both languages):
- Bytes decode like TXT (formats/text/decode.py); offsets are code points into that text, lines 1-based.
- Well-formed XML 1.0 without a DTD processor: the five predefined entities and character references are decoded;
  any other entity fails. A DOCTYPE is skipped (never fetched); one that declares entities is refused, so entity
  expansion attacks and external entities cannot happen.
- Text node = one run of character data, references and CDATA between other markup; whitespace-only runs are not
  nodes. Its span is trimmed of XML whitespace; its value is the decoded run, untrimmed.
- Attribute span is the whole `name="value"`; element span runs from `<` to the end of its end tag.
- Paths are XPath for people: `/shop/orders/order[3]/@id`; a `[k]` step only where same-name siblings exist.
  Prefixed names are written as they appear in the file (no namespace binding).

Iterative, depth-capped. Pure functions, no DB, no network: runs inside the parsing sandbox.
"""

import re
from bisect import bisect_right
from dataclasses import dataclass, field

from backend.core.errors import InvalidFile

MAX_DEPTH = 256
MAX_NODES = 2_000_000
WS_CHARS = " \t\n\r"

_NAME = re.compile(r"[A-Za-z_:À-￿][A-Za-z0-9_:.\-·À-￿]*")
_WS = re.compile(r"[ \t\n\r]*")
_HAS_WS = re.compile(r"[ \t\n\r]")
_MARKUP = re.compile(r"<!--.*?-->|<\?.*?\?>", re.S)  # comments and PIs between children add no space
_REF = re.compile(r"&(?:#([0-9]{1,8})|#x([0-9A-Fa-f]{1,6})|([A-Za-z_][A-Za-z0-9_.\-]*));")
_ENTITIES = {"lt": "<", "gt": ">", "amp": "&", "apos": "'", "quot": '"'}
_TEXT_END = re.compile(r"[<&]")


@dataclass(slots=True)
class Node:
    kind: str  # element | attribute | text
    start: int
    end: int  # exclusive; an element's end is set when it closes
    parent: int  # -1 for the root element
    name: str | None = None  # element / attribute name as written; None for text
    index: int = 0  # position among the parent's children (attributes first)
    value: str = ""  # attribute value or text run, decoded
    children: list[int] = field(default_factory=list)
    pos: int = 1  # 1-based position among same-name siblings (text among text)
    many: bool = False  # the parent has other children of the same name


@dataclass(slots=True)
class Doc:
    text: str
    nodes: list[Node]
    comments: int = 0
    cdata: int = 0
    doctype: bool = False
    max_depth: int = 0
    _starts: list[int] = field(default_factory=list)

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
        while i >= 0:
            steps.append(self.step(i))
            i = self.nodes[i].parent
        return "/" + "/".join(reversed(steps))

    def step(self, i: int) -> str:
        n = self.nodes[i]
        if n.kind == "attribute":
            return f"@{n.name}"
        base = "text()" if n.kind == "text" else str(n.name)
        return f"{base}[{n.pos}]" if n.many else base

    def span(self, i: int) -> list[int]:
        """[char_start, char_end, line_start, line_end] of node i."""
        n = self.nodes[i]
        return [n.start, n.end, self.line(n.start), self.line(max(n.start, n.end - 1))]

    def attrs(self, i: int) -> list[int]:
        return [c for c in self.nodes[i].children if self.nodes[c].kind == "attribute"]

    def content(self, i: int) -> list[int]:
        """Element and text children, in document order."""
        return [c for c in self.nodes[i].children if self.nodes[c].kind != "attribute"]

    def elements(self, i: int) -> list[int]:
        return [c for c in self.nodes[i].children if self.nodes[c].kind == "element"]

    def mixed(self, i: int) -> bool:
        """Text and child elements side by side: prose with inline markup."""
        kinds = {self.nodes[c].kind for c in self.nodes[i].children}
        return "text" in kinds and "element" in kinds

    def text_content(self, i: int) -> str:
        """The element's text as a reader sees it: runs joined, a space where the source had whitespace between
        children (outside comments), whitespace collapsed."""
        out: list[str] = []
        self._collect(i, out)
        return " ".join("".join(out).split())

    def _collect(self, i: int, out: list[str]) -> None:
        n = self.nodes[i]
        if n.kind == "text":
            out.append(n.value)
            return
        prev = -1
        for c in self.content(i):
            if prev >= 0:
                gap = self.text[self.nodes[prev].end : self.nodes[c].start]
                if _HAS_WS.search(_MARKUP.sub("", gap) if "<" in gap else gap):
                    out.append(" ")
            self._collect(c, out)
            prev = c


class _Parser:
    def __init__(self, text: str) -> None:
        self.text, self.n = text, len(text)
        self.nodes: list[Node] = []
        self.comments = self.cdata = self.depth = 0
        self.doctype = False

    def fail(self, pos: int, what: str) -> InvalidFile:
        line = self.text.count("\n", 0, pos) + 1
        col = pos - (self.text.rfind("\n", 0, pos) + 1) + 1
        return InvalidFile("malformed_xml", f"This file isn't valid XML: {what} (line {line:,}, column {col:,}).")

    def ws(self, pos: int) -> int:
        m = _WS.match(self.text, pos)
        assert m is not None
        return m.end()

    def add(self, kind: str, start: int, end: int, parent: int, name: str | None, value: str = "") -> int:
        if len(self.nodes) >= MAX_NODES:
            raise InvalidFile("too_complex", f"This file has more than {MAX_NODES:,} elements, attributes and texts.")
        index = 0
        if parent >= 0:
            siblings = self.nodes[parent].children
            index = len(siblings)
            siblings.append(len(self.nodes))
        self.nodes.append(Node(kind, start, end, parent, name, index, value))
        return len(self.nodes) - 1

    def comment(self, pos: int) -> int:
        close = self.text.find("-->", pos + 4)
        if close < 0:
            raise self.fail(pos, "a comment is never closed")
        self.comments += 1
        return close + 3

    def pi(self, pos: int) -> int:
        m = _NAME.match(self.text, pos + 2)
        if not m:
            raise self.fail(pos, "expected a name after '<?'")
        if m.group().lower() == "xml" and pos != 0:
            raise self.fail(pos, "the XML declaration must be at the very start of the file")
        close = self.text.find("?>", m.end())
        if close < 0:
            raise self.fail(pos, "a '<?' instruction is never closed")
        return close + 2

    def skip_doctype(self, pos: int) -> int:
        text, i, quote, depth = self.text, pos + 9, "", 0
        while i < self.n:
            c = text[i]
            if quote:
                if c == quote:
                    quote = ""
            elif c in "\"'":
                quote = c
            elif c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
            elif c == ">" and depth <= 0:
                break
            i += 1
        else:
            raise self.fail(pos, "the DOCTYPE is never closed")
        if "<!ENTITY" in text[pos:i]:
            raise InvalidFile(
                "dtd_entities",
                "This file declares DTD entities. EveryDoc doesn't expand them, for safety. "
                "Remove the <!ENTITY> declarations and upload it again.",
            )
        self.doctype = True
        return i + 1

    def misc(self, pos: int, prolog: bool) -> int:
        """Whitespace, comments, processing instructions (and in the prolog one DOCTYPE) outside the root."""
        text = self.text
        while True:
            pos = self.ws(pos)
            if text.startswith("<!--", pos):
                pos = self.comment(pos)
            elif text.startswith("<?", pos):
                pos = self.pi(pos)
            elif prolog and text.startswith("<!DOCTYPE", pos):
                if self.doctype:
                    raise self.fail(pos, "a second DOCTYPE")
                pos = self.skip_doctype(pos)
            else:
                return pos

    def ref(self, pos: int) -> tuple[str, int]:
        m = _REF.match(self.text, pos)
        if not m:
            raise self.fail(pos, "a '&' that doesn't start a valid reference (write &amp;)")
        if m.group(3) is not None:
            name = m.group(3)
            if name not in _ENTITIES:
                raise self.fail(pos, f"the entity &{name}; isn't defined (only &lt; &gt; &amp; &apos; &quot; are)")
            return _ENTITIES[name], m.end()
        cp = int(m.group(1)) if m.group(1) is not None else int(m.group(2), 16)
        if cp > 0x10FFFF or 0xD800 <= cp <= 0xDFFF or (cp < 0x20 and cp not in (9, 10, 13)):
            raise self.fail(pos, "a character reference to a character XML doesn't allow")
        return chr(cp), m.end()

    def attr_value(self, start: int, end: int) -> str:
        """Decoded attribute value; literal tabs and newlines become spaces (XML attribute normalisation)."""
        out: list[str] = []
        pos = start
        while pos < end:
            amp = self.text.find("&", pos, end)
            literal = self.text[pos : end if amp < 0 else amp]
            out.append(literal.replace("\t", " ").replace("\n", " "))
            if amp < 0:
                break
            s, pos = self.ref(amp)
            if pos > end:
                raise self.fail(amp, "a reference runs past the end of an attribute value")
            out.append(s)
        return "".join(out)

    def start_tag(self, pos: int, parent: int, depth: int) -> tuple[int, int, bool]:
        """Parse `<name attrs>` at pos; return (node, offset after the tag, self-closing)."""
        text = self.text
        m = _NAME.match(text, pos + 1)
        if not m:
            raise self.fail(pos, "expected an element name after '<'")
        node = self.add("element", pos, -1, parent, m.group())
        if depth > MAX_DEPTH:
            raise InvalidFile("too_deep", f"This file nests elements more than {MAX_DEPTH} levels deep.")
        self.depth = max(self.depth, depth)
        p, seen = m.end(), set()
        while True:
            q = self.ws(p)
            if text.startswith("/>", q):
                self.nodes[node].end = q + 2
                return node, q + 2, True
            if text.startswith(">", q):
                return node, q + 1, False
            if q >= self.n:
                raise self.fail(q, "the file ends inside a tag")
            if q == p:
                raise self.fail(q, "expected whitespace, '>' or '/>' in a tag")
            am = _NAME.match(text, q)
            if not am:
                raise self.fail(q, "expected an attribute name")
            name = am.group()
            if name in seen:
                raise self.fail(q, f"the attribute {name} appears twice")
            seen.add(name)
            r = self.ws(am.end())
            if not text.startswith("=", r):
                raise self.fail(r, f"expected '=' after the attribute {name}")
            r = self.ws(r + 1)
            quote = text[r : r + 1]
            if quote not in ('"', "'"):
                raise self.fail(r, "attribute values must be in quotes")
            close = text.find(quote, r + 1)
            if close < 0:
                raise self.fail(r, "an attribute value is never closed")
            lt = text.find("<", r + 1, close)
            if lt >= 0:
                raise self.fail(lt, "'<' inside an attribute value (write &lt;)")
            self.add("attribute", q, close + 1, node, name, self.attr_value(r + 1, close))
            p = close + 1

    def root(self, pos: int) -> int:
        """Parse the root element at pos and everything inside it; return the offset after it."""
        text, n = self.text, self.n
        stack: list[int] = []
        run_start, run_end, parts = -1, -1, []  # type: ignore[var-annotated]

        def flush() -> None:
            nonlocal run_start, parts
            if run_start >= 0:
                value = "".join(parts)
                if value.strip(WS_CHARS):
                    s, e = run_start, run_end
                    while text[s] in WS_CHARS:
                        s += 1
                    while text[e - 1] in WS_CHARS:
                        e -= 1
                    self.add("text", s, e, stack[-1], None, value)
            run_start, parts = -1, []

        while True:
            if pos >= n:
                raise self.fail(pos, f"the file ends before </{self.nodes[stack[-1]].name}>")
            if text[pos] == "<":
                if text.startswith("</", pos):
                    flush()
                    top = self.nodes[stack[-1]]
                    m = _NAME.match(text, pos + 2)
                    if not m or m.group() != top.name:
                        raise self.fail(pos, f"expected </{top.name}>")
                    q = self.ws(m.end())
                    if not text.startswith(">", q):
                        raise self.fail(q, "expected '>' to end the closing tag")
                    top.end = q + 1
                    stack.pop()
                    pos = q + 1
                    if not stack:
                        return pos
                elif text.startswith("<![CDATA[", pos):
                    close = text.find("]]>", pos + 9)
                    if close < 0:
                        raise self.fail(pos, "a CDATA section is never closed")
                    if run_start < 0:
                        run_start = pos
                    parts.append(text[pos + 9 : close])
                    pos = run_end = close + 3
                    self.cdata += 1
                elif text.startswith("<!--", pos):
                    flush()
                    pos = self.comment(pos)
                elif text.startswith("<?", pos):
                    flush()
                    pos = self.pi(pos)
                elif text.startswith("<!", pos):
                    raise self.fail(pos, "a declaration inside an element")
                else:
                    flush()
                    node, pos, empty = self.start_tag(pos, stack[-1] if stack else -1, len(stack) + 1)
                    if not empty:
                        stack.append(node)
                    elif not stack:
                        return pos
            elif not stack:
                raise self.fail(pos, "expected the root element")
            else:
                if run_start < 0:
                    run_start = pos
                if text[pos] == "&":
                    s, pos = self.ref(pos)
                    parts.append(s)
                else:
                    m = _TEXT_END.search(text, pos)
                    end = n if m is None else m.start()
                    parts.append(text[pos:end])
                    pos = end
                run_end = pos


def _positions(doc: Doc) -> None:
    """Same-name positions for elements and text runs, so paths can carry `[k]` only where it is needed."""
    for parent in doc.nodes:
        if parent.kind != "element":
            continue
        counts: dict[str, int] = {}
        for c in parent.children:
            n = doc.nodes[c]
            if n.kind == "attribute":
                continue
            key = "\0text" if n.kind == "text" else str(n.name)
            counts[key] = counts.get(key, 0) + 1
            n.pos = counts[key]
        for c in parent.children:
            n = doc.nodes[c]
            if n.kind != "attribute":
                n.many = counts["\0text" if n.kind == "text" else str(n.name)] > 1


def parse(text: str) -> Doc:
    """Parse decoded text. Raises InvalidFile with the line and column of the first problem."""
    p = _Parser(text)
    pos = p.misc(0, prolog=True)
    if pos >= p.n:
        raise InvalidFile("empty", "This XML file has no root element.")
    if not text.startswith("<", pos) or text.startswith(("<!", "</"), pos):
        raise p.fail(pos, "expected the root element")
    pos = p.misc(p.root(pos), prolog=False)
    if pos < p.n:
        raise p.fail(pos, "more content after the root element (an XML file has exactly one)")
    doc = Doc(text, p.nodes, p.comments, p.cdata, p.doctype, p.depth)
    _positions(doc)
    return doc
