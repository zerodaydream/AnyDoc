from typing import Any

from backend.document_ir.models import CsvLocation
from backend.extraction.tabular.locate import cells, label_cells


def locate_csv(content: str, page: int | None, format_metadata: dict[str, Any], start: int, end: int) -> CsvLocation:
    return CsvLocation(**cells(content, format_metadata, start, end))


def label_csv(location: dict[str, Any]) -> str:
    return label_cells(location)
