"""Format registry. Adding a format = one new handler module + one entry in HANDLERS (and its kind below).
ENABLED_FEATURES in config.json turns uploads of a format off by its name; unlisted formats stay on.

Tabular formats may also register a QueryTool: the answer engine then lets the model plan exact computations over
the whole file before answering (ADR-0006). The engine knows only this protocol, never the format.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel

from backend.core.config import get_settings
from backend.core.errors import InvalidFile
from backend.document_ir.models import ExtractLimits, ExtractResult, IRBlock
from backend.extraction.formats.audio.handler import AudioHandler
from backend.extraction.formats.audio.locate import label_audio, locate_audio
from backend.extraction.formats.csv.handler import CsvHandler
from backend.extraction.formats.csv.locate import label_csv, locate_csv
from backend.extraction.formats.csv.query import CSV_QUERIES
from backend.extraction.formats.docx.handler import DocxHandler
from backend.extraction.formats.docx.locate import label_docx, locate_docx
from backend.extraction.formats.image.handler import ImageHandler
from backend.extraction.formats.image.locate import label_image, locate_image
from backend.extraction.formats.json.handler import JSON, JSONL
from backend.extraction.formats.json.locate import label_json, locate_json
from backend.extraction.formats.json.query import JSON_QUERIES, JSONL_QUERIES
from backend.extraction.formats.pdf.handler import PdfHandler
from backend.extraction.formats.pdf.locate import label_pdf, locate_pdf
from backend.extraction.formats.pptx.handler import PptxHandler
from backend.extraction.formats.pptx.locate import label_pptx, locate_pptx
from backend.extraction.formats.pptx.query import PPTX_QUERIES
from backend.extraction.formats.text.handler import MARKDOWN, TXT
from backend.extraction.formats.text.locate import label_text, locate_text
from backend.extraction.formats.video.handler import VideoHandler
from backend.extraction.formats.video.locate import label_video, locate_video
from backend.extraction.formats.xlsx.handler import XlsxHandler
from backend.extraction.formats.xlsx.locate import label_xlsx, locate_xlsx
from backend.extraction.formats.xlsx.query import XLSX_QUERIES
from backend.extraction.formats.xml.handler import XmlHandler
from backend.extraction.formats.xml.locate import label_xml, locate_xml
from backend.extraction.formats.xml.query import XML_QUERIES


class FormatHandler(Protocol):
    name: str
    label: str  # shown to people: "PDF", "Markdown"
    extensions: tuple[str, ...]
    media_type: str  # served with the original file

    def sniff(self, head: bytes) -> bool:
        """Magic-byte check on the first bytes of the file."""
        ...

    def extract(self, path: Path, limits: ExtractLimits) -> ExtractResult:
        """Validate + extract. Runs inside the sandbox; raises InvalidFile for bad input."""
        ...

    def extent(self, page_count: int | None, meta: dict[str, Any]) -> str | None:
        """How big the document is, in its own unit: "15 pages", "1,240 lines"."""
        ...


class QueryTool(Protocol):
    """Exact computations over a structured file (brief §6.7). The model fills `plan_schema`; `run` executes it in
    the sandbox and returns evidence blocks whose locations are the cells it read."""

    plan_schema: type[BaseModel]
    plan_system: str

    def wanted(self, meta: dict[str, Any]) -> bool:
        """Whether this document has anything to compute over (a JSON file may hold no arrays of objects)."""
        ...

    def plan_prompt(self, meta: dict[str, Any], question: str, history: list[tuple[str, str]]) -> str:
        """Schema of the document (from extraction metadata, no file read) + the question, for the planning call."""
        ...

    def run(self, path: Path, plan: dict[str, Any], limits: ExtractLimits) -> list[IRBlock]:
        """Execute a validated plan over the original file. Runs inside the sandbox; picklable in and out."""
        ...


HANDLERS: tuple[FormatHandler, ...] = (
    PdfHandler(),
    TXT,
    MARKDOWN,
    DocxHandler(),
    CsvHandler(),
    XlsxHandler(),
    JSON,
    JSONL,
    XmlHandler(),
    PptxHandler(),
    ImageHandler(),
    VideoHandler(),  # before audio: both take .webm, and video claims only files with a picture
    AudioHandler(),
)
_QUERY_TOOLS: dict[str, QueryTool] = {
    "csv": CSV_QUERIES,
    "xlsx": XLSX_QUERIES,
    "json": JSON_QUERIES,
    "jsonl": JSONL_QUERIES,
    "xml": XML_QUERIES,
    "pptx": PPTX_QUERIES,
}


def enabled_handlers() -> tuple[FormatHandler, ...]:
    """Formats that may be uploaded now. Documents already stored keep working when their format is turned off."""
    flags = get_settings().enabled_features
    return tuple(h for h in HANDLERS if flags.get(h.name, True))


def unknown_features() -> list[str]:
    """ENABLED_FEATURES keys that name no format (a typo would otherwise be ignored silently)."""
    names = {h.name for h in HANDLERS}
    return sorted(k for k in get_settings().enabled_features if k not in names)


def supported() -> str:
    on = enabled_handlers()
    if not on:
        return "nothing: every format is turned off on this server"
    return on[0].label if len(on) == 1 else ", ".join(h.label for h in on[:-1]) + f" or {on[-1].label}"


def detect(filename: str, head: bytes) -> FormatHandler:
    """Extension and magic bytes must agree, and the format must be enabled. The parse test happens in extract()."""
    ext = Path(filename).suffix.lower()
    on = {h.name for h in enabled_handlers()}
    named = [h for h in HANDLERS if ext in h.extensions]  # .webm is video or audio: the contents decide
    if not named:
        msg = f"{ext or 'This file type'} is not supported yet. Upload {supported()}."
        raise InvalidFile("unsupported_format", msg)
    for h in named:
        if h.sniff(head):
            if h.name not in on:
                msg = f"{h.label} uploads are turned off on this server. Upload {supported()}."
                raise InvalidFile("format_disabled", msg)
            return h
    raise InvalidFile("type_mismatch", f"This file is named {ext}, but its contents aren't {named[0].label}.")


def upload_limit_mb(h: FormatHandler) -> int:
    """Largest upload of this format: MAX_UPLOAD_MB unless the format sets its own (video)."""
    own = getattr(h, "upload_limit_mb", None)
    return int(own()) if callable(own) else get_settings().max_upload_mb


def budget(h: FormatHandler) -> tuple[int, int]:
    """Sandbox (timeout s, memory MB) for reading a file of this format: OCR and speech recognition need more."""
    s = get_settings()
    if getattr(h, "uses_asr", False):
        return s.asr_timeout_s, max(s.parse_memory_mb, s.asr_memory_mb)
    if getattr(h, "uses_ocr", False):  # OCR runs ~5 s a page on CPU
        return s.ocr_timeout_s, max(s.parse_memory_mb, s.ocr_memory_mb)
    return s.parse_timeout_s, s.parse_memory_mb


def read_end(h: FormatHandler) -> float:
    """Where reading this format ends on the progress bar (reading starts at 0.1). Speech recognition is nearly all of
    an audio file's work, so it gets most of the bar; elsewhere indexing can take as long as reading."""
    return 0.8 if getattr(h, "uses_asr", False) else 0.4


