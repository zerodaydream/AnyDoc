"""Read a .pptx into slides, shapes and text with absolute frames in slide points (ADR-0012).

Pure function over the safe OOXML package reader: runs inside the parsing sandbox, never renders anything.
"""

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

from backend.core.errors import InvalidFile
from backend.extraction.ooxml import Package, attr, child, children, local, open_package

EMU_PER_PT = 12700
NOUN = "PowerPoint file"
MAIN_TYPES = ("application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",)
TITLE_TYPES = {"title", "ctrTitle"}
SKIP_PLACEHOLDERS = {"dt", "sldNum"}  # date and slide-number fields: no content of their own
_HIDDEN_PTS = {"parTrans", "sibTrans", "pres", "doc"}  # SmartArt points that carry no node text

Box = tuple[float, float, float, float]  # x0, y0, x1, y1 in points, origin top-left
Transform = Callable[[tuple[float, float, float, float]], tuple[float, float, float, float]]


@dataclass(slots=True)
class Shape:
    id: int
    name: str
    kind: str  # text | title | table | chart | smartart | picture
    box: Box
    rot: float = 0.0  # degrees clockwise
    paras: list[str] = field(default_factory=list)  # text, title, smartart: one entry per paragraph / node
    levels: list[int] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)  # table, chart (header row first)
    title: str = ""  # chart title
    alt: str = ""  # picture / chart / table description
    placeholder: str | None = None
    links: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Comment:
    author: str
    text: str
    date: str


@dataclass(slots=True)
class Slide:
    index: int  # 1-based
    hidden: bool
    section: str
    title: str
    shapes: list[Shape]
    notes: str
    comments: list[Comment]


@dataclass(slots=True)
class Deck:
    width: float
    height: float
    slides: list[Slide]
    title: str


def _first(el: ET.Element | None, *names: str) -> ET.Element | None:
    """First child with one of these local names, in the order given (elements with no children are falsy)."""
    for n in names:
        c = child(el, n) if el is not None else None
        if c is not None:
            return c
    return None


def rid(el: ET.Element | None) -> str:
    """The relationship id (r:id) of an element that may also have a plain `id` attribute."""
    if el is None:
        return ""
    return next((v for k, v in el.attrib.items() if k.endswith("}id")), "")


def _pt(emu: str | None) -> float:
    return int(emu or 0) / EMU_PER_PT


def _xfrm(el: ET.Element | None) -> tuple[tuple[float, float, float, float], tuple[float, ...] | None, float] | None:
    """(x, y, w, h) in points, child offset/extent for groups, rotation in degrees; None without a frame."""
    x = child(el, "xfrm") if el is not None else None
    if x is None:
        return None
    off, ext = child(x, "off"), child(x, "ext")
    if off is None or ext is None:
        return None
    frame = (_pt(attr(off, "x")), _pt(attr(off, "y")), _pt(attr(ext, "cx")), _pt(attr(ext, "cy")))
    co, ce = child(x, "chOff"), child(x, "chExt")
    ch = (
        (_pt(attr(co, "x")), _pt(attr(co, "y")), _pt(attr(ce, "cx")), _pt(attr(ce, "cy")))
        if co is not None and ce is not None
        else None
    )
    return frame, ch, int(attr(x, "rot") or 0) / 60000


def _box(f: tuple[float, float, float, float]) -> Box:
    return (round(f[0], 2), round(f[1], 2), round(f[0] + f[2], 2), round(f[1] + f[3], 2))


