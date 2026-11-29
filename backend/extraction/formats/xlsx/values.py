"""The values a spreadsheet cell holds: float (numbers and dates), str, bool, None (blank) or an Excel error."""

from typing import Final

ERRORS: Final = (
    "#NULL!",
    "#DIV/0!",
    "#VALUE!",
    "#REF!",
    "#NAME?",
    "#NUM!",
    "#N/A",
    "#GETTING_DATA",
    "#SPILL!",
    "#CALC!",
)


class XlError(Exception):
    """An Excel error value (#DIV/0!, #N/A...). Raised inside formula functions and stored as a cell's value."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code

    def __eq__(self, other: object) -> bool:
        return isinstance(other, XlError) and other.code == self.code

    def __hash__(self) -> int:
        return hash(self.code)

    def __repr__(self) -> str:
        return f"XlError({self.code!r})"


CellValue = float | str | bool | XlError | None
