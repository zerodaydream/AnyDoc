"""Format-independent Document IR. Locations are produced by extractors, never by the LLM."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

# PDF user-space rect: [x0, y0, x1, y1], origin bottom-left, unrotated (what pdf.js
# viewport.convertToViewportRectangle expects).
Rect = list[float]


class PdfRegion(BaseModel):
    page: int  # 1-based
    rects: list[Rect]


class PdfLocation(BaseModel):
    kind: Literal["pdf"] = "pdf"
    regions: list[PdfRegion]
    char_start: int | None = None  # offsets into the block content
    char_end: int | None = None


class TextRegion(BaseModel):
    # Code-point offsets into the decoded, newline-normalised file text (see formats/text/decode.py).
    char_start: int
    char_end: int
    line_start: int  # 1-based, inclusive
    line_end: int


class TextLocation(BaseModel):
    kind: Literal["text"] = "text"
    regions: list[TextRegion]


class DocxRegion(BaseModel):
    # `para`: 0-based index of the w:p among all paragraphs the viewer renders, in document order (body,
    # table cells, content controls; see formats/docx/extractor.py). Offsets are code points into its text.
    para: int
    char_start: int
    char_end: int


class DocxLocation(BaseModel):
    kind: Literal["docx"] = "docx"
    regions: list[DocxRegion]
    # For people: 1-based numbers of the non-empty body paragraphs, or the table and its rows.
    paragraph_start: int | None = None
    paragraph_end: int | None = None
    table: int | None = None
    row_start: int | None = None
    row_end: int | None = None


class CellRegion(BaseModel):
    # A rectangle of cells. Rows are 1-based as the file shows them (CSV records, spreadsheet rows; header, title
    # lines and blank rows count), columns 0-based and inclusive. See extraction/tabular/table.py.
    row_start: int
    row_end: int
    col_start: int
    col_end: int


class CsvLocation(BaseModel):
    kind: Literal["csv"] = "csv"
    regions: list[CellRegion]
    rows: int  # distinct rows covered (a computed result can cover rows far apart)
    columns: list[str] = []  # names of the columns covered; empty = whole rows
    truncated: bool = False  # more cells were read than the regions list (capped for size)


class XlsxLocation(BaseModel):
    # Cells of one worksheet. Rows and columns as the spreadsheet numbers them (row 1-based, column 0 = A).
    kind: Literal["xlsx"] = "xlsx"
    sheet: int  # 0-based position among the workbook's worksheets (hidden ones included, chart sheets not)
    sheet_name: str
    regions: list[CellRegion]
    rows: int
    columns: list[str] = []
    truncated: bool = False


class JsonRegion(BaseModel):
    # One value of a JSON / JSON Lines file, or a run of array elements. Offsets are code points into the decoded,
    # newline-normalised text (decoded as TXT is), lines 1-based inclusive. `path` is a JSONPath (RFC 9535):
    # normalised for one value ("$.orders[3].total"), a slice for a run ("$.orders[3:51]").
    path: str
    char_start: int
    char_end: int
    line_start: int
    line_end: int
    keys: list[str] = []  # a run of objects: only these members of each element; empty = whole elements


class JsonLocation(BaseModel):
    kind: Literal["json"] = "json"
    regions: list[JsonRegion]
    nodes: int  # values covered (elements x keys for runs)
    truncated: bool = False


class XmlRegion(BaseModel):
    # One element, attribute or text of an XML file, or a run of same-name sibling elements. Offsets and lines as in
    # JsonRegion. `path` is an XPath for people: "/shop/orders/order[3]/@id", a run
    # "/shop/orders/order[position()>=3 and position()<=51]".
    path: str
    char_start: int
    char_end: int
    line_start: int
    line_end: int
    keys: list[str] = []  # a run of elements: only these children / attributes ("@id") of each; empty = whole


class XmlLocation(BaseModel):
    kind: Literal["xml"] = "xml"
    regions: list[XmlRegion]
    nodes: int  # nodes covered (elements x keys for runs)
    truncated: bool = False


class PptxRegion(BaseModel):
    # One slide's shape, or text in its notes / a comment, or cells of a slide table or chart. Rects are slide points,
    # origin top-left, y down (EMU / 12,700); the viewer only scales them (ADR-0012).
    slide: int  # 1-based position in the deck, hidden slides included
    part: Literal["slide", "notes", "comment", "chart"] = "slide"
    shape: int | None = None  # the shape's id on its slide (cNvPr id)
    shape_name: str = ""
    box: Rect | None = None  # the shape's frame
    rects: list[Rect] = []  # the cited text's word boxes on the render; empty = highlight `box`
    char_start: int | None = None  # notes / comment: code points into that text
    char_end: int | None = None
    cells: list[CellRegion] = []  # table or chart: rows/columns cited (1-based rows, 0-based columns)
    comment: int | None = None  # 0-based index among the slide's comments


class PptxLocation(BaseModel):
    kind: Literal["pptx"] = "pptx"
    regions: list[PptxRegion]  # one per citation (a block is one shape, notes or comment)


# New formats add a variant here; consumers switch on `kind`.
SourceLocation = Annotated[
    PdfLocation | TextLocation | DocxLocation | CsvLocation | XlsxLocation | JsonLocation | XmlLocation | PptxLocation,
    Field(discriminator="kind"),
]

BlockType = Literal["heading", "paragraph", "list_item", "quote", "code", "table"]


class IRBlock(BaseModel):
    block_id: str
    ordinal: int
    type: BlockType
    content: str
    page: int | None
    source_location: SourceLocation
    format_metadata: dict[str, Any] = {}
    confidence: float | None = None  # None = native text layer
    section_path: list[str] = []

    @property
    def token_estimate(self) -> int:
        # shortcut: chars/4 heuristic, exact counts come from the provider at answer time
        return max(1, len(self.content) // 4)


class ExtractLimits(BaseModel):
    max_pages: int
    max_chars: int


class ExtractResult(BaseModel):
    page_count: int | None  # None for formats without pages
    blocks: list[IRBlock]
    metadata: dict[str, Any] = {}
    # Files the viewer reads instead of the original, derived from it at extraction (e.g. a spreadsheet's sheets as
    # gzipped JSON). Name -> bytes; stored next to the original and served by GET /api/documents/{id}/renditions/{name}.
    renditions: dict[str, bytes] = {}
