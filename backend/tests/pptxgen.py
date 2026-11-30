"""Minimal .pptx writer for tests and the eval seed: hand-written OOXML, no dependency.

Covers what the reader handles: title/body placeholders inheriting layout frames, text boxes, groups, rotation,
tables, charts with cached values, SmartArt data, pictures with alt text, notes, classic and modern comments,
sections, hidden slides, hyperlinks and footers. Valid enough for LibreOffice to render.
"""

import io
import json
import zipfile
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

EMU = 12700  # per point
P = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
)
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
CT = "application/vnd.openxmlformats-officedocument"
_DATE = (2026, 1, 1, 0, 0, 0)
PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cf"
    "c0f01f0005000201a5c1a2760000000049454e44ae426082"
)


def e(s: str) -> str:
    return escape(s, {'"': "&quot;"})


@dataclass
class Box:
    """A shape on a slide; x, y, w, h in points."""

    kind: str  # text | title | body | footer | table | chart | smartart | picture | group
    x: float = 0
    y: float = 0
    w: float = 0
    h: float = 0
    paras: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)  # table; chart: [["Category", s1...], [cat, v...], ...]
    title: str = ""  # chart title
    alt: str = ""
    rot: float = 0
    link: str = ""  # hyperlink on the first run
    children: list["Box"] = field(default_factory=list)  # group members (child space = group space)


@dataclass
class SlideSpec:
    shapes: list[Box] = field(default_factory=list)
    notes: str = ""
    comments: list[tuple[str, str]] = field(default_factory=list)  # classic: (author, text)
    modern: list[tuple[str, str]] = field(default_factory=list)  # modern threaded: (author, text)
    hidden: bool = False


def _off(b: Box) -> str:
    rot = f' rot="{int(b.rot * 60000)}"' if b.rot else ""
    return (
        f'<a:xfrm{rot}><a:off x="{int(b.x * EMU)}" y="{int(b.y * EMU)}"/>'
        f'<a:ext cx="{int(b.w * EMU)}" cy="{int(b.h * EMU)}"/></a:xfrm>'
    )


def _paras(paras: list[str], link_rid: str = "") -> str:
    out = []
    for i, text in enumerate(paras):
        runs = []
        for k, line in enumerate(text.split("\n")):
            if k:
                runs.append("<a:br/>")
            link = f'<a:hlinkClick r:id="{link_rid}"/>' if link_rid and i == 0 and k == 0 else ""
            runs.append(f'<a:r><a:rPr lang="en-US" sz="1800">{link}</a:rPr><a:t>{e(line)}</a:t></a:r>')
        out.append(f"<a:p>{''.join(runs)}</a:p>")
    return "".join(out) or "<a:p/>"


