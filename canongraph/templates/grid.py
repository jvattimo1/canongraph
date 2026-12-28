"""The cell-level rules of a workbook fill: what a value becomes in a numeric or date column."""
from __future__ import annotations

import datetime
import re
from typing import Any, Optional

_NUM = re.compile(r"(\()?\s*([-\u2212])?\s*[$\u20ac\u00a3]?\s*([-\u2212])?\s*(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(%)?\s*(\))?")
_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def number_of(text: str) -> Optional[float]:
    """"398,000", "$1,200.50", "(12)", "3.5%" as a number; None for anything else."""
    m = _NUM.fullmatch(text.strip())
    if not m or bool(m.group(1)) != bool(m.group(7)):
        return None
    v: float = float(m.group(4).replace(",", "") + m.group(5)) if m.group(5) else int(m.group(4).replace(",", ""))
    if m.group(1) or m.group(2) or m.group(3):
        v = -v
    return v / 100 if m.group(6) else v


def _bare(code: str) -> str:
    return re.sub(r'"[^"]*"|\[[^\]]*\]|\\.|_.|\*.', "", code or "")


def is_date_format(code: Optional[str]) -> bool:
    c = _bare(code or "").lower()
    return code not in (None, "General", "@") and any(x in c for x in "ydm") and not any(x in c for x in "0#?")


def is_percent_format(code: Optional[str]) -> bool:
    return "%" in _bare(code or "")


def is_number_format(code: Optional[str]) -> bool:
    return code not in (None, "General", "@") and any(x in _bare(code) for x in "0#")


def iso_date(value: Any) -> Optional[datetime.date]:
    m = _ISO.fullmatch(value.strip()) if isinstance(value, str) else None
    if not m:
        return None
    try:
        return datetime.date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


def serial(d: datetime.date, date1904: bool = False) -> int:
    return (d - (datetime.date(1904, 1, 1) if date1904 else datetime.date(1899, 12, 30))).days


def from_serial(n: float, date1904: bool = False) -> str:
    base = datetime.date(1904, 1, 1) if date1904 else datetime.date(1899, 12, 30)
    return (base + datetime.timedelta(days=int(n))).isoformat()
