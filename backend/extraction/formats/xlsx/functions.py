"""Excel's value rules and the functions EveryDoc computes (FUNCTIONS lists them). A formula using any other function
is reported as not computed, never guessed.

Value rules followed (Excel's documented behaviour):
- Arithmetic: blank = 0, TRUE = 1, numeric text ("12", "1,200", "10%", ISO dates) is converted, other text is
  #VALUE!. Division by zero is #DIV/0!; results that aren't finite are #NUM!. Errors pass through.
- SUM-style functions skip text, logicals and blanks inside ranges but convert values typed as arguments.
- Comparisons: numbers < text < logicals; text compares case-insensitively; a blank equals 0, "" and FALSE.
- Criteria (SUMIF, COUNTIFS...): "5", ">5", "<>x", "a*", "" (blank), "<>" (not blank); * ? ~ wildcards for text.
- ROUND rounds halves away from zero. Dates are serial numbers (1900 system unless the file says 1904).
"""

import inspect
import math
import re
import statistics
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal
from typing import Any, Protocol

from backend.extraction.formats.xlsx.formula import Unsupported
from backend.extraction.formats.xlsx.numfmt import datetime_to_serial, format_number, general, serial_to_datetime
from backend.extraction.formats.xlsx.values import CellValue, XlError

DIV0, VALUE, NA, NUM, REF = (XlError(c) for c in ("#DIV/0!", "#VALUE!", "#N/A", "#NUM!", "#REF!"))
_ISO = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?\s*$")
_NUMBER_TEXT = re.compile(r"^\s*[-+]?(?:\d[\d,]*\.?\d*|\.\d+)(?:[eE][-+]?\d+)?\s*%?\s*$")


class Reader(Protocol):
    """What a Range reads through: the evaluation engine (evaluate.py)."""

    def clamp(self, rng: "Range") -> tuple[int, int]: ...
    def range_values(self, rng: "Range") -> Iterator[CellValue]: ...
    def range_grid(self, rng: "Range") -> list[list[CellValue]]: ...
    def cell_value(self, s: int, r: int, c: int) -> CellValue: ...


class Range:
    """A reference, read lazily through the engine (so cells it still has to compute are found first)."""

    def __init__(self, engine: Reader, sheet: int, r0: int, c0: int, r1: int, c1: int) -> None:
        self.engine, self.sheet = engine, sheet
        self.r0, self.c0, self.r1, self.c1 = r0, c0, r1, c1

    @property
    def height(self) -> int:
        return self.r1 - self.r0 + 1

    @property
    def width(self) -> int:
        return self.c1 - self.c0 + 1

    def used(self) -> tuple[int, int]:
        """Last row and column worth reading (whole-column references stop at the sheet's last filled cell)."""
        return self.engine.clamp(self)

    def values(self) -> Iterator[CellValue]:
        """Filled cells only, row by row."""
        return self.engine.range_values(self)

    def grid(self) -> list[list[CellValue]]:
        """Every cell up to the used area, blanks as None."""
        return self.engine.range_grid(self)

    def at(self, i: int, j: int) -> CellValue:
        """0-based position inside the range."""
        return self.engine.cell_value(self.sheet, self.r0 + i, self.c0 + j)


Arg = CellValue | Range


def scalar(v: Arg) -> CellValue:
    """A single value; a one-cell reference gives its cell. Several cells where one value is needed: unsupported
    (newer Excel spills them into neighbouring cells)."""
    if isinstance(v, Range):
        if v.height == 1 and v.width == 1:
            return v.at(0, 0)
        raise Unsupported("a formula gives several values where EveryDoc expects one (an array formula)")
    return v


def date_text_serial(s: str) -> float | None:
    m = _ISO.match(s)
    if not m:
        return None
    y, mo, d, hh, mm, ss = (int(g) if g else 0 for g in m.groups())
    try:
        return datetime_to_serial(datetime(y, mo, d, hh, mm, ss))
    except ValueError:
        return None


def num(v: Arg) -> float:
    v = scalar(v)
    if isinstance(v, XlError):
        raise v
    if v is None:
        return 0.0
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, float):
        return v
    if _NUMBER_TEXT.match(v):
        t = v.strip().replace(",", "")
        pct = t.endswith("%")
        x = float(t.rstrip("%").strip())
        return x / 100 if pct else x
    if (d := date_text_serial(v)) is not None:
        return d
    raise VALUE