class _Slide:
    def __init__(self, n: int) -> None:
        self.n, self.rels, self.next_id = (
            n,
            [f'<Relationship Id="rId1" Type="{REL}/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'],
            2,
        )
        self.extra: dict[str, bytes] = {}
        self.types: list[str] = []

    def rel(self, kind: str, target: str, external: bool = False, full_type: str = "") -> str:
        rid = f"rId{len(self.rels) + 1}"
        mode = ' TargetMode="External"' if external else ""
        self.rels.append(
            f'<Relationship Id="{rid}" Type="{full_type or REL + "/" + kind}" Target="{e(target)}"{mode}/>'
        )
        return rid

    def sid(self) -> int:
        self.next_id += 1
        return self.next_id

    def shape(self, b: Box) -> str:
        sid = self.sid()
        nv = f'<p:cNvPr id="{sid}" name="{b.kind.title()} {sid}"' + (f' descr="{e(b.alt)}"' if b.alt else "") + "/>"
        if b.kind in ("title", "body", "footer"):
            ph = {"title": '<p:ph type="title"/>', "body": '<p:ph idx="1"/>', "footer": '<p:ph type="ftr" idx="11"/>'}[
                b.kind
            ]
            sppr = _off(b) if b.w else ""
            return (
                f"<p:sp><p:nvSpPr>{nv}<p:cNvSpPr/><p:nvPr>{ph}</p:nvPr></p:nvSpPr><p:spPr>{sppr}</p:spPr>"
                f"<p:txBody><a:bodyPr/><a:lstStyle/>{_paras(b.paras)}</p:txBody></p:sp>"
            )
        if b.kind == "text":
            rid = self.rel("hyperlink", b.link, external=True) if b.link else ""
            return (
                f'<p:sp><p:nvSpPr>{nv}<p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr>{_off(b)}'
                f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
                f'<p:txBody><a:bodyPr wrap="square"/><a:lstStyle/>{_paras(b.paras, rid)}</p:txBody></p:sp>'
            )
        if b.kind == "group":
            inner = "".join(self.shape(c) for c in b.children)
            g = f'<a:off x="{int(b.x * EMU)}" y="{int(b.y * EMU)}"/><a:ext cx="{int(b.w * EMU)}" cy="{int(b.h * EMU)}"/>'
            return (
                f"<p:grpSp><p:nvGrpSpPr>{nv}<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm>{g}"
                f'<a:chOff x="0" y="0"/><a:chExt cx="{int(b.w * EMU)}" cy="{int(b.h * EMU)}"/></a:xfrm></p:grpSpPr>'
                f"{inner}</p:grpSp>"
            )
        frame = f'<p:xfrm><a:off x="{int(b.x * EMU)}" y="{int(b.y * EMU)}"/><a:ext cx="{int(b.w * EMU)}" cy="{int(b.h * EMU)}"/></p:xfrm>'
        gnv = f"<p:nvGraphicFramePr>{nv}<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>"
        if b.kind == "table":
            cols = max(len(r) for r in b.rows)
            grid = "".join(f'<a:gridCol w="{int(b.w / cols * EMU)}"/>' for _ in range(cols))
            trs = "".join(
                f'<a:tr h="{int(b.h / len(b.rows) * EMU)}">'
                + "".join(
                    f"<a:tc><a:txBody><a:bodyPr/><a:lstStyle/>{_paras([c] if c else [])}</a:txBody><a:tcPr/></a:tc>"
                    for c in r
                )
                + "</a:tr>"
                for r in b.rows
            )
            return (
                f'<p:graphicFrame>{gnv}{frame}<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
                f"<a:tbl><a:tblPr/><a:tblGrid>{grid}</a:tblGrid>{trs}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>"
            )
        if b.kind == "chart":
            k = len([t for t in self.types if "chart" in t]) + 1
            name = f"chart{self.n}_{k}.xml"
            self.extra[f"ppt/charts/{name}"] = _chart(b)
            self.types.append(f'<Override PartName="/ppt/charts/{name}" ContentType="{CT}.drawingml.chart+xml"/>')
            rid = self.rel("chart", f"../charts/{name}")
            return (
                f'<p:graphicFrame>{gnv}{frame}<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
                f'<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" r:id="{rid}"/>'
                f"</a:graphicData></a:graphic></p:graphicFrame>"
            )
        if b.kind == "smartart":
            name = f"data{self.n}.xml"
            pts = "".join(
                f'<dgm:pt modelId="{i + 2}"><dgm:t><a:bodyPr/><a:p><a:r><a:t>{e(t)}</a:t></a:r></a:p></dgm:t></dgm:pt>'
                for i, t in enumerate(b.paras)
            )
            self.extra[f"ppt/diagrams/{name}"] = (
                f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><dgm:dataModel '
                f'xmlns:dgm="http://schemas.openxmlformats.org/drawingml/2006/diagram" {P}><dgm:ptLst>'
                f'<dgm:pt modelId="1" type="doc"><dgm:t><a:bodyPr/><a:p/></dgm:t></dgm:pt>{pts}'
                f'<dgm:pt modelId="99" type="parTrans"><dgm:t><a:bodyPr/><a:p><a:r><a:t>ignored</a:t></a:r></a:p></dgm:t></dgm:pt>'
                f"</dgm:ptLst><dgm:cxnLst/></dgm:dataModel>"
            ).encode()
            self.types.append(
                f'<Override PartName="/ppt/diagrams/{name}" ContentType="{CT}.drawingml.diagramData+xml"/>'
            )
            rid = self.rel("diagramData", f"../diagrams/{name}")
            return (
                f'<p:graphicFrame>{gnv}{frame}<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/diagram">'
                f'<dgm:relIds xmlns:dgm="http://schemas.openxmlformats.org/drawingml/2006/diagram" r:dm="{rid}" r:lo="" r:qs="" r:cs=""/>'
                f"</a:graphicData></a:graphic></p:graphicFrame>"
            )
        if b.kind == "picture":
            self.extra["ppt/media/image1.png"] = PNG_1PX
            rid = self.rel("image", "../media/image1.png")
            return (
                f'<p:pic><p:nvPicPr>{nv}<p:cNvPicPr/><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="{rid}"/>'
                f'<a:stretch><a:fillRect/></a:stretch></p:blipFill><p:spPr>{_off(b)}<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
            )
        raise ValueError(b.kind)


