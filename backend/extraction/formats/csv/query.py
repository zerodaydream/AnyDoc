"""Table queries over a CSV file: the one table of the file, through the format-free engine (tabular/query.py)."""

from pathlib import Path
from typing import Any

from pydantic import BaseModel

from backend.document_ir.models import ExtractLimits, IRBlock
from backend.extraction.formats.csv.locate import locate_csv
from backend.extraction.formats.csv.table import read_table
from backend.extraction.tabular.query import TablePlan, Target, plan_prompt, plan_system, run_queries, table_schema


def run_plan(path: Path, plan: dict[str, Any], limits: ExtractLimits) -> list[IRBlock]:
    table = read_table(path, limits.max_chars).table
    target = Target("csvq", locate_csv)
    return run_queries(TablePlan.model_validate(plan).queries, lambda _: (table, target))


class CsvQueryTool:
    plan_schema: type[BaseModel] = TablePlan
    plan_system: str = plan_system("ONE table from a CSV file. ")

    def wanted(self, meta: dict[str, Any]) -> bool:
        return True

    def plan_prompt(self, meta: dict[str, Any], question: str, history: list[tuple[str, str]]) -> str:
        return plan_prompt(table_schema(meta), question, history)

    def run(self, path: Path, plan: dict[str, Any], limits: ExtractLimits) -> list[IRBlock]:
        return run_plan(path, plan, limits)


CSV_QUERIES = CsvQueryTool()