def text(v: Arg) -> str:
    v = scalar(v)
    if isinstance(v, XlError):
        raise v
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return general(v)
    return v


def logical(v: Arg) -> bool:
    v = scalar(v)
    if isinstance(v, XlError):
        raise v
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, float):
        return v != 0
    if v.upper() in ("TRUE", "FALSE"):
        return v.upper() == "TRUE"
    raise VALUE


def checked(x: float) -> float:
    if not math.isfinite(x):
        raise NUM
    return 0.0 if x == 0 else x


def _rank(v: CellValue) -> int:
    return 0 if isinstance(v, float) else 1 if isinstance(v, str) else 2


def compare(a: CellValue, b: CellValue) -> int:
    """-1, 0 or 1, Excel's ordering (errors are raised by the caller first)."""
    if a is None:
        a = 0.0 if isinstance(b, float) else False if isinstance(b, bool) else ""
    if b is None:
        b = 0.0 if isinstance(a, float) else False if isinstance(a, bool) else ""
    ra, rb = _rank(a), _rank(b)
    if ra != rb:
        return -1 if ra < rb else 1
    if isinstance(a, str) and isinstance(b, str):
        x, y = a.casefold(), b.casefold()
        return (x > y) - (x < y)
    return (a > b) - (a < b)  # type: ignore[operator]


def _wild(pattern: str) -> re.Pattern[str]:
    out, i = "", 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "~" and i + 1 < len(pattern):
            out += re.escape(pattern[i + 1])
            i += 2
            continue
        out += ".*" if ch == "*" else "." if ch == "?" else re.escape(ch)
        i += 1
    return re.compile(out, re.I | re.S)


def matcher(criteria: Arg) -> Callable[[CellValue], bool]:
    """Excel criteria -> test on a cell value."""
    c = scalar(criteria)
    if isinstance(c, XlError):
        raise c
    if c is None:
        c = ""
    if isinstance(c, (float, bool)):
        target = c
        return lambda v: isinstance(v, type(target)) and v == target
    op = next((o for o in ("<=", ">=", "<>", "<", ">", "=") if c.startswith(o)), "")
    rest = c[len(op) :]
    number: float | None = None
    if _NUMBER_TEXT.match(rest):
        number = num(rest)
    elif (d := date_text_serial(rest)) is not None:
        number = d
    if op in ("", "="):
        if number is not None:
            return lambda v: isinstance(v, float) and v == number
        if rest == "":
            return (lambda v: v is None or v == "") if op == "" or op == "=" else (lambda v: False)
        if rest.upper() in ("TRUE", "FALSE"):
            flag = rest.upper() == "TRUE"
            return lambda v: isinstance(v, bool) and v == flag
        pat = _wild(rest)
        return lambda v: isinstance(v, str) and pat.fullmatch(v) is not None
    if op == "<>":
        if rest == "":
            return lambda v: v is not None and v != ""
        if number is not None:
            return lambda v: not (isinstance(v, float) and v == number)
        pat = _wild(rest)
        return lambda v: not (isinstance(v, str) and pat.fullmatch(v) is not None)
    want = {"<": (-1,), "<=": (-1, 0), ">": (1,), ">=": (1, 0)}[op]
    if number is not None:
        return lambda v: isinstance(v, float) and compare(v, number) in want
    return lambda v: isinstance(v, str) and compare(v, rest) in want


# --- registry ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Fn:
    impl: Callable[..., Any]
    arity: tuple[int, int | None]  # fewest and most arguments a formula may give (None: any number)
    lazy: bool = False  # gets (eval, args as trees) instead of evaluated values
    context: bool = False  # gets the cell being computed as its first argument


FUNCTIONS: dict[str, Fn] = {}


def _arity(f: Callable[..., Any], skip: int) -> tuple[int, int | None]:
    params = list(inspect.signature(f).parameters.values())[skip:]
    if any(p.kind is p.VAR_POSITIONAL for p in params):
        fixed = [p for p in params if p.kind is not p.VAR_POSITIONAL]
        return sum(1 for p in fixed if p.default is p.empty), None
    return sum(1 for p in params if p.default is p.empty), len(params)


def fn(*names: str, lazy: bool = False, context: bool = False) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def register(f: Callable[..., Any]) -> Callable[..., Any]:
        for n in names:
            FUNCTIONS[n] = Fn(f, _arity(f, 1 if lazy or context else 0), lazy, context)
        return f

    return register