def _identity(f: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    return f


def para_text(p: ET.Element) -> str:
    """A paragraph's text as shown: runs and fields in order, line breaks as newlines."""
    out: list[str] = []
    for el in p:
        name = local(el.tag)
        if name in ("r", "fld"):
            t = child(el, "t")
            out.append(t.text or "" if t is not None else "")
        elif name == "br":
            out.append("\n")
    return "".join(out)


def _text_body(body: ET.Element | None) -> tuple[list[str], list[int]]:
    paras: list[str] = []
    levels: list[int] = []
    for p in children(body, "p") if body is not None else []:
        text = para_text(p)
        if text.strip():
            ppr = child(p, "pPr")
            paras.append(text)
            levels.append(int(attr(ppr, "lvl") or 0) if ppr is not None else 0)
    return paras, levels


def _links(el: ET.Element, rels: dict[str, str]) -> list[str]:
    out: list[str] = []
    for h in el.iter():
        if local(h.tag) == "hlinkClick":
            target = rels.get(rid(h))
            if target and target not in out:
                out.append(target)
    return out


class _Reader:
    def __init__(self, pkg: Package) -> None:
        self.pkg = pkg

    def external_rels(self, part: str) -> dict[str, str]:
        """Relationship id -> external target (hyperlinks); Package.rel_ids skips external ones."""
        folder, name = part.rsplit("/", 1)
        root = self.pkg.read(f"{folder}/_rels/{name}.rels")
        return {
            attr(r, "Id") or "": attr(r, "Target") or ""
            for r in (root if root is not None else [])
            if attr(r, "TargetMode") == "External"
        }

    def placeholders(self, slide_part: str) -> dict[tuple[str, str], tuple[float, float, float, float]]:
        """Placeholder frames a slide inherits: ("idx", n) and ("type", t) from its layout, over its master's."""
        out: dict[tuple[str, str], tuple[float, float, float, float]] = {}
        layout = self.pkg.rels(slide_part).get("slideLayout")
        master = self.pkg.rels(layout).get("slideMaster") if layout else None
        for part in (master, layout):  # layout wins: written last
            root = self.pkg.read(part) if part else None
            if root is None:
                continue
            for sp in root.iter():
                if local(sp.tag) != "sp":
                    continue
                ph = next((e for e in sp.iter() if local(e.tag) == "ph"), None)
                frame = _xfrm(child(sp, "spPr"))
                if ph is None or frame is None:
                    continue
                kind = attr(ph, "type") or "body"
                out[("type", kind)] = frame[0]
                if part == layout and attr(ph, "idx"):
                    out[("idx", attr(ph, "idx") or "")] = frame[0]
        return out

    def chart(self, part: str) -> tuple[str, list[list[str]]]:
        """Chart title and its cached data: header [category label, series...], then one row per category."""
        root = self.pkg.read(part)
        if root is None:
            return "", []
        c = child(root, "chart")
        title_el = child(c, "title") if c is not None else None
        title = " ".join(t.text or "" for t in title_el.iter() if local(t.tag) == "t") if title_el is not None else ""
        names: list[str] = []
        cats: dict[int, str] = {}
        values: list[dict[int, str]] = []
        plot = child(c, "plotArea") if c is not None else None
        for kind in plot if plot is not None else []:
            for ser in children(kind, "ser"):
                tx = child(ser, "tx")
                name = next((v.text or "" for v in tx.iter() if local(v.tag) == "v"), "") if tx is not None else ""
                names.append(name or f"Series {len(names) + 1}")
                cat = _first(ser, "cat", "xVal")
                for idx, v in _points(cat):
                    cats.setdefault(idx, v)
                values.append(dict(_points(_first(ser, "val", "yVal"))))
        if not values:
            return title.strip(), []
        idxs = sorted(set(cats) | {i for vs in values for i in vs})
        rows = [["Category", *names]]
        rows += [[cats.get(i, str(i + 1)), *(vs.get(i, "") for vs in values)] for i in idxs]
        return title.strip(), rows

    def smartart(self, part: str) -> list[str]:
        root = self.pkg.read(part)
        out: list[str] = []
        for pt in root.iter() if root is not None else []:
            if local(pt.tag) != "pt" or attr(pt, "type") in _HIDDEN_PTS:
                continue
            body = child(pt, "t")
            if body is not None:
                out += [t for t in (para_text(p) for p in children(body, "p")) if t.strip()]
        return out

    def notes(self, slide_part: str) -> str:
        part = self.pkg.rels(slide_part).get("notesSlide")
        root = self.pkg.read(part) if part else None
        if root is None:
            return ""
        out: list[str] = []
        for sp in root.iter():
            if local(sp.tag) != "sp":
                continue
            ph = next((e for e in sp.iter() if local(e.tag) == "ph"), None)
            if ph is not None and (attr(ph, "type") or "body") == "body":
                out += _text_body(child(sp, "txBody"))[0]
        return "\n".join(out)

    def authors(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for kind in ("commentAuthors", "authors"):  # classic ids are numbers, modern ones GUIDs
            part = self.pkg.rels("ppt/presentation.xml").get(kind)
            root = self.pkg.read(part) if part else None
            for a in root if root is not None else []:
                out[attr(a, "id") or ""] = attr(a, "name") or ""
        return out

    def comments(self, slide_part: str, authors: dict[str, str]) -> list[Comment]:
        out: list[Comment] = []
        for target, kind in self.pkg.rel_ids(slide_part).values():
            if kind != "comments":
                continue
            root = self.pkg.read(target)
            for cm in root.iter() if root is not None else []:
                if local(cm.tag) not in ("cm", "reply"):
                    continue
                text_el = child(cm, "text")  # classic: plain text; modern: a text body
                body = child(cm, "txBody")
                text = text_el.text or "" if text_el is not None else "\n".join(_text_body(body)[0])
                if text.strip():
                    who = authors.get(attr(cm, "authorId") or "", "")
                    out.append(Comment(who, text.strip(), attr(cm, "dt") or attr(cm, "created") or ""))
        return out

    def shapes(
        self,
        tree: ET.Element,
        slide_part: str,
        ph: dict[tuple[str, str], tuple[float, float, float, float]],
        links: dict[str, str],
        tf: Transform = _identity,
    ) -> Iterator[Shape]:
        rels = self.pkg.rel_ids(slide_part)
        for el in tree:
            name = local(el.tag)
            if name == "AlternateContent":  # newer markup with a fallback: read the first choice
                choice = _first(el, "Choice", "Fallback")
                if choice is not None:
                    yield from self.shapes(choice, slide_part, ph, links, tf)
                continue
            nv = next((c for c in el if local(c.tag).startswith("nv")), None)
            cnv = child(nv, "cNvPr") if nv is not None else None
            sid, sname = (
                int(cnv.get("id") or 0) if cnv is not None else 0,
                attr(cnv, "name") or "" if cnv is not None else "",
            )
            alt = (attr(cnv, "descr") or attr(cnv, "title") or "").strip() if cnv is not None else ""
            if name == "grpSp":
                frame = _xfrm(child(el, "grpSpPr"))
                if frame is None or frame[1] is None:
                    yield from self.shapes(el, slide_part, ph, links, tf)
                    continue
                (gx, gy, gw, gh), (cx, cy, cw, chh), _ = frame[0], frame[1], frame[2]
                sx, sy = (gw / cw if cw else 1.0), (gh / chh if chh else 1.0)

                def inner(
                    f: tuple[float, float, float, float],
                    gx: float = gx,
                    gy: float = gy,
                    cx: float = cx,
                    cy: float = cy,
                    sx: float = sx,
                    sy: float = sy,
                    tf: Transform = tf,
                ) -> tuple[float, float, float, float]:
                    return tf((gx + (f[0] - cx) * sx, gy + (f[1] - cy) * sy, f[2] * sx, f[3] * sy))

                yield from self.shapes(el, slide_part, ph, links, inner)
            elif name == "sp":
                phel = next((e for e in nv.iter() if local(e.tag) == "ph"), None) if nv is not None else None
                ptype = (attr(phel, "type") or "body") if phel is not None else None
                if ptype in SKIP_PLACEHOLDERS:
                    continue
                frame = _xfrm(child(el, "spPr"))
                geo, rot = (frame[0], frame[2]) if frame else (None, 0.0)
                if geo is None and phel is not None:
                    # Layout by idx, then by exact type (ctrTitle), then the master's generic title / body frame.
                    generic = "title" if ptype in TITLE_TYPES else "body"
                    keys = [("idx", attr(phel, "idx") or ""), ("type", ptype or "body"), ("type", generic)]
                    geo = next((ph[k] for k in keys if k in ph), None)
                paras, levels = _text_body(child(el, "txBody"))
                if geo is None or not paras:
                    continue
                kind = "title" if ptype in TITLE_TYPES else "text"
                yield Shape(
                    sid, sname, kind, _box(tf(geo)), rot, paras, levels, placeholder=ptype, links=_links(el, links)
                )
            elif name == "graphicFrame":
                frame = _xfrm(el)
                if frame is None:
                    continue
                box = _box(tf(frame[0]))
                data = next((e for e in el.iter() if local(e.tag) == "graphicData"), None)
                if data is None:
                    continue
                tbl = next((e for e in data if local(e.tag) == "tbl"), None)
                if tbl is not None:
                    rows = [
                        [
                            ""
                            if attr(tc, "hMerge") == "1" or attr(tc, "vMerge") == "1"
                            else " ".join(_text_body(child(tc, "txBody"))[0])
                            for tc in children(tr, "tc")
                        ]
                        for tr in children(tbl, "tr")
                    ]
                    if any(c.strip() for r in rows for c in r):
                        yield Shape(sid, sname, "table", box, rows=rows, alt=alt, links=_links(el, links))
                    continue
                ref = next((e for e in data.iter() if local(e.tag) == "chart"), None)
                if ref is not None and rid(ref) in rels:
                    title, rows = self.chart(rels[rid(ref)][0])
                    if rows or title:
                        yield Shape(sid, sname, "chart", box, title=title, rows=rows, alt=alt)
                    continue
                dm = next((e for e in data.iter() if local(e.tag) == "relIds"), None)
                if dm is not None and attr(dm, "dm") in rels:
                    nodes = self.smartart(rels[attr(dm, "dm") or ""][0])
                    if nodes:
                        yield Shape(sid, sname, "smartart", box, paras=nodes, levels=[0] * len(nodes), alt=alt)
            elif name == "pic" and alt:
                frame = _xfrm(child(el, "spPr"))
                if frame is not None:
                    yield Shape(sid, sname, "picture", _box(tf(frame[0])), frame[2], alt=alt)


def _points(el: ET.Element | None) -> list[tuple[int, str]]:
    """Cached chart values: (index, text) of every c:pt under a series' category or value reference."""
    if el is None:
        return []
    return [
        (int(attr(pt, "idx") or 0), next((v.text or "" for v in pt if local(v.tag) == "v"), ""))
        for pt in el.iter()
        if local(pt.tag) == "pt"
    ]


def _sections(pres: ET.Element) -> dict[str, str]:
    """Slide id -> section name (PowerPoint 2010 sections, kept in an extension)."""
    out: dict[str, str] = {}
    for sec in pres.iter():
        if local(sec.tag) == "section":
            ids = child(sec, "sldIdLst")
            for s in children(ids, "sldId") if ids is not None else []:
                out[s.get("id", "")] = attr(sec, "name") or ""
    return out


def _bounded(frame: Box, rot: float) -> Box:
    """Axis-aligned bounds of a frame rotated about its centre."""
    if not rot % 180:
        return frame
    cx, cy = (frame[0] + frame[2]) / 2, (frame[1] + frame[3]) / 2
    w, h = frame[2] - frame[0], frame[3] - frame[1]
    a = math.radians(rot)
    bw, bh = abs(w * math.cos(a)) + abs(h * math.sin(a)), abs(w * math.sin(a)) + abs(h * math.cos(a))
    return (cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2)


def bounds(shape: Shape) -> Box:
    return _bounded(shape.box, shape.rot)


def read_deck(path: Path, max_slides: int) -> Deck:
    """Every slide in deck order (hidden ones included and flagged). Raises InvalidFile for damaged decks."""
    with open_package(path, NOUN, ".pptx") as pkg:
        main = pkg.main_part(MAIN_TYPES, "This file is named .pptx, but it isn't a PowerPoint presentation.")
        pres = pkg.read(main)
        if pres is None:
            raise InvalidFile("parse_failed", f"This {NOUN} is damaged (it has no presentation part).")
        size = child(pres, "sldSz")
        width, height = (_pt(attr(size, "cx")), _pt(attr(size, "cy"))) if size is not None else (720.0, 540.0)
        ids = child(pres, "sldIdLst")
        entries = list(children(ids, "sldId")) if ids is not None else []
        if len(entries) > max_slides:
            raise InvalidFile(
                "too_many_pages", f"This presentation has {len(entries)} slides; the limit is {max_slides}."
            )
        rels, sections = pkg.rel_ids(main), _sections(pres)
        reader = _Reader(pkg)
        authors = reader.authors()
        slides: list[Slide] = []
        for n, entry in enumerate(entries, start=1):
            target = rels.get(rid(entry))
            root = pkg.read(target[0]) if target else None
            if target is None or root is None:
                raise InvalidFile("parse_failed", f"This {NOUN} is damaged (slide {n} is missing).")
            part = target[0]
            csld = child(root, "cSld")
            tree = child(csld, "spTree") if csld is not None else None
            shapes = (
                list(reader.shapes(tree, part, reader.placeholders(part), reader.external_rels(part)))
                if tree is not None
                else []
            )
            title = next((" ".join(" ".join(s.paras).split()) for s in shapes if s.kind == "title"), "")
            slides.append(
                Slide(
                    index=n,
                    hidden=attr(root, "show") == "0",
                    section=sections.get(entry.get("id", ""), ""),
                    title=title[:200],
                    shapes=shapes,
                    notes=reader.notes(part),
                    comments=reader.comments(part, authors),
                )
            )
        core = pkg.read("docProps/core.xml")
        title_el = next((e for e in core.iter() if local(e.tag) == "title"), None) if core is not None else None
        return Deck(
            round(width, 2), round(height, 2), slides, (title_el.text or "").strip() if title_el is not None else ""
        )
