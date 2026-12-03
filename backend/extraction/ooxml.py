"""Safe reading of OOXML packages (.docx, .xlsx; later .pptx). Shared by the format modules, format-free itself.

Uploaded files are untrusted: each part is size- and ratio-capped before it is read, DTDs and entity declarations
are refused (OOXML never has one), and nothing is extracted to disk. Password-protected Office files are OLE
compound files, not ZIP packages: they are refused with a clear message. Pure functions: runs inside the sandbox.
"""

import posixpath
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

from backend.core.errors import InvalidFile
from backend.moderation.samples import MAX_BYTES, from_bytes

MAX_PART_BYTES = 64 * 1024 * 1024  # uncompressed size of one XML part we read
MAX_RATIO = 200  # uncompressed / compressed, above 1 MB: a decompression bomb, not a document
CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # password-protected OOXML files (and legacy .doc/.xls)


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def attr(el: ET.Element, name: str) -> str | None:
    """Attribute by local name: transitional and strict OOXML use different namespaces."""
    for k, v in el.attrib.items():
        if k == name or k.endswith("}" + name):
            return v
    return None


def child(el: ET.Element, name: str) -> ET.Element | None:
    return next((c for c in el if local(c.tag) == name), None)


def children(el: ET.Element, name: str) -> Iterator[ET.Element]:
    return (c for c in el if local(c.tag) == name)


class Package:
    """An opened OOXML package. `noun` names the file in messages: "Word file", "Excel file"."""

    def __init__(self, zf: zipfile.ZipFile, noun: str) -> None:
        self.zf, self.noun = zf, noun

    def has(self, name: str) -> bool:
        try:
            self.zf.getinfo(name)
        except KeyError:
            return False
        return True

    def raw(self, name: str) -> bytes | None:
        """Checked bytes of one XML part (size, ratio, no DTD), or None when the package doesn't have it."""
        try:
            info = self.zf.getinfo(name)
        except KeyError:
            return None
        big = f"Part of this {self.noun} is too large to read ({info.file_size // (1024 * 1024):,} MB unpacked)."
        if info.file_size > MAX_PART_BYTES:
            raise InvalidFile("too_large", big)
        if info.file_size > 1024 * 1024 and info.file_size > MAX_RATIO * max(1, info.compress_size):
            raise InvalidFile(
                "unsafe_file", f"This {self.noun} unpacks to far more data than it holds; it was not opened."
            )
        with self.zf.open(info) as f:
            data = f.read(MAX_PART_BYTES + 1)
        if len(data) > MAX_PART_BYTES:  # the header lied about the size
            raise InvalidFile("too_large", big)
        if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
            raise InvalidFile(
                "unsafe_file", f"This {self.noun} has XML declarations Office never writes; it was not opened."
            )
        return data

    def read(self, name: str) -> ET.Element | None:
        """Parsed XML of one part, or None when the package doesn't have it."""
        data = self.raw(name)
        if data is None:
            return None
        try:
            return ET.fromstring(data)  # noqa: S314 - DTDs refused by raw(); expat >= 2.4.1 also caps entity expansion
        except ET.ParseError:
            raise InvalidFile("parse_failed", f"This {self.noun} is damaged (its XML can't be read).") from None

    def rels(self, part: str) -> dict[str, str]:
        """Relationship type suffix ("styles", "worksheet") -> target part path, the first of each type."""
        out: dict[str, str] = {}
        for target, kind in self.rel_ids(part).values():
            out.setdefault(kind, target)
        return out

    def rel_ids(self, part: str) -> dict[str, tuple[str, str]]:
        """Relationship id ("rId3") -> (target part path, type suffix), internal relationships of `part` ("" = the
        package) in file order."""
        p = PurePosixPath(part)
        root = self.read(str(p.parent / "_rels" / f"{p.name}.rels") if part else "_rels/.rels")
        out: dict[str, tuple[str, str]] = {}
        for i, r in enumerate(root if root is not None else []):
            target, kind = attr(r, "Target"), (attr(r, "Type") or "").rsplit("/", 1)[-1]
            if not target or attr(r, "TargetMode") == "External":
                continue
            path = target.lstrip("/") if target.startswith("/") else str(p.parent / target) if part else target
            out[attr(r, "Id") or f"#{i}"] = (posixpath.normpath(path), kind)  # "../charts/x.xml" resolved
        return out

    def content_type(self, part: str) -> str | None:
        types = self.read("[Content_Types].xml")
        if types is None:
            return None
        return next((attr(o, "ContentType") for o in types if attr(o, "PartName") == f"/{part}"), None)

    def main_part(self, expected: tuple[str, ...], mismatch: str) -> str:
        """The package's main part, checked against the expected content types (`mismatch` says what's wrong)."""
        main = self.rels("").get("officeDocument", "")
        if not main or self.content_type(main) not in expected:
            raise InvalidFile("type_mismatch", mismatch)
        return main


@contextmanager
def open_package(path: Path, noun: str, ext: str) -> Iterator[Package]:
    """Open an upload as a package, refusing password-protected and broken files (noun "Word file", ext ".docx")."""
    with path.open("rb") as f:
        if f.read(8) == CFB_MAGIC:
            raise InvalidFile(
                "encrypted",
                f"This {noun} is password-protected or saved in an older format. Remove the password or save it as "
                f"{ext}, then upload it.",
            )
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise InvalidFile("parse_failed", f"This {noun} is damaged (it isn't a valid {ext} package).") from None
    with zf:
        yield Package(zf, noun)


def media_pictures(path: Path) -> list[bytes]:
    """Screening samples of the raster pictures in a package's media folders (word/, ppt/, xl/media/). Entries over
    the size or ratio cap are skipped, never decoded."""
    out: list[bytes] = []
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            if "/media/" not in info.filename or info.is_dir() or info.file_size > MAX_BYTES:
                continue
            if info.file_size > 1024 * 1024 and info.file_size > MAX_RATIO * max(1, info.compress_size):
                continue
            with zf.open(info) as f:
                data = f.read(MAX_BYTES + 1)
            if picture := from_bytes(data):
                out.append(picture)
    return out