def numbers(args: tuple[Arg, ...]) -> list[float]:
    """Numbers for SUM-style functions: ranges give their number cells; values typed as arguments are converted."""
    out: list[float] = []
    for a in args:
        if isinstance(a, Range):
            for v in a.values():
                if isinstance(v, XlError):
                    raise v
                if isinstance(v, float):
                    out.append(v)
        elif a is not None:
            out.append(num(a))
    return out


def _round(x: float, digits: float, mode: str) -> float:
    d = int(digits)
    q = Decimal(1).scaleb(-d)
    return checked(float(Decimal(repr(x)).quantize(q, rounding=mode)))


@fn("SUM")
def _sum(*args: Arg) -> float:
    return checked(math.fsum(numbers(args)))


@fn("PRODUCT")
def _product(*args: Arg) -> float:
    xs = numbers(args)
    return checked(math.prod(xs)) if xs else 0.0


@fn("AVERAGE")
def _average(*args: Arg) -> float:
    xs = numbers(args)
    if not xs:
        raise DIV0
    return checked(math.fsum(xs) / len(xs))


@fn("MIN")
def _min(*args: Arg) -> float:
    xs = numbers(args)
    return min(xs) if xs else 0.0


@fn("MAX")
def _max(*args: Arg) -> float:
    xs = numbers(args)
    return max(xs) if xs else 0.0


@fn("MEDIAN")
def _median(*args: Arg) -> float:
    xs = numbers(args)
    if not xs:
        raise NUM
    return float(statistics.median(xs))


@fn("STDEV", "STDEV.S")
def _stdev(*args: Arg) -> float:
    xs = numbers(args)
    if len(xs) < 2:
        raise DIV0
    return statistics.stdev(xs)


@fn("STDEV.P", "STDEVP")
def _stdevp(*args: Arg) -> float:
    xs = numbers(args)
    if not xs:
        raise DIV0
    return statistics.pstdev(xs)


@fn("VAR", "VAR.S")
def _var(*args: Arg) -> float:
    xs = numbers(args)
    if len(xs) < 2:
        raise DIV0
    return statistics.variance(xs)


@fn("VAR.P", "VARP")
def _varp(*args: Arg) -> float:
    xs = numbers(args)
    if not xs:
        raise DIV0
    return statistics.pvariance(xs)


@fn("COUNT")
def _count(*args: Arg) -> float:
    n = 0
    for a in args:
        if isinstance(a, Range):
            n += sum(1 for v in a.values() if isinstance(v, float))
        elif isinstance(a, (float, bool)) or (isinstance(a, str) and _NUMBER_TEXT.match(a)):
            n += 1
    return float(n)


@fn("COUNTA")
def _counta(*args: Arg) -> float:
    n = 0
    for a in args:
        if isinstance(a, Range):
            n += sum(1 for v in a.values() if v is not None)
        elif a is not None:
            n += 1
    return float(n)


@fn("COUNTBLANK")
def _countblank(r: Arg) -> float:
    if not isinstance(r, Range):
        raise VALUE
    filled = sum(1 for v in r.values() if v is not None and v != "")
    return float(r.height * r.width - filled)


def _pairs(args: tuple[Arg, ...]) -> list[tuple[Range, Callable[[CellValue], bool]]]:
    if len(args) % 2 or not args:
        raise VALUE
    out = []
    for rng, crit in zip(args[::2], args[1::2], strict=True):
        if not isinstance(rng, Range):
            raise VALUE
        out.append((rng, matcher(crit)))
    first = out[0][0]
    if any(r.height != first.height or r.width != first.width for r, _ in out):
        raise VALUE
    return out


def _matching(pairs: list[tuple[Range, Callable[[CellValue], bool]]]) -> list[tuple[int, int]]:
    """Positions (i, j) inside the ranges where every criterion holds."""
    first = pairs[0][0]
    rows, cols = first.used()
    h, w = min(first.height, rows - first.r0 + 1), min(first.width, cols - first.c0 + 1)
    grids = [(r.grid(), test) for r, test in pairs]
    hits = []
    for i in range(max(0, h)):
        for j in range(max(0, w)):
            if all(test(g[i][j] if i < len(g) and j < len(g[i]) else None) for g, test in grids):
                hits.append((i, j))
    return hits


