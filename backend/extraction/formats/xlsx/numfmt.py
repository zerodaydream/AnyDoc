"""Cell values -> the text a spreadsheet shows, from the cell's number format code (ECMA-376 §18.8.31).

What is supported, and the deliberate differences from Excel:
- Number sections: `0 # ?` digit placeholders, thousands separator, decimals, `%`, scientific `E+`, trailing `,`
  scaling, quoted / escaped literals, `_x` spacing, `[$€-409]` currency, `[Red]`-style colours (dropped), up to four
  `;` sections (positive; negative; zero; text) and simple `[>=100]` conditions (treated as plain sections).
- Dates and times are always shown in ISO form (2026-01-03, 2026-01-03 14:05, 14:05:09) whatever the format says, so
  they read unambiguously and sort and compare as text. Elapsed time (`[h]:mm`) shows hours past 24.
- Fractions (`# ?/?`) and anything else we don't read show the General form. General = up to 15 significant digits,
  which hides binary float noise (0.1 + 0.2 shows 0.3), as Excel does.
Text never contains model output: only the file's own values and format literals.
"""

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache

# ECMA-376 §18.8.30 built-in formats (the ones that matter for display; locale-specific ids map to near equivalents).
BUILTIN: dict[int, str] = {
    0: "General",
    1: "0",
    2: "0.00",
    3: "#,##0",
    4: "#,##0.00",
    5: '"$"#,##0_);("$"#,##0)',
    6: '"$"#,##0_);[Red]("$"#,##0)',
    7: '"$"#,##0.00_);("$"#,##0.00)',
    8: '"$"#,##0.00_);[Red]("$"#,##0.00)',
    9: "0%",
    10: "0.00%",
    11: "0.00E+00",
    12: "# ?/?",
    13: "# ??/??",
    14: "yyyy-mm-dd",
    15: "d-mmm-yy",
    16: "d-mmm",
    17: "mmm-yy",
    18: "h:mm AM/PM",
    19: "h:mm:ss AM/PM",
    20: "h:mm",
    21: "h:mm:ss",
    22: "yyyy-mm-dd h:mm",
    37: "#,##0_);(#,##0)",
    38: "#,##0_);[Red](#,##0)",
    39: "#,##0.00_);(#,##0.00)",
    40: "#,##0.00_);[Red](#,##0.00)",
    41: '_(* #,##0_);_(* (#,##0);_(* "-"_);_(@_)',
    42: '_("$"* #,##0_);_("$"* (#,##0);_("$"* "-"_);_(@_)',
    43: '_(* #,##0.00_);_(* (#,##0.00);_(* "-"??_);_(@_)',
    44: '_("$"* #,##0.00_);_("$"* (#,##0.00);_("$"* "-"??_);_(@_)',
    45: "mm:ss",
    46: "[h]:mm:ss",
    47: "mm:ss.0",
    48: "##0.0E+0",
    49: "@",
}

_TOKEN = re.compile(r'"[^"]*"|\\.|_.|\*.|\[[^\]]*\]|.', re.S)
_DATE_CHARS = set("ymdhs")
_EPOCH_1900 = datetime(1899, 12, 30)
_EPOCH_1904 = datetime(1904, 1, 1)


@dataclass(frozen=True, slots=True)
class Shown:
    text: str
    kind: str  # "n" number, "d" date/time, "s" text, "b" boolean, "e" error, " " blank
    exact: float | None = None  # the number in display units when the text alone doesn't give it back exactly


@lru_cache(maxsize=1024)
def _tokens(text: str) -> tuple[str, ...]:
    """A format section's tokens. Workbooks reuse a handful of formats over many cells: parse each once."""
    return tuple(_TOKEN.findall(text))


@lru_cache(maxsize=512)
def split_sections(code: str) -> tuple[str, ...]:
    out, cur = [], ""
    for tok in _tokens(code):
        if tok == ";":
            out.append(cur)
            cur = ""
        else:
            cur += tok
    out.append(cur)
    return tuple(out)