def _chart(b: Box) -> bytes:
    head, data = b.rows[0], b.rows[1:]
    cats = "".join(f'<c:pt idx="{i}"><c:v>{e(r[0])}</c:v></c:pt>' for i, r in enumerate(data))
    sers = ""
    for k, name in enumerate(head[1:], start=1):
        vals = "".join(f'<c:pt idx="{i}"><c:v>{e(r[k])}</c:v></c:pt>' for i, r in enumerate(data) if r[k] != "")
        sers += (
            f'<c:ser><c:idx val="{k - 1}"/><c:order val="{k - 1}"/><c:tx><c:strRef><c:f>Sheet1!${chr(65 + k)}$1</c:f>'
            f'<c:strCache><c:ptCount val="1"/><c:pt idx="0"><c:v>{e(name)}</c:v></c:pt></c:strCache></c:strRef></c:tx>'
            f'<c:cat><c:strRef><c:f>Sheet1!$A$2:$A${len(data) + 1}</c:f><c:strCache><c:ptCount val="{len(data)}"/>{cats}</c:strCache></c:strRef></c:cat>'
            f"<c:val><c:numRef><c:f>Sheet1!${chr(65 + k)}$2:${chr(65 + k)}${len(data) + 1}</c:f><c:numCache><c:formatCode>General</c:formatCode>"
            f'<c:ptCount val="{len(data)}"/>{vals}</c:numCache></c:numRef></c:val></c:ser>'
        )
    title = (
        f'<c:title><c:tx><c:rich><a:bodyPr/><a:p><a:r><a:t>{e(b.title)}</a:t></a:r></a:p></c:rich></c:tx><c:overlay val="0"/></c:title>'
        if b.title
        else ""
    )
    return (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><c:chartSpace '
        f'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" {P}><c:chart>{title}<c:autoTitleDeleted val="{0 if b.title else 1}"/>'
        f'<c:plotArea><c:layout/><c:barChart><c:barDir val="col"/><c:grouping val="clustered"/>{sers}'
        f'<c:axId val="1"/><c:axId val="2"/></c:barChart><c:catAx><c:axId val="1"/><c:scaling><c:orientation val="minMax"/></c:scaling>'
        f'<c:delete val="0"/><c:axPos val="b"/><c:crossAx val="2"/></c:catAx><c:valAx><c:axId val="2"/><c:scaling><c:orientation val="minMax"/></c:scaling>'
        f'<c:delete val="0"/><c:axPos val="l"/><c:crossAx val="1"/></c:valAx></c:plotArea><c:plotVisOnly val="1"/></c:chart></c:chartSpace>'
    ).encode()


_THEME = (
    f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><a:theme {P} name="T"><a:themeElements>'
    '<a:clrScheme name="C"><a:dk1><a:srgbClr val="000000"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
    '<a:dk2><a:srgbClr val="1F497D"/></a:dk2><a:lt2><a:srgbClr val="EEECE1"/></a:lt2><a:accent1><a:srgbClr val="4F81BD"/></a:accent1>'
    '<a:accent2><a:srgbClr val="C0504D"/></a:accent2><a:accent3><a:srgbClr val="9BBB59"/></a:accent3><a:accent4><a:srgbClr val="8064A2"/></a:accent4>'
    '<a:accent5><a:srgbClr val="4BACC6"/></a:accent5><a:accent6><a:srgbClr val="F79646"/></a:accent6><a:hlink><a:srgbClr val="0000FF"/></a:hlink>'
    '<a:folHlink><a:srgbClr val="800080"/></a:folHlink></a:clrScheme><a:fontScheme name="F"><a:majorFont><a:latin typeface="Arial"/>'
    '<a:ea typeface=""/><a:cs typeface=""/></a:majorFont><a:minorFont><a:latin typeface="Arial"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont></a:fontScheme>'
    '<a:fmtScheme name="S"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst><a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
    '<a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
    "<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>"
    '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>'
)