def _values_at(r: Range, hits: list[tuple[int, int]]) -> list[float]:
    g = r.grid()
    out = []
    for i, j in hits:
        v = g[i][j] if i < len(g) and j < len(g[i]) else None
        if isinstance(v, XlError):
            raise v
        if isinstance(v, float):
            out.append(v)
    return out


@fn("COUNTIF")
def _countif(r: Arg, crit: Arg) -> float:
    return float(len(_matching(_pairs((r, crit)))))


@fn("COUNTIFS")
def _countifs(*args: Arg) -> float:
    return float(len(_matching(_pairs(args))))


def _target(r: Arg, like: Range) -> Range:
    if not isinstance(r, Range):
        raise VALUE
    return Range(r.engine, r.sheet, r.r0, r.c0, r.r0 + like.height - 1, r.c0 + like.width - 1)


@fn("SUMIF")
def _sumif(r: Arg, crit: Arg, sum_range: Arg = None) -> float:
    pairs = _pairs((r, crit))
    total = _target(sum_range, pairs[0][0]) if sum_range is not None else pairs[0][0]
    return checked(math.fsum(_values_at(total, _matching(pairs))))


@fn("AVERAGEIF")
def _averageif(r: Arg, crit: Arg, avg_range: Arg = None) -> float:
    pairs = _pairs((r, crit))
    xs = _values_at(_target(avg_range, pairs[0][0]) if avg_range is not None else pairs[0][0], _matching(pairs))
    if not xs:
        raise DIV0
    return checked(math.fsum(xs) / len(xs))


def _ifs_values(target: Arg, args: tuple[Arg, ...]) -> list[float]:
    pairs = _pairs(args)
    return _values_at(_target(target, pairs[0][0]), _matching(pairs))


@fn("SUMIFS")
def _sumifs(target: Arg, *args: Arg) -> float:
    return checked(math.fsum(_ifs_values(target, args)))


@fn("AVERAGEIFS")
def _averageifs(target: Arg, *args: Arg) -> float:
    xs = _ifs_values(target, args)
    if not xs:
        raise DIV0
    return checked(math.fsum(xs) / len(xs))


@fn("MAXIFS")
def _maxifs(target: Arg, *args: Arg) -> float:
    xs = _ifs_values(target, args)
    return max(xs) if xs else 0.0


@fn("MINIFS")
def _minifs(target: Arg, *args: Arg) -> float:
    xs = _ifs_values(target, args)
    return min(xs) if xs else 0.0


@fn("SUMPRODUCT")
def _sumproduct(*args: Arg) -> float:
    grids = []
    for a in args:
        if not isinstance(a, Range):
            raise VALUE
        grids.append(a)
    if not grids or any(g.height != grids[0].height or g.width != grids[0].width for g in grids):
        raise VALUE
    total = []
    for i in range(grids[0].height):
        for j in range(grids[0].width):
            p = 1.0
            for g in grids:
                v = g.at(i, j)
                if isinstance(v, XlError):
                    raise v
                p *= v if isinstance(v, float) else 0.0
            total.append(p)
    return checked(math.fsum(total))


@fn("ROUND")
def _round_fn(x: Arg, d: Arg = 0.0) -> float:
    return _round(num(x), num(d), ROUND_HALF_UP)


@fn("ROUNDUP")
def _roundup(x: Arg, d: Arg = 0.0) -> float:
    return _round(num(x), num(d), ROUND_UP)


@fn("ROUNDDOWN", "TRUNC")
def _rounddown(x: Arg, d: Arg = 0.0) -> float:
    return _round(num(x), num(d), ROUND_DOWN)


@fn("INT")
def _int(x: Arg) -> float:
    return float(math.floor(num(x)))


@fn("ABS")
def _abs(x: Arg) -> float:
    return abs(num(x))


@fn("SIGN")
def _sign(x: Arg) -> float:
    v = num(x)
    return float((v > 0) - (v < 0))


@fn("MOD")
def _mod(x: Arg, d: Arg) -> float:
    a, b = num(x), num(d)
    if b == 0:
        raise DIV0
    return checked(a - b * math.floor(a / b))


@fn("POWER")
def _power(x: Arg, y: Arg) -> float:
    return power(num(x), num(y))