@lru_cache(maxsize=1024)
def _bare(section: str) -> str:
    """The section without literals, escapes, spacing, fills and bracketed parts, lowercased (for classifying)."""
    return "".join(t for t in _tokens(section) if len(t) == 1 and t not in '"\\').lower()


@lru_cache(maxsize=512)
def is_date_format(code: str) -> bool:
    first = split_sections(code)[0]
    if re.search(r"\[(h+|m+|s+)\]", first, re.I):
        return True
    bare = _bare(first)
    return bool(_DATE_CHARS & set(bare)) and not re.search(r"[0#?]", bare.replace("e", ""))


def serial_to_datetime(x: float, date1904: bool = False) -> datetime | None:
    """Excel serial -> datetime; None when out of range. In the 1900 system serials below 61 are one day off,
    because Excel counts a 1900-02-29 that never existed (serial 60, shown here as 1900-03-01)."""
    if not math.isfinite(x) or x < 0 or x >= 2958466:
        return None
    base = _EPOCH_1904 if date1904 else _EPOCH_1900
    days = x + 1 if not date1904 and x < 61 else x
    whole = math.floor(days)
    return base + timedelta(days=whole, seconds=round((days - whole) * 86400))


def datetime_to_serial(d: datetime, date1904: bool = False) -> float:
    delta = d - (_EPOCH_1904 if date1904 else _EPOCH_1900)
    x = delta.days + delta.seconds / 86400
    return x - 1 if not date1904 and x < 61 else x


