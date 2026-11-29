"""CSV -> IR blocks: the file's records as a table (table.py), cut into row blocks by extraction/tabular/blocks.py."""

from pathlib import Path

from backend.core.errors import InvalidFile
from backend.document_ir.models import ExtractLimits, ExtractResult
from backend.extraction.formats.csv.locate import locate_csv
from backend.extraction.formats.csv.table import read_table
from backend.extraction.tabular.blocks import profile, table_blocks


def extract_csv(path: Path, limits: ExtractLimits) -> ExtractResult:
    f = read_table(path, limits.max_chars)
    table = f.table
    blocks = table_blocks(table, "csv", locate_csv)
    if not blocks:
        raise InvalidFile("no_rows", "This CSV file has no values in it.")
    return ExtractResult(
        page_count=None,
        blocks=blocks,
        metadata={
            "row_count": len(table.rows),
            "data_rows": len(table.data_rows()),
            "column_count": len(table.columns),
            "header": table.header,
            "header_row": table.header_row,
            "delimiter": f.delimiter,
            "encoding": f.encoding,
            "columns": profile(table),
            "extractor": "csv-stdlib",
        },
    )