def power(a: float, b: float) -> float:
    if a == 0 and b == 0:
        raise NUM
    if a == 0 and b < 0:
        raise DIV0
    try:
        r = a**b
    except OverflowError:
        raise NUM from None
    if isinstance(r, complex):
        raise NUM
    return checked(r)


@fn("SQRT")
def _sqrt(x: Arg) -> float:
    v = num(x)
    if v < 0:
        raise NUM
    return math.sqrt(v)


@fn("EXP")
def _exp(x: Arg) -> float:
    try:
        return checked(math.exp(num(x)))
    except OverflowError:
        raise NUM from None


@fn("LN")
def _ln(x: Arg) -> float:
    v = num(x)
    if v <= 0:
        raise NUM
    return math.log(v)


@fn("LOG10")
def _log10(x: Arg) -> float:
    v = num(x)
    if v <= 0:
        raise NUM
    return math.log10(v)


@fn("LOG")
def _log(x: Arg, base: Arg = 10.0) -> float:
    v, b = num(x), num(base)
    if v <= 0 or b <= 0 or b == 1:
        raise NUM
    return math.log(v, b)


@fn("PI")
def _pi() -> float:
    return math.pi


@fn("CEILING", "CEILING.MATH")
def _ceiling(x: Arg, sig: Arg = 1.0) -> float:
    v, s = num(x), num(sig)
    if s == 0:
        return 0.0
    return checked(math.ceil(v / abs(s)) * abs(s))


@fn("FLOOR", "FLOOR.MATH")
def _floor(x: Arg, sig: Arg = 1.0) -> float:
    v, s = num(x), num(sig)
    if s == 0:
        raise DIV0
    return checked(math.floor(v / abs(s)) * abs(s))


# --- logic (lazy: only the branch that is taken is evaluated, as in Excel) ---------------------------------------


@fn("IF", lazy=True)
def _if(ev: Callable[[Any], Arg], cond: Any, yes: Any = ("bool", True), no: Any = ("bool", False)) -> Arg:
    if yes == ("missing",):
        yes = ("num", 0.0)
    if no == ("missing",):
        no = ("num", 0.0)
    return ev(yes) if logical(ev(cond)) else ev(no)


@fn("IFS", lazy=True)
def _ifs(ev: Callable[[Any], Arg], *args: Any) -> Arg:
    if not args or len(args) % 2:
        raise VALUE
    for cond, value in zip(args[::2], args[1::2], strict=True):
        if logical(ev(cond)):
            return ev(value)
    raise NA


@fn("IFERROR", lazy=True)
def _iferror(ev: Callable[[Any], Arg], value: Any, fallback: Any) -> Arg:
    try:
        return scalar(ev(value))
    except XlError:
        return ev(fallback)


@fn("IFNA", lazy=True)
def _ifna(ev: Callable[[Any], Arg], value: Any, fallback: Any) -> Arg:
    try:
        return scalar(ev(value))
    except XlError as e:
        if e.code != "#N/A":
            raise
        return ev(fallback)


@fn("CHOOSE", lazy=True)
def _choose(ev: Callable[[Any], Arg], index: Any, *options: Any) -> Arg:
    i = int(num(ev(index)))
    if not 1 <= i <= len(options):
        raise VALUE
    return ev(options[i - 1])


def _logicals(args: tuple[Arg, ...]) -> list[bool]:
    out: list[bool] = []
    for a in args:
        if isinstance(a, Range):
            for v in a.values():
                if isinstance(v, XlError):
                    raise v
                if isinstance(v, (bool, float)):
                    out.append(bool(v))
        else:
            out.append(logical(a))
    if not out:
        raise VALUE
    return out


@fn("AND")
def _and(*args: Arg) -> bool:
    return all(_logicals(args))


@fn("OR")
def _or(*args: Arg) -> bool:
    return any(_logicals(args))


@fn("XOR")
def _xor(*args: Arg) -> bool:
    return sum(_logicals(args)) % 2 == 1


@fn("NOT")
def _not(x: Arg) -> bool:
    return not logical(x)


@fn("TRUE")
def _true() -> bool:
    return True


@fn("FALSE")
def _false() -> bool:
    return False


@fn("NA")
def _na() -> float:
    raise NA


def _is(test: Callable[[CellValue], bool]) -> Callable[[Arg], bool]:
    def check(x: Arg) -> bool:
        try:
            return test(scalar(x))
        except XlError as e:
            return test(e)

    return check