def fixed(x: float, places: int, grouping: bool = False) -> str:
    """`x` with `places` decimals, halves rounded away from zero as Excel shows them (12.5% -> "13%"; Python's
    format rounds half to even and would show "12%")."""
    d = Decimal(repr(x)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return f"{d:,.{places}f}" if grouping else f"{d:.{places}f}"


def general(x: float) -> str:
    if x == 0:
        return "0"
    if abs(x) >= 1e15 or abs(x) < 1e-9:
        mant, exp = f"{x:.14E}".split("E")
        mant = mant.rstrip("0").rstrip(".")
        return f"{mant}E{'+' if int(exp) >= 0 else '-'}{abs(int(exp)):02d}"
    s = f"{x:.15g}"
    if "e" in s:
        s = f"{x:.15f}".rstrip("0").rstrip(".")
    return s


def _date_text(x: float, section: str, date1904: bool) -> str | None:
    bare = _bare(section)
    elapsed = re.search(r"\[(h+|m+|s+)\]", section, re.I)
    if elapsed:
        total = round(x * 86400)
        sign = "-" if total < 0 else ""
        total = abs(total)
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        return f"{sign}{h}:{m:02d}" + (f":{s:02d}" if "s" in bare else "")
    d = serial_to_datetime(x, date1904)
    if d is None:
        return None
    has_date = bool(set("yd") & set(bare)) or (bool(re.search(r"m", bare)) and "h" not in bare and "s" not in bare)
    has_time = bool(set("hs") & set(bare))
    has_secs = "s" in bare
    date = d.strftime("%Y-%m-%d")
    time = d.strftime("%H:%M:%S" if has_secs else "%H:%M")
    if has_date and has_time:
        return f"{date} {time}"
    return time if has_time else date


def _literal(tok: str) -> str:
    if tok.startswith('"'):
        return tok[1:-1]
    if tok.startswith("\\"):
        return tok[1:]
    if tok.startswith("_"):
        return " "
    if tok.startswith("*"):
        return ""
    if tok.startswith("["):
        m = re.match(r"\[\$([^-\]]*)", tok)
        return m.group(1) if m else ""  # [$€-409] -> €; colours and conditions -> nothing
    return tok


def _number_text(x: float, section: str) -> tuple[str, float] | None:
    """Format |x| (sign handled by the caller) with one section. Returns (text, scaled value) or None to fall back."""
    toks = _tokens(section)
    digits = [i for i, t in enumerate(toks) if t in ("0", "#", "?")]
    if any(t == "/" for t in toks) and digits:
        return None  # fractions: General
    if not digits:
        return "".join(_literal(t) for t in toks), x
    first, last = digits[0], digits[-1]
    core = toks[first : last + 1]
    sci = next((i for i, t in enumerate(core) if t in ("E", "e")), None)
    percent = sum(1 for t in toks if t == "%")
    scale = 0
    j = last + 1
    while j < len(toks) and toks[j] == ",":  # trailing commas: thousands scaling
        scale += 1
        j += 1
    value = x * (100**percent) / (1000**scale)
    body = core[:sci] if sci is not None else core
    if "." in body:
        dot = body.index(".")
        int_part, frac_part = body[:dot], body[dot + 1 :]
    else:
        int_part, frac_part = body, ()
    places = sum(1 for t in frac_part if t in ("0", "#", "?"))
    min_places = sum(1 for t in frac_part if t == "0")
    min_int = sum(1 for t in int_part if t == "0")
    grouping = "," in int_part
    if sci is not None:
        exp_digits = sum(1 for t in core[sci + 1 :] if t in ("0", "#", "?")) or 1
        if value == 0:
            mant, exp = 0.0, 0
        else:
            exp = math.floor(math.log10(abs(value)))
            mant = value / 10**exp
            if round(mant, places) >= 10:
                mant, exp = mant / 10, exp + 1
        m = fixed(mant, places)
        if places > min_places and "." in m:
            m = m.rstrip("0")
            m = m + "0" * (min_places - len(m.split(".")[1])) if "." in m else m
            m = m.rstrip(".")
        sign = "-" if exp < 0 else "+"
        number = f"{m}E{sign}{abs(exp):0{exp_digits}d}"
    else:
        number = fixed(value, places, grouping)
        if places > min_places:
            whole, _, frac = number.partition(".")
            frac = frac.rstrip("0").ljust(min_places, "0")
            number = f"{whole}.{frac}" if frac else whole
        whole, point, frac = number.partition(".")
        if whole.replace(",", "") == "0" and min_int == 0:
            whole = ""
        elif len(whole.replace(",", "")) < min_int:
            whole = whole.zfill(min_int)
        number = whole + point + frac
        if number == ".":
            number = ""  # "#.##" shows nothing for 0, as Excel does
    prefix = "".join(_literal(t) for t in toks[:first] if t not in (",",))
    suffix = "".join(_literal(t) for t in toks[last + 1 :] if t != ",")
    return prefix + number + suffix, value


@lru_cache(maxsize=1024)
def _general_parts(section: str) -> tuple[str, str] | None:
    """Literal text before and after a `General` placeholder inside a section, or None if it has none."""
    toks = _tokens(section)
    for i in range(len(toks) - 6):
        if "".join(toks[i : i + 7]).lower() == "general":
            return "".join(map(_literal, toks[:i])), "".join(map(_literal, toks[i + 7 :]))
    return None


def format_number(x: float, code: str, date1904: bool = False) -> Shown:
    """How a number shows under format `code`. `exact` is the number in display units (x * 100 for a percentage)."""
    if not math.isfinite(x):
        return Shown("#NUM!", "e")
    if not code or code == "General":
        return Shown(general(x), "n", x)
    sections = split_sections(code)
    if is_date_format(code):
        text = _date_text(x, sections[0], date1904)
        return Shown(text, "d") if text is not None else Shown(general(x), "n", x)
    if len(sections) >= 3 and x == 0:
        section, signed = sections[2], False
    elif len(sections) >= 2 and x < 0:
        section, signed = sections[1], False
    else:
        section, signed = sections[0], x < 0
    parts = _general_parts(section)
    bare = _bare(section)
    if parts is not None or not re.search(r"[0#?]", bare) and ("@" in bare or not bare.strip()):
        before, after = parts or ("", "")
        return Shown((before + general(x if signed or parts is None else abs(x)) + after).strip(), "n", x)
    out = _number_text(abs(x), section)
    if out is None:
        return Shown(general(x), "n", x)
    text, scaled = out
    return Shown((("-" if signed else "") + text).strip(), "n", -scaled if x < 0 else scaled)
