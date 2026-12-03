"""Compute formula cells that have no saved result (ADR-0007).

Cells with a result Excel saved keep it: the file is the source of truth, nothing is recalculated over it. Only a
formula with no saved value (files written by openpyxl, pandas and other generators) is computed, from the cells
it refers to, which may themselves be computed first.

How: each formula is parsed once (formula.py) and walked over Excel's value rules (functions.py). Reading a cell
that still has to be computed stops the walk with `_Need`; the driver computes those cells first, then walks again.
That keeps Python's stack flat for long chains (A2 = A1 + 1, A3 = A2 + 1, ...), finds circular references (a cell
needed while it is being computed) and handles IF branches that are never taken (their cells are never read).

A cell is reported as not computed, with the reason, when its formula uses something EveryDoc doesn't compute (a
function outside FUNCTIONS, TODAY(), a table reference...), depends on such a cell, is part of a circular
reference, or when the workbook needs more than MAX_STEPS evaluation steps. Nothing is guessed.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from backend.extraction.formats.xlsx.formula import Node, Unsupported, parse, sheet_ref
from backend.extraction.formats.xlsx.functions import (
    DIV0,
    FUNCTIONS,
    VOLATILE,
    Arg,
    Range,
    checked,
    compare,
    num,
    power,
    scalar,
    text,
)
from backend.extraction.formats.xlsx.values import CellValue, XlError
from backend.extraction.formats.xlsx.workbook import Workbook
from backend.extraction.tabular.table import column_letter

MAX_STEPS = 5_000_000  # tree nodes walked for the whole workbook; bounded further by the sandbox timeout
MAX_NAME_DEPTH = 20

Key = tuple[int, int, int]  # (sheet, row, col)


@dataclass(frozen=True, slots=True)
class Computed:
    value: CellValue  # None when not computed
    reason: str | None = None  # why it wasn't computed


class _Need(Exception):
    """Cells to compute before this walk can finish."""

    def __init__(self, keys: list[Key]) -> None:
        self.keys = keys


class _OutOfSteps(Exception):
    pass


def ref_text(book: Workbook, key: Key) -> str:
    return f"{sheet_ref(book.sheets[key[0]].name)}!{column_letter(key[2])}{key[1]}"


class Engine:
    def __init__(self, book: Workbook) -> None:
        self.book = book
        self.done: dict[Key, Computed] = {}
        self.trees: dict[Key, Node] = {}
        self.steps = 0
        self.pending = {
            (s, r, c)
            for s, sheet in enumerate(book.sheets)
            for (r, c), cell in sheet.cells.items()
            if cell.formula is not None and not cell.cached
        }
        self.by_sheet: list[list[Key]] = [sorted(k for k in self.pending if k[0] == s) for s in range(len(book.sheets))]
        self._extent = [(sheet.max_row, sheet.max_col) for sheet in book.sheets]

    # --- reading cells ----------------------------------------------------------------------------------------------

    def cell_value(self, s: int, r: int, c: int) -> CellValue:
        key = (s, r, c)
        if key in self.pending:
            done = self.done.get(key)
            if done is None:
                raise _Need([key])
            if done.reason is not None:
                raise Unsupported(f"it uses {ref_text(self.book, key)}, which EveryDoc couldn't compute")
            return done.value
        cell = self.book.sheets[s].cells.get((r, c))
        return cell.value if cell is not None else None

    def clamp(self, rng: Range) -> tuple[int, int]:
        rows, cols = self._extent[rng.sheet]
        return min(rng.r1, rows), min(rng.c1, cols)

    def _need_in(self, rng: Range) -> None:
        """Before reading a range: every cell in it that still has to be computed, at once."""
        rows, cols = self.clamp(rng)
        waiting = [k for k in self.by_sheet[rng.sheet] if k not in self.done]
        if len(waiting) <= (rows - rng.r0 + 1) * (cols - rng.c0 + 1):
            missing = [k for k in waiting if rng.r0 <= k[1] <= rows and rng.c0 <= k[2] <= cols]
        else:
            missing = [
                k
                for r in range(rng.r0, rows + 1)
                for c in range(rng.c0, cols + 1)
                if (k := (rng.sheet, r, c)) in self.pending and k not in self.done
            ]
        if missing:
            raise _Need(missing)

    def range_values(self, rng: Range) -> Iterator[CellValue]:
        self._need_in(rng)
        rows, cols = self.clamp(rng)
        cells = self.book.sheets[rng.sheet].cells
        area = (rows - rng.r0 + 1) * (cols - rng.c0 + 1)
        if area > 4 * len(cells):  # sparse: walk the filled cells instead of the area
            keys = sorted(k for k in cells if rng.r0 <= k[0] <= rows and rng.c0 <= k[1] <= cols)
        else:
            keys = [(r, c) for r in range(rng.r0, rows + 1) for c in range(rng.c0, cols + 1) if (r, c) in cells]
        for r, c in keys:
            v = self.cell_value(rng.sheet, r, c)
            if v is not None:
                yield v

    def range_grid(self, rng: Range) -> list[list[CellValue]]:
        self._need_in(rng)
        rows, cols = self.clamp(rng)
        return [[self.cell_value(rng.sheet, r, c) for c in range(rng.c0, cols + 1)] for r in range(rng.r0, rows + 1)]

    # --- walking trees ----------------------------------------------------------------------------------------------

    def sheet_of(self, name: str | None, here: int) -> int:
        if name is None:
            return here
        i = self.book.sheet_index(name)
        if i is None:
            raise XlError("#REF!")
        return i

    def eval(self, node: Node, here: Key, depth: int = 0) -> Arg:
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise _OutOfSteps
        kind = node[0]
        if kind == "num" or kind == "str" or kind == "bool":
            return node[1]  # type: ignore[no-any-return]
        if kind == "err":
            raise XlError(node[1])
        if kind == "missing":
            return None
        if kind == "ref":
            _, sheet, r0, c0, r1, c1 = node
            return Range(self, self.sheet_of(sheet, here[0]), r0, c0, r1, c1)
        if kind == "neg":
            return checked(-num(self.eval(node[1], here, depth)))
        if kind == "pct":
            return checked(num(self.eval(node[1], here, depth)) / 100)
        if kind == "op":
            return self.op(node[1], self.eval(node[2], here, depth), self.eval(node[3], here, depth))
        if kind == "name":
            return self.name(node[1], here, depth)
        if kind == "call":
            return self.call(node[1], node[2], here, depth)
        raise Unsupported("the formula has a part EveryDoc doesn't read")

    def name(self, name: str, here: Key, depth: int) -> Arg:
        scoped = f"{self.book.sheets[here[0]].name.upper()}!{name}"
        formula = self.book.names.get(scoped) or self.book.names.get(name)
        if formula is None:
            raise XlError("#NAME?")
        if depth > MAX_NAME_DEPTH:
            raise Unsupported(f"the name {name} refers to itself")
        if "[" in formula:
            raise Unsupported(f"the name {name} refers to another workbook")
        return self.eval(parse(formula), here, depth + 1)

    def call(self, name: str, args: list[Node], here: Key, depth: int) -> Arg:
        f = FUNCTIONS.get(name)
        if f is None:
            if name in VOLATILE:
                raise Unsupported(f"it uses {name}(), whose result changes each time the file is opened")
            raise Unsupported(f"it uses {name}(), which EveryDoc doesn't compute")
        lo, hi = f.arity
        if len(args) < lo or (hi is not None and len(args) > hi):
            raise Unsupported(f"{name}() is given {len(args)} arguments, which Excel wouldn't accept")
        try:
            if f.lazy:
                ev: Callable[[Any], Arg] = lambda n: self.eval(n, here, depth)  # noqa: E731
                result = f.impl(ev, *args)
            else:
                values = [self.eval(a, here, depth) for a in args]
                result = f.impl(*((here,) if f.context else ()), *values)
        except (ValueError, OverflowError, ArithmeticError):
            raise XlError("#NUM!") from None
        return result  # type: ignore[no-any-return]

    def op(self, op: str, a: Arg, b: Arg) -> CellValue:
        if op == "&":
            return text(a) + text(b)
        if op in ("=", "<>", "<", ">", "<=", ">="):
            x, y = scalar(a), scalar(b)
            if isinstance(x, XlError):
                raise x
            if isinstance(y, XlError):
                raise y
            c = compare(x, y)
            return {"=": c == 0, "<>": c != 0, "<": c < 0, ">": c > 0, "<=": c <= 0, ">=": c >= 0}[op]
        x, y = num(a), num(b)
        if op == "+":
            return checked(x + y)
        if op == "-":
            return checked(x - y)
        if op == "*":
            return checked(x * y)
        if op == "/":
            if y == 0:
                raise DIV0
            return checked(x / y)
        if op == "^":
            return power(x, y)
        raise Unsupported(f"the formula uses the operator {op}")

    # --- the driver -------------------------------------------------------------------------------------------------

    def _walk(self, key: Key) -> Computed:
        tree = self.trees.get(key)
        if tree is None:
            formula = self.book.sheets[key[0]].cells[(key[1], key[2])].formula or ""
            tree = self.trees[key] = parse(formula)
        try:
            v = scalar(self.eval(tree, key))
        except XlError as e:
            v = e
        if isinstance(v, float) and not (-1e308 < v < 1e308):
            v = XlError("#NUM!")
        if isinstance(v, str) and len(v) > 32767:
            v = XlError("#VALUE!")
        return Computed(0.0 if v is None else v)  # a formula pointing at a blank cell shows 0

    def compute(self, key: Key) -> None:
        stack: list[Key] = [key]
        active: set[Key] = set()  # walked, waiting for cells it needs: needing one of these again is a loop
        while stack:
            k = stack[-1]
            if k in self.done:
                stack.pop()
                active.discard(k)
                continue
            try:
                result = self._walk(k)
            except _Need as need:
                todo = [d for d in dict.fromkeys(need.keys) if d not in self.done]
                if k in todo or any(d in active for d in todo):
                    self.done[k] = Computed(None, "it is part of a circular reference")
                    continue
                active.add(k)
                stack += todo
                continue
            except Unsupported as e:
                result = Computed(None, str(e))
            except RecursionError:
                result = Computed(None, "the formula is nested too deeply")
            self.done[k] = result

    def run(self, sheets: set[int] | None = None) -> dict[Key, Computed]:
        """Compute every pending cell, or only those on `sheets` (and whatever they depend on)."""
        try:
            for key in sorted(k for k in self.pending if sheets is None or k[0] in sheets):
                if key not in self.done:
                    self.compute(key)
        except _OutOfSteps:
            for key in self.pending - self.done.keys():
                self.done[key] = Computed(None, "the workbook has more formulas than EveryDoc computes in one file")
        return self.done


def compute_workbook(book: Workbook, sheets: set[int] | None = None) -> dict[Key, Computed]:
    """Results for formula cells without a saved value, keyed (sheet, row, col): all of them, or those on `sheets`
    plus the cells they need (a query reads one sheet; other sheets' formulas it doesn't use aren't computed)."""
    pending = any(not c.cached for s in book.sheets for c in s.cells.values())
    return Engine(book).run(sheets) if pending else {}