for _name, _test in {
    "ISBLANK": lambda v: v is None,
    "ISNUMBER": lambda v: isinstance(v, float),
    "ISTEXT": lambda v: isinstance(v, str),
    "ISNONTEXT": lambda v: not isinstance(v, str),
    "ISLOGICAL": lambda v: isinstance(v, bool),
    "ISERROR": lambda v: isinstance(v, XlError),
    "ISERR": lambda v: isinstance(v, XlError) and v.code != "#N/A",
    "ISNA": lambda v: isinstance(v, XlError) and v.code == "#N/A",
}.items():
    FUNCTIONS[_name] = Fn(_is(_test), (1, 1))


# --- text -----------------------------------------------------------------------------------------------------------


@fn("CONCATENATE")
def _concatenate(*args: Arg) -> str:
    return "".join(text(a) for a in args)


@fn("CONCAT")
def _concat(*args: Arg) -> str:
    out = []
    for a in args:
        if isinstance(a, Range):
            for v in a.values():
                out.append(text(v))
        else:
            out.append(text(a))
    return "".join(out)


@fn("TEXTJOIN")
def _textjoin(sep: Arg, skip_empty: Arg, *args: Arg) -> str:
    s, skip = text(sep), logical(skip_empty)
    parts = []
    for a in args:
        for v in list(a.values()) if isinstance(a, Range) else [scalar(a)]:
            t = text(v)
            if t or not skip:
                parts.append(t)
    return s.join(parts)


@fn("LEN")
def _len(x: Arg) -> float:
    return float(len(text(x)))


@fn("LEFT")
def _left(x: Arg, n: Arg = 1.0) -> str:
    k = int(num(n))
    if k < 0:
        raise VALUE
    return text(x)[:k]


@fn("RIGHT")
def _right(x: Arg, n: Arg = 1.0) -> str:
    k = int(num(n))
    if k < 0:
        raise VALUE
    return text(x)[-k:] if k else ""


@fn("MID")
def _mid(x: Arg, start: Arg, n: Arg) -> str:
    a, k = int(num(start)), int(num(n))
    if a < 1 or k < 0:
        raise VALUE
    return text(x)[a - 1 : a - 1 + k]


@fn("UPPER")
def _upper(x: Arg) -> str:
    return text(x).upper()


@fn("LOWER")
def _lower(x: Arg) -> str:
    return text(x).lower()


@fn("PROPER")
def _proper(x: Arg) -> str:
    return re.sub(r"[A-Za-z]+", lambda m: m.group().capitalize(), text(x).lower())


@fn("TRIM")
def _trim(x: Arg) -> str:
    return re.sub(r" +", " ", text(x)).strip(" ")


@fn("SUBSTITUTE")
def _substitute(x: Arg, old: Arg, new: Arg, nth: Arg = None) -> str:
    s, o, n = text(x), text(old), text(new)
    if not o:
        return s
    if nth is None:
        return s.replace(o, n)
    k = int(num(nth))
    if k < 1:
        raise VALUE
    idx = -1
    for _ in range(k):
        idx = s.find(o, idx + 1)
        if idx < 0:
            return s
    return s[:idx] + n + s[idx + len(o) :]


@fn("REPT")
def _rept(x: Arg, n: Arg) -> str:
    k = int(num(n))
    if k < 0 or k * len(text(x)) > 32767:
        raise VALUE
    return text(x) * k


@fn("EXACT")
def _exact(a: Arg, b: Arg) -> bool:
    return text(a) == text(b)


@fn("FIND")
def _find(needle: Arg, hay: Arg, start: Arg = 1.0) -> float:
    i = text(hay).find(text(needle), int(num(start)) - 1)
    if i < 0:
        raise VALUE
    return float(i + 1)


@fn("SEARCH")
def _search(needle: Arg, hay: Arg, start: Arg = 1.0) -> float:
    m = _wild(text(needle)).search(text(hay), int(num(start)) - 1)
    if m is None:
        raise VALUE
    return float(m.start() + 1)


@fn("VALUE")
def _value(x: Arg) -> float:
    v = scalar(x)
    return num(v if isinstance(v, (str, float)) else text(v))


@fn("TEXT")
def _text_fn(x: Arg, fmt: Arg) -> str:
    v = scalar(x)
    if isinstance(v, str) and not _NUMBER_TEXT.match(v) and date_text_serial(v) is None:
        return v
    return format_number(num(v), text(fmt)).text