def _placeholders(w: float, h: float) -> str:
    title = Box("title", 0.05 * w, 0.04 * h, 0.9 * w, 0.16 * h)
    body = Box("body", 0.05 * w, 0.24 * h, 0.9 * w, 0.66 * h)
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr/><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
        f"<p:spPr>{_off(title)}</p:spPr><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>"
        f'<p:sp><p:nvSpPr><p:cNvPr id="3" name="Body"/><p:cNvSpPr/><p:nvPr><p:ph idx="1"/></p:nvPr></p:nvSpPr>'
        f"<p:spPr>{_off(body)}</p:spPr><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>"
    )


def make_pptx(
    slides: list[SlideSpec],
    width: float = 960,
    height: float = 540,
    sections: list[tuple[str, list[int]]] | None = None,
    title: str = "",
) -> bytes:
    """A deck of `slides` (sections: (name, 1-based slide numbers))."""
    files: dict[str, bytes] = {}
    types = [
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>',
        f'<Override PartName="/ppt/presentation.xml" ContentType="{CT}.presentationml.presentation.main+xml"/>',
        f'<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="{CT}.presentationml.slideMaster+xml"/>',
        f'<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="{CT}.presentationml.slideLayout+xml"/>',
        f'<Override PartName="/ppt/theme/theme1.xml" ContentType="{CT}.theme+xml"/>',
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>',
    ]
    pres_rels = [
        f'<Relationship Id="rId1" Type="{REL}/slideMaster" Target="slideMasters/slideMaster1.xml"/>',
        f'<Relationship Id="rId2" Type="{REL}/theme" Target="theme/theme1.xml"/>',
    ]
    authors: dict[str, int] = {}
    modern_authors: dict[str, int] = {}
    sld_ids = []
    for n, spec in enumerate(slides, start=1):
        s = _Slide(n)
        tree = "".join(s.shape(b) for b in spec.shapes)
        show = ' show="0"' if spec.hidden else ""
        files[f"ppt/slides/slide{n}.xml"] = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sld {P}{show}><p:cSld><p:spTree>'
            f'<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{tree}'
            f"</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>"
        ).encode()
        types.append(f'<Override PartName="/ppt/slides/slide{n}.xml" ContentType="{CT}.presentationml.slide+xml"/>')
        if spec.notes:
            s.rel("notesSlide", f"../notesSlides/notesSlide{n}.xml")
            body = _paras(spec.notes.split("\n"))
            files[f"ppt/notesSlides/notesSlide{n}.xml"] = (
                f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:notes {P}><p:cSld><p:spTree>'
                f'<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
                f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image"/><p:cNvSpPr/><p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>'
                f'<p:sp><p:nvSpPr><p:cNvPr id="3" name="Notes"/><p:cNvSpPr/><p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
                f"<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/>{body}</p:txBody></p:sp>"
                f'<p:sp><p:nvSpPr><p:cNvPr id="4" name="Num"/><p:cNvSpPr/><p:nvPr><p:ph type="sldNum" idx="5"/></p:nvPr></p:nvSpPr>'
                f"<p:spPr/><p:txBody><a:bodyPr/><a:p><a:r><a:t>{n}</a:t></a:r></a:p></p:txBody></p:sp>"
                f"</p:spTree></p:cSld></p:notes>"
            ).encode()
            types.append(
                f'<Override PartName="/ppt/notesSlides/notesSlide{n}.xml" ContentType="{CT}.presentationml.notesSlide+xml"/>'
            )
        if spec.comments:
            s.rel("comments", f"../comments/comment{n}.xml")
            cms = "".join(
                f'<p:cm authorId="{authors.setdefault(a, len(authors))}" dt="2026-10-0{k + 1}T09:00:00.000" idx="{k + 1}">'
                f'<p:pos x="10" y="10"/><p:text>{e(t)}</p:text></p:cm>'
                for k, (a, t) in enumerate(spec.comments)
            )
            files[f"ppt/comments/comment{n}.xml"] = (
                f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:cmLst {P}>{cms}</p:cmLst>'
            ).encode()
            types.append(
                f'<Override PartName="/ppt/comments/comment{n}.xml" ContentType="{CT}.presentationml.comments+xml"/>'
            )
        if spec.modern:
            s.rel(
                "comments",
                f"../comments/modernComment_{n}.xml",
                full_type="http://schemas.microsoft.com/office/2018/10/relationships/comments",
            )
            cms = "".join(
                f'<p188:cm id="{{00000000-0000-0000-0000-00000000000{k}}}" '
                f'authorId="{{A{modern_authors.setdefault(a, len(modern_authors))}}}" created="2026-11-0{k + 1}T10:00:00.000">'
                f"<p188:txBody><a:bodyPr/><a:p><a:r><a:t>{e(t)}</a:t></a:r></a:p></p188:txBody></p188:cm>"
                for k, (a, t) in enumerate(spec.modern)
            )
            files[f"ppt/comments/modernComment_{n}.xml"] = (
                f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p188:cmLst {P} '
                f'xmlns:p188="http://schemas.microsoft.com/office/powerpoint/2018/8/main">{cms}</p188:cmLst>'
            ).encode()
            types.append(
                f'<Override PartName="/ppt/comments/modernComment_{n}.xml" ContentType="application/vnd.ms-powerpoint.comments+xml"/>'
            )
        files[f"ppt/slides/_rels/slide{n}.xml.rels"] = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{''.join(s.rels)}</Relationships>"
        ).encode()
        files.update(s.extra)
        types += s.types
        rid = f"rId{len(pres_rels) + 1}"
        pres_rels.append(f'<Relationship Id="{rid}" Type="{REL}/slide" Target="slides/slide{n}.xml"/>')
        sld_ids.append(f'<p:sldId id="{255 + n}" r:id="{rid}"/>')
    if authors:
        rid = f"rId{len(pres_rels) + 1}"
        pres_rels.append(f'<Relationship Id="{rid}" Type="{REL}/commentAuthors" Target="commentAuthors.xml"/>')
        lst = "".join(
            f'<p:cmAuthor id="{i}" name="{e(a)}" initials="X" lastIdx="1" clrIdx="{i}"/>' for a, i in authors.items()
        )
        files["ppt/commentAuthors.xml"] = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:cmAuthorLst {P}>{lst}</p:cmAuthorLst>'.encode()
        )
        types.append(
            f'<Override PartName="/ppt/commentAuthors.xml" ContentType="{CT}.presentationml.commentAuthors+xml"/>'
        )
    if modern_authors:
        rid = f"rId{len(pres_rels) + 1}"
        pres_rels.append(
            f'<Relationship Id="{rid}" Type="http://schemas.microsoft.com/office/2018/10/relationships/authors" Target="authors.xml"/>'
        )
        lst = "".join(
            f'<p188:author id="{{A{i}}}" name="{e(a)}" initials="X" userId="{e(a)}" providerId="None"/>'
            for a, i in modern_authors.items()
        )
        files["ppt/authors.xml"] = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p188:authorLst {P} '
            f'xmlns:p188="http://schemas.microsoft.com/office/powerpoint/2018/8/main">{lst}</p188:authorLst>'
        ).encode()
        types.append('<Override PartName="/ppt/authors.xml" ContentType="application/vnd.ms-powerpoint.authors+xml"/>')
    ext = ""
    if sections:
        secs = "".join(
            f'<p14:section name="{e(name)}" id="{{0000000{i}-0000-0000-0000-000000000000}}"><p14:sldIdLst>'
            + "".join(f'<p14:sldId id="{255 + k}"/>' for k in nums)
            + "</p14:sldIdLst></p14:section>"
            for i, (name, nums) in enumerate(sections)
        )
        ext = (
            '<p:extLst><p:ext uri="{521415D9-36F7-43E2-AB2F-B90AF26B5E84}">'
            f'<p14:sectionLst xmlns:p14="http://schemas.microsoft.com/office/powerpoint/2010/main">{secs}</p14:sectionLst></p:ext></p:extLst>'
        )
    files["ppt/presentation.xml"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:presentation {P}>'
        f'<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst>{"".join(sld_ids)}</p:sldIdLst>'
        f'<p:sldSz cx="{int(width * EMU)}" cy="{int(height * EMU)}"/><p:notesSz cx="6858000" cy="9144000"/>{ext}</p:presentation>'
    ).encode()
    files["ppt/_rels/presentation.xml.rels"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{''.join(pres_rels)}</Relationships>"
    ).encode()
    ph = _placeholders(width, height)
    files["ppt/slideMasters/slideMaster1.xml"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sldMaster {P}><p:cSld><p:spTree>'
        f'<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{ph}</p:spTree></p:cSld>'
        f'<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" '
        f'accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        f'<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>'
    ).encode()
    files["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{REL}/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
        f'<Relationship Id="rId2" Type="{REL}/theme" Target="../theme/theme1.xml"/></Relationships>'
    ).encode()
    files["ppt/slideLayouts/slideLayout1.xml"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sldLayout {P} type="obj"><p:cSld name="Title and Content"><p:spTree>'
        f'<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{ph}</p:spTree></p:cSld>'
        f"<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"
    ).encode()
    files["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{REL}/slideMaster" Target="../slideMasters/slideMaster1.xml"/></Relationships>'
    ).encode()
    files["ppt/theme/theme1.xml"] = _THEME.encode()
    files["docProps/core.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties '
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        f'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{e(title)}</dc:title></cp:coreProperties>'
    ).encode()
    files["_rels/.rels"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{REL}/officeDocument" Target="ppt/presentation.xml"/>'
        f'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        f"</Relationships>"
    ).encode()
    files["[Content_Types].xml"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        f"{''.join(types)}</Types>"
    ).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ["[Content_Types].xml", *sorted(k for k in files if k != "[Content_Types].xml")]:
            z.writestr(zipfile.ZipInfo(name, _DATE), files[name])
    return buf.getvalue()


