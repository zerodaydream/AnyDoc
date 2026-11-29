"""Table queries over a workbook: each query names its sheet; the format-free engine (tabular/query.py) runs it over
that sheet's whole table, re-read from the original file (with computed formulas, as at extraction)."""

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.document_ir.models import ExtractLimits, IRBlock
from backend.extraction.formats.xlsx.evaluate import compute_workbook
from backend.extraction.formats.xlsx.extractor import _shown_cells, _table
from backend.extraction.formats.xlsx.locate import locate_xlsx
from backend.extraction.formats.xlsx.workbook import Workbook, read_workbook
from backend.extraction.tabular.query import (
    TableQuery,
    Target,
    plan_prompt,
    plan_system,
    run_queries,
    table_schema,
)
from backend.extraction.tabular.table import Table


class SheetQuery(TableQuery):
    sheet: str = Field(default="", description="sheet name exactly as listed in <table sheet=...>")


class WorkbookPlan(BaseModel):
    queries: list[SheetQuery] = Field(default=[], description="up to 3 queries; empty when none is needed")


SHEETS = """the tables of a spreadsheet, one per sheet. Every query names its "sheet" exactly as listed; a query reads
one sheet only (no lookups across sheets). Sheets marked state="hidden" are part of the file but hidden in Excel.
"""


def run_plan(path: Path, plan: dict[str, Any], limits: ExtractLimits) -> list[IRBlock]:
    book = read_workbook(path)
    queries = WorkbookPlan.model_validate(plan).queries
    wanted = {i for q in queries if (i := _sheet(book, q)) is not None}
    computed = compute_workbook(book, wanted)
    tables: dict[int, Table] = {}

    def resolve(query: TableQuery) -> tuple[Table, Target]:
        i = _sheet(book, query)
        if i is None:
            raise LookupError(getattr(query, "sheet", ""))
        if i not in tables:
            tables[i] = _table(book.sheets[i], _shown_cells(book, i, computed))
        meta = {"sheet": i, "sheet_name": book.sheets[i].name}
        return tables[i], Target(f"xlsxq:{i}", locate_xlsx, meta)

    return run_queries(queries, resolve)


def _sheet(book: Workbook, query: TableQuery) -> int | None:
    """The sheet a query names (case-insensitive); an unnamed query reads the first sheet."""
    return book.sheet_index((getattr(query, "sheet", "") or book.sheets[0].name).strip())


class XlsxQueryTool:
    plan_schema: type[BaseModel] = WorkbookPlan
    plan_system: str = plan_system(SHEETS)

    def wanted(self, meta: dict[str, Any]) -> bool:
        return True

    def plan_prompt(self, meta: dict[str, Any], question: str, history: list[tuple[str, str]]) -> str:
        schema: list[str] = []
        for s in meta.get("sheets") or []:
            if s.get("data_rows"):
                tag: dict[str, Any] = {"sheet": s["name"]}
                if s.get("state", "visible") != "visible":
                    tag["state"] = "hidden"
                schema += table_schema(s, **tag)
        return plan_prompt(schema, question, history)

    def run(self, path: Path, plan: dict[str, Any], limits: ExtractLimits) -> list[IRBlock]:
        return run_plan(path, plan, limits)


XLSX_QUERIES = XlsxQueryTool()