# --- lookup ---------------------------------------------------------------------------------------------------------


def _vector(r: Range) -> list[CellValue]:
    """The cells of a one-row or one-column range, up to the used area."""
    g = r.grid()
    if r.width == 1:
        return [row[0] if row else None for row in g]
    if r.height == 1:
        return list(g[0]) if g else []
    raise NA


def _equal(want: CellValue) -> Callable[[CellValue], bool]:
    if isinstance(want, str) and any(ch in want for ch in "*?~"):
        pat = _wild(want)
        return lambda v: isinstance(v, str) and pat.fullmatch(v) is not None
    return lambda v: v is not None and _rank(v) == _rank(want) and compare(v, want) == 0


def _approx(values: list[CellValue], want: CellValue, descending: bool = False) -> int:
    """Index of the last value <= want in ascending data (>= for descending), Excel's sorted lookup."""
    best = -1
    for i, v in enumerate(values):
        if v is None or _rank(v) != _rank(want):
            continue
        c = compare(v, want)
        if (c <= 0 and not descending) or (c >= 0 and descending):
            best = i
        elif not descending:
            break
    if best < 0:
        raise NA
    return best


@fn("MATCH")
def _match(want: Arg, where: Arg, kind: Arg = 1.0) -> float:
    if not isinstance(where, Range):
        raise NA
    w, k = scalar(want), int(num(kind))
    if isinstance(w, XlError):
        raise w
    values = _vector(where)
    if k == 0:
        test = _equal(w)
        i = next((i for i, v in enumerate(values) if test(v)), -1)
        if i < 0:
            raise NA
        return float(i + 1)
    return float(_approx(values, w, descending=k < 0) + 1)


@fn("INDEX")
def _index(r: Arg, row: Arg, col: Arg = None) -> Arg:
    """INDEX(range, n) on a single row or column picks the n-th cell; otherwise row/col 0 = the whole column/row."""
    if not isinstance(r, Range):
        if num(row) in (0, 1) and (col is None or num(col) in (0, 1)):
            return r
        raise REF
    if col is None and r.height == 1:
        i, j = 1, int(num(row))
    elif col is None and r.width == 1:
        i, j = int(num(row)), 1
    else:
        i, j = int(num(row)), int(num(col)) if col is not None else 0
    if not (0 <= i <= r.height and 0 <= j <= r.width):
        raise REF
    r0, r1 = (r.r0, r.r1) if i == 0 else (r.r0 + i - 1, r.r0 + i - 1)
    c0, c1 = (r.c0, r.c1) if j == 0 else (r.c0 + j - 1, r.c0 + j - 1)
    return Range(r.engine, r.sheet, r0, c0, r1, c1)


def _lookup_table(want: Arg, table: Arg, index: Arg, approx: Arg, by_row: bool) -> CellValue:
    if not isinstance(table, Range):
        raise NA
    w, k = scalar(want), int(num(index))
    if isinstance(w, XlError):
        raise w
    exact = approx is not None and not logical(approx)
    if k < 1 or k > (table.height if by_row else table.width):
        raise REF
    g = table.grid()
    keys = [row[0] if row else None for row in g] if not by_row else (list(g[0]) if g else [])
    if exact:
        test = _equal(w)
        pos = next((i for i, v in enumerate(keys) if test(v)), -1)
        if pos < 0:
            raise NA
    else:
        pos = _approx(keys, w)
    return table.at(pos, k - 1) if not by_row else table.at(k - 1, pos)


@fn("VLOOKUP")
def _vlookup(want: Arg, table: Arg, col: Arg, approx: Arg = None) -> CellValue:
    return _lookup_table(want, table, col, approx, by_row=False)


@fn("HLOOKUP")
def _hlookup(want: Arg, table: Arg, row: Arg, approx: Arg = None) -> CellValue:
    return _lookup_table(want, table, row, approx, by_row=True)


