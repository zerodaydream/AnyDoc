"""Table queries over a JSON file: each query names an array of objects by its path; the format-free engine
(tabular/query.py) runs it over every element, re-read from the original file."""

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.document_ir.models import ExtractLimits, IRBlock
from backend.extraction.formats.json.extractor import _pending, finish_table_block, make_table, read_doc, tables
from backend.extraction.tabular.query import TableQuery, Target, plan_prompt, plan_system, run_queries, table_schema
from backend.extraction.tabular.table import Table

MAX_SCHEMA_TABLES = 20


class ArrayQuery(TableQuery):
    table: str = Field(default="", description="path of the array exactly as listed in <table path=...>")


class JsonPlan(BaseModel):
    queries: list[ArrayQuery] = Field(default=[], description="up to 3 queries; empty when none is needed")


ARRAYS = """arrays of objects in a JSON file, each read as a table: one row per element, one column per member
name. Every query names its "table" by the path exactly as listed; a query reads one array only (no joins). A row is
named by its element's path, e.g. $.orders[4].
"""


def run_plan(path: Path, plan: dict[str, Any], limits: ExtractLimits, lines_mode: bool) -> list[IRBlock]:
    doc = read_doc(path, limits.max_chars, lines_mode)
    found = {doc.path(i): (i, keys) for i, keys in tables(doc)}
    built: dict[str, tuple[Table, list[Any], list[str], dict[int, list[Any]]]] = {}
    first = next(iter(found), "")

    def resolve(query: TableQuery) -> tuple[Table, Target]:
        name = (getattr(query, "table", "") or first).strip()
        if name not in found:
            raise LookupError(name)
        if name not in built:
            i, keys = found[name]
            table, elems = make_table(doc, i, keys)
            built[name] = (table, [name, *doc.span(i)], keys, {e[0]: e for e in elems})
        label = (lambda base: lambda r: f"{base}[{r - 2}]: ")(name)
        return built[name][0], Target(f"jsonq:{list(found).index(name)}", _pending, {"table": name}, label)

    blocks = run_queries(JsonPlan.model_validate(plan).queries, resolve)
    for b in blocks:
        _, array, keys, elems = built[b.format_metadata["table"]]
        finish_table_block(b, array, keys, elems)
    return blocks


class JsonQueryTool:
    plan_schema: type[BaseModel] = JsonPlan
    plan_system: str = plan_system(ARRAYS)

    def __init__(self, lines_mode: bool) -> None:
        self.lines_mode = lines_mode

    def wanted(self, meta: dict[str, Any]) -> bool:
        return any(t.get("data_rows") for t in meta.get("tables") or [])

    def plan_prompt(self, meta: dict[str, Any], question: str, history: list[tuple[str, str]]) -> str:
        found = sorted(meta.get("tables") or [], key=lambda t: -int(t.get("data_rows") or 0))[:MAX_SCHEMA_TABLES]
        schema = [line for t in found if t.get("data_rows") for line in table_schema(t, path=t["path"])]
        return plan_prompt(schema, question, history)

    def run(self, path: Path, plan: dict[str, Any], limits: ExtractLimits) -> list[IRBlock]:
        return run_plan(path, plan, limits, self.lines_mode)


JSON_QUERIES = JsonQueryTool(lines_mode=False)
JSONL_QUERIES = JsonQueryTool(lines_mode=True)
