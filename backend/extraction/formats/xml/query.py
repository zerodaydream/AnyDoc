"""Table queries over an XML file: each query names a group of same-name sibling elements by its path; the
format-free engine (tabular/query.py) runs it over every member, re-read from the original file."""

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.document_ir.models import ExtractLimits, IRBlock
from backend.extraction.formats.xml.extractor import (
    _pending,
    finish_table_block,
    group_path,
    group_span,
    make_table,
    read_doc,
    tables,
)
from backend.extraction.tabular.query import TableQuery, Target, plan_prompt, plan_system, run_queries, table_schema
from backend.extraction.tabular.table import Table

MAX_SCHEMA_TABLES = 20


class ElementQuery(TableQuery):
    table: str = Field(default="", description="path of the repeated element exactly as listed in <table path=...>")


class XmlPlan(BaseModel):
    queries: list[ElementQuery] = Field(default=[], description="up to 3 queries; empty when none is needed")


GROUPS = """repeated elements in an XML file, each group read as a table: one row per element, one column per
attribute (named "@name") and per child element name. Every query names its "table" by the path exactly as listed;
a query reads one group only (no joins). A row is named by its element's path, e.g. /shop/orders/order[5].
"""


def run_plan(path: Path, plan: dict[str, Any], limits: ExtractLimits) -> list[IRBlock]:
    doc = read_doc(path, limits.max_chars)
    found = {group_path(doc, members): (members, keys) for members, keys in tables(doc)}
    built: dict[str, tuple[Table, list[Any], list[str], dict[int, list[Any]]]] = {}
    first = next(iter(found), "")

    def resolve(query: TableQuery) -> tuple[Table, Target]:
        name = (getattr(query, "table", "") or first).strip()
        if name not in found:
            raise LookupError(name)
        if name not in built:
            members, keys = found[name]
            table, elems = make_table(doc, members, keys)
            built[name] = (table, [name, *group_span(doc, members)], keys, {e[0]: e for e in elems})
        label = (lambda base: lambda r: f"{base}[{r - 1}]: ")(name)
        return built[name][0], Target(f"xmlq:{list(found).index(name)}", _pending, {"table": name}, label)

    blocks = run_queries(XmlPlan.model_validate(plan).queries, resolve)
    for b in blocks:
        _, group, keys, elems = built[b.format_metadata["table"]]
        finish_table_block(b, group, keys, elems)
    return blocks


class XmlQueryTool:
    plan_schema: type[BaseModel] = XmlPlan
    plan_system: str = plan_system(GROUPS)

    def wanted(self, meta: dict[str, Any]) -> bool:
        return any(t.get("data_rows") for t in meta.get("tables") or [])

    def plan_prompt(self, meta: dict[str, Any], question: str, history: list[tuple[str, str]]) -> str:
        found = sorted(meta.get("tables") or [], key=lambda t: -int(t.get("data_rows") or 0))[:MAX_SCHEMA_TABLES]
        schema = [line for t in found if t.get("data_rows") for line in table_schema(t, path=t["path"])]
        return plan_prompt(schema, question, history)

    def run(self, path: Path, plan: dict[str, Any], limits: ExtractLimits) -> list[IRBlock]:
        return run_plan(path, plan, limits)


XML_QUERIES = XmlQueryTool()