@fn("XLOOKUP", lazy=True)
def _xlookup(
    ev: Callable[[Any], Arg],
    want: Any,
    lookup: Any,
    result: Any,
    not_found: Any = None,
    mode: Any = None,
    search: Any = None,
) -> Arg:
    w = scalar(ev(want))
    look, res = ev(lookup), ev(result)
    if isinstance(w, XlError):
        raise w
    if not isinstance(look, Range) or not isinstance(res, Range):
        raise VALUE
    m = int(num(ev(mode))) if mode not in (None, ("missing",)) else 0
    s = int(num(ev(search))) if search not in (None, ("missing",)) else 1
    if m == 2 or abs(s) == 2:
        raise Unsupported("XLOOKUP with wildcard or binary search mode isn't computed")
    values = _vector(look)
    order = range(len(values)) if s >= 0 else range(len(values) - 1, -1, -1)
    pos = next((i for i in order if values[i] is not None and _equal(w)(values[i])), -1)
    if pos < 0 and m in (-1, 1):
        cands = [
            (i, v)
            for i, v in enumerate(values)
            if v is not None and _rank(v) == _rank(w) and compare(v, w) == (-1 if m == -1 else 1)
        ]
        if cands:
            pick = max if m == -1 else min
            target = pick(v for _, v in cands)  # type: ignore[type-var]
            pos = next(i for i, v in cands if v == target)
    if pos < 0:
        if not_found not in (None, ("missing",)):
            return ev(not_found)
        raise NA
    if look.width == 1:
        return (
            res.at(pos, 0)
            if res.width == 1
            else Range(res.engine, res.sheet, res.r0 + pos, res.c0, res.r0 + pos, res.c1)
        )
    return (
        res.at(0, pos) if res.height == 1 else Range(res.engine, res.sheet, res.r0, res.c0 + pos, res.r1, res.c0 + pos)
    )


@fn("ROWS")
def _rows(r: Arg) -> float:
    return float(r.height) if isinstance(r, Range) else 1.0


@fn("COLUMNS")
def _columns(r: Arg) -> float:
    return float(r.width) if isinstance(r, Range) else 1.0


@fn("ROW", context=True)
def _row(cell: tuple[int, int, int], r: Arg = None) -> float:
    return float(r.r0 if isinstance(r, Range) else cell[1])


@fn("COLUMN", context=True)
def _column(cell: tuple[int, int, int], r: Arg = None) -> float:
    return float((r.c0 if isinstance(r, Range) else cell[2]) + 1)


# --- dates ----------------------------------------------------------------------------------------------------------


def _date(x: Arg) -> datetime:
    d = serial_to_datetime(num(x))
    if d is None:
        raise NUM
    return d


def _add_months(d: datetime, months: int) -> tuple[int, int]:
    total = d.year * 12 + d.month - 1 + months
    return total // 12, total % 12 + 1


@fn("DATE")
def _date_fn(y: Arg, m: Arg, d: Arg) -> float:
    year, month, day = int(num(y)), int(num(m)), int(num(d))
    if 0 <= year < 1900:
        year += 1900
    total = year * 12 + month - 1
    year, month = total // 12, total % 12 + 1
    if not 1900 <= year <= 9999:
        raise NUM
    return datetime_to_serial(datetime(year, month, 1) + timedelta(days=day - 1))


@fn("YEAR")
def _year(x: Arg) -> float:
    return float(_date(x).year)


@fn("MONTH")
def _month(x: Arg) -> float:
    return float(_date(x).month)


@fn("DAY")
def _day(x: Arg) -> float:
    return float(_date(x).day)


@fn("WEEKDAY")
def _weekday(x: Arg, kind: Arg = 1.0) -> float:
    k, wd = int(num(kind)), _date(x).weekday()  # Monday = 0
    if k == 1:
        return float((wd + 1) % 7 + 1)
    if k == 2:
        return float(wd + 1)
    if k == 3:
        return float(wd)
    raise NUM


@fn("EDATE")
def _edate(start: Arg, months: Arg) -> float:
    d = _date(start)
    y, m = _add_months(d, int(num(months)))
    last = (datetime(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return datetime_to_serial(datetime(y, m, min(d.day, last)))


@fn("EOMONTH")
def _eomonth(start: Arg, months: Arg) -> float:
    y, m = _add_months(_date(start), int(num(months)))
    return datetime_to_serial(datetime(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))


@fn("DAYS")
def _days(end: Arg, start: Arg) -> float:
    return float(math.floor(num(end)) - math.floor(num(start)))


VOLATILE = {"NOW", "TODAY", "RAND", "RANDBETWEEN", "RANDARRAY", "INDIRECT", "OFFSET", "CELL", "INFO"}