def sample_deck() -> bytes:
    """A small fictional deck exercising every reader feature (used by tests and the API smoke)."""
    return make_pptx(
        [
            SlideSpec(
                [Box("title", paras=["Harbor Lights Annual Review"]), Box("body", paras=["Fiscal year 2026"])],
                notes="Welcome everyone and thank the volunteers.",
            ),
            SlideSpec(
                [
                    Box("title", paras=["Volunteer program"]),
                    Box(
                        "text",
                        60,
                        140,
                        400,
                        120,
                        paras=["Volunteers logged 12,480 hours", "Retention rose to 84%"],
                        link="https://example.org/volunteers",
                    ),
                    Box(
                        "group",
                        520,
                        140,
                        380,
                        120,
                        children=[
                            Box("text", 0, 0, 180, 60, paras=["Coastal cleanups: 41"]),
                            Box("text", 200, 0, 180, 60, paras=["Schools visited: 17"]),
                        ],
                    ),
                    Box("footer", 40, 500, 300, 30, paras=["Harbor Lights — internal"]),
                ],
                comments=[("Mara Quint", "Check the hours figure against the volunteer log.")],
            ),
            SlideSpec(
                [
                    Box("title", paras=["Donations by region"]),
                    Box(
                        "table",
                        60,
                        140,
                        600,
                        200,
                        rows=[
                            ["Region", "Donors", "Amount"],
                            ["North", "320", "$41,200"],
                            ["South", "275", "$38,950"],
                            ["Bay", "410", "$52,300"],
                        ],
                    ),
                    Box("footer", 40, 500, 300, 30, paras=["Harbor Lights — internal"]),
                ],
                modern=[("Ilse Varga", "Bay region includes the gala.")],
            ),
            SlideSpec(
                [
                    Box("title", paras=["Meals served"]),
                    Box(
                        "chart",
                        60,
                        140,
                        600,
                        340,
                        title="Meals served per quarter",
                        rows=[
                            ["Category", "2025", "2026"],
                            ["Q1", "1800", "2100"],
                            ["Q2", "1950", "2300"],
                            ["Q3", "2050", "2600"],
                            ["Q4", "2400", "2950"],
                        ],
                    ),
                ],
                notes="Q4 includes the winter shelter week.",
            ),
            SlideSpec(
                [
                    Box("title", paras=["How a request flows"]),
                    Box("smartart", 60, 140, 800, 200, paras=["Intake call", "Needs review", "Volunteer match"]),
                    Box("picture", 700, 380, 200, 120, alt="Photo of the new harbor food pantry"),
                    Box("text", 60, 380, 200, 60, paras=["Rotated stamp"], rot=20),
                ]
            ),
            SlideSpec(
                [Box("title", paras=["Board appendix"]), Box("body", paras=["Reserve fund covers 14 months"])],
                hidden=True,
            ),
        ],
        sections=[("Opening", [1, 2]), ("Results", [3, 4, 5]), ("Appendix", [6])],
        title="Harbor Lights Annual Review",
    )


