"""Table queries over a deck's slide tables and chart data: each query names its table ("slide 3 table 1"); the
format-free engine (tabular/query.py) runs it, re-read from the original file (no rendering)."""

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.document_ir.models import ExtractLimits, IRBlock
from backend.extraction.formats.pptx.deck import read_deck
from backend.extraction.formats.pptx.extractor import deck_tables, shape_table
from backend.extraction.formats.pptx.locate import locate_pptx
from backend.extraction.tabular.query import TableQuery, Target, plan_prompt, plan_system, run_queries, table_schema
from backend.extraction.tabular.table import Table

MAX_SCHEMA_TABLES = 20


class SlideTableQuery(TableQuery):
    table: str = Field(
        default="", description='name of the table exactly as listed in <table path=...>, e.g. "slide 3 table 1"'
    )


class PptxPlan(BaseModel):
    queries: list[SlideTableQuery] = Field(default=[], description="up to 3 queries; empty when none is needed")


TABLES = """tables on the slides of a presentation and the data behind its charts (a chart is a table: one row per
category, one column per series). Every query names its "table" exactly as listed; a query reads one table only
(no joins).
"""


def run_plan(path: Path, plan: dict[str, Any], limits: ExtractLimits) -> list[IRBlock]:
    found = {name: (slide, shape) for name, slide, shape in deck_tables(read_deck(path, limits.max_pages))}
    first = next(iter(found), "")

    def resolve(query: TableQuery) -> tuple[Table, Target]:
        name = (getattr(query, "table", "") or first).strip().lower()
        if name not in found:
            raise LookupError(name)
        slide, shape = found[name]
        meta = {
            "slide": slide.index,
            "hidden": slide.hidden,
            "table": name,
            "part": "chart" if shape.kind == "chart" else "slide",
            "shape": shape.id,
            "shape_name": shape.name,
            "box": list(shape.box),
        }
        return shape_table(shape), Target(f"pptxq:{list(found).index(name)}", locate_pptx, meta)

    return run_queries(PptxPlan.model_validate(plan).queries, resolve)


class PptxQueryTool:
    plan_schema: type[BaseModel] = PptxPlan
    plan_system: str = plan_system(TABLES)

    def wanted(self, meta: dict[str, Any]) -> bool:
        return any(t.get("data_rows") for t in meta.get("tables") or [])

    def plan_prompt(self, meta: dict[str, Any], question: str, history: list[tuple[str, str]]) -> str:
        found = sorted(meta.get("tables") or [], key=lambda t: -int(t.get("data_rows") or 0))[:MAX_SCHEMA_TABLES]
        schema = [
            line
            for t in found
            if t.get("data_rows")
            for line in table_schema(t, path=t["path"], **({"chart_title": t["title"]} if t.get("title") else {}))
        ]
        return plan_prompt(schema, question, history)

    def run(self, path: Path, plan: dict[str, Any], limits: ExtractLimits) -> list[IRBlock]:
        return run_plan(path, plan, limits)


PPTX_QUERIES = PptxQueryTool()