def handler_for(name: str) -> FormatHandler:
    return next(h for h in HANDLERS if h.name == name)


def query_tool(name: str | None) -> QueryTool | None:
    return _QUERY_TOOLS.get(name or "")


# Keyed by SourceLocation.kind (several formats may share one kind, as TXT and Markdown do).
Locator = Callable[[str, int | None, dict[str, Any], int, int], BaseModel]
_LOCATORS: dict[str, Locator] = {
    "pdf": locate_pdf,
    "text": locate_text,
    "docx": locate_docx,
    "csv": locate_csv,
    "xlsx": locate_xlsx,
    "json": locate_json,
    "xml": locate_xml,
    "pptx": locate_pptx,
    "image": locate_image,
    "audio": locate_audio,
    "video": locate_video,
}
_LABELS: dict[str, Callable[[dict[str, Any]], str]] = {
    "pdf": label_pdf,
    "text": label_text,
    "docx": label_docx,
    "csv": label_csv,
    "xlsx": label_xlsx,
    "json": label_json,
    "xml": label_xml,
    "pptx": label_pptx,
    "image": label_image,
    "audio": label_audio,
    "video": label_video,
}


def locate(
    kind: str, content: str, page: int | None, format_metadata: dict[str, Any], start: int, end: int
) -> dict[str, Any]:
    """Char span inside a block -> precise source location, computed from the IR only."""
    return _LOCATORS[kind](content, page, format_metadata, start, end).model_dump()


def describe(location: dict[str, Any]) -> str:
    """Where a location is, in words a reader uses: "page 7", "lines 12–14"."""
    return _LABELS[location["kind"]](location)