def eval_deck() -> bytes:
    """The M9 eval seed: a fictional ferry operator's review deck (eval/datasets/kittiwake_pptx_synthetic.jsonl)."""
    return make_pptx(
        [
            SlideSpec(
                [
                    Box("title", paras=["Kittiwake Ferries 2026 Operations Review"]),
                    Box("body", paras=["Prepared by the Operations Office"]),
                ],
                notes="Mention that the Skerry route reopened in March.",
            ),
            SlideSpec(
                [
                    Box("title", paras=["Fleet"]),
                    Box("text", 60, 140, 420, 120, paras=["Five vessels in service", "Average vessel age: 14 years"]),
                    Box(
                        "group",
                        520,
                        140,
                        400,
                        120,
                        children=[
                            Box("text", 0, 0, 190, 60, paras=["MV Puffin: 220 seats"]),
                            Box("text", 210, 0, 190, 60, paras=["MV Gannet: 180 seats"]),
                        ],
                    ),
                ]
            ),
            SlideSpec(
                [
                    Box("title", paras=["Passengers by route"]),
                    Box(
                        "table",
                        60,
                        140,
                        720,
                        250,
                        rows=[
                            ["Route", "Passengers", "On-time %"],
                            ["Harbour–Skerry", "48,200", "91%"],
                            ["Harbour–Lunna", "36,750", "88%"],
                            ["Lunna–Fetlar", "12,400", "95%"],
                            ["Skerry–Out Isles", "9,850", "79%"],
                        ],
                    ),
                ],
                comments=[("Rhona Tait", "On-time figure for Out Isles excludes storm days.")],
            ),
            SlideSpec(
                [
                    Box("title", paras=["Fuel"]),
                    Box(
                        "chart",
                        60,
                        140,
                        720,
                        360,
                        title="Monthly fuel use (tonnes)",
                        rows=[
                            ["Category", "2025", "2026"],
                            ["Jan", "410", "395"],
                            ["Feb", "380", "362"],
                            ["Mar", "420", "401"],
                            ["Apr", "455", "430"],
                            ["May", "470", "444"],
                            ["Jun", "500", "468"],
                        ],
                    ),
                ],
                notes="Fuel savings come from the new hull coating.",
            ),
            SlideSpec(
                [
                    Box("title", paras=["Booking flow"]),
                    Box("smartart", 60, 140, 800, 180, paras=["Online booking", "Ticket scan", "Boarding"]),
                    Box("picture", 640, 360, 260, 140, alt="Photo of MV Puffin at Lunna pier"),
                ]
            ),
            SlideSpec(
                [
                    Box("title", paras=["Safety"]),
                    Box("body", paras=["Zero reportable incidents in 2026", "Lifejacket drills held monthly"]),
                ],
                modern=[("Ewan Brough", "Add the drill attendance rate next year.")],
            ),
            SlideSpec(
                [
                    Box("title", paras=["Confidential: fare review"]),
                    Box("body", paras=["Proposed adult fare rises to £7.40"]),
                ],
                hidden=True,
            ),
            SlideSpec(
                [
                    Box("title", paras=["Next steps"]),
                    Box(
                        "body", paras=["Order a sixth vessel by 2028", "Trial contactless ticketing on the Lunna route"]
                    ),
                ]
            ),
        ],
        sections=[("Overview", [1, 2]), ("Performance", [3, 4, 5, 6]), ("Board only", [7]), ("Plan", [8])],
        title="Kittiwake Ferries 2026 Operations Review",
    )


def main() -> None:
    """Write the viewer fixtures: the backend's deck.json of the sample deck (no render), for viewers/pptx tests."""
    import gzip
    import os
    import tempfile
    from pathlib import Path

    os.environ["SOFFICE_PATH"] = "/nonexistent/soffice"  # fixtures must not depend on LibreOffice being installed
    from backend.document_ir.models import ExtractLimits
    from backend.extraction.formats.pptx.extractor import DECK_RENDITION, extract_pptx

    root = Path(__file__).resolve().parents[2]
    out = root / "frontend" / "web" / "src" / "viewers" / "pptx" / "fixtures"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "deck.pptx"
        path.write_bytes(sample_deck())
        result = extract_pptx(path, ExtractLimits(max_pages=500, max_chars=2_000_000))
    (out / "deck.json").write_bytes(gzip.decompress(result.renditions[DECK_RENDITION]))
    blocks = [
        {"block_id": b.block_id, "content": b.content, "location": b.source_location.model_dump()}
        for b in result.blocks
    ]
    (out / "blocks.json").write_text(json.dumps(blocks, ensure_ascii=False, indent=1) + "\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
