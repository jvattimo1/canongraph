"""A small, safe formula evaluator for the fill report (no LibreOffice, no eval of user text).

It understands cell and range references (any sheet, quoted names), defined names, + - * / ^,
comparisons, and SUM / AVERAGE / MIN / MAX / COUNT / ABS / ROUND / IF / AND / OR / IFERROR. A
formula using anything else is `unsupported` (skipped, never reported as an error). Its job is to
find real breakage a fill can cause: #DIV/0!, #REF!, #NAME?, text where a number belongs."""
from __future__ import annotations

import ast
import re
from typing import Any, Dict, List, Optional, Tuple

RANGE_RE = re.compile(r"(?:(?:'([^']+)'|([^\W\d][\w.]*))!)?\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)")
CELL_RE = re.compile(r"(?:(?:'([^']+)'|([^\W\d][\w.]*))!)?\$?\b([A-Z]{1,3})\$?(\d+)\b")
FUNCS = {"SUM", "AVERAGE", "MIN", "MAX", "COUNT", "ABS", "ROUND", "IF", "AND", "OR", "IFERROR"}


class Unsupported(Exception):
    pass


class XlError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _flat(args):
    for a in args:
        if isinstance(a, list):
            yield from _flat(a)
        else:
            yield a


def _nums(args):
    for v in _flat(args):
        if isinstance(v, bool):
            yield int(v)
        elif isinstance(v, (int, float)):
            yield v


class Evaluator:
    def __init__(self, wb):
        self.wb = wb
        self.cache: Dict[Tuple[str, str], Any] = {}
        self.busy: set = set()
        self.names: Dict[str, str] = {}
        try:
            items = list(wb.defined_names.items())
        except AttributeError:
            items = []
        for nm, dn in items:
            self.names[nm] = getattr(dn, "attr_text", "") or ""

    # translate "A1" and "A1:B3" (+ names) into placeholders the ast walker understands
    def _translate(self, formula: str, sheet: str) -> str:
        s = formula[1:]
        strings: List[str] = []

        def keep(m):
            strings.append(m.group(0))
            return f"__S{len(strings) - 1}__"
        s = re.sub(r'"[^"]*"', keep, s)
        if "[" in s or "{" in s:
            raise Unsupported("structured or array reference")
        if re.search(r"\$?\b[A-Z]{1,3}:\$?[A-Z]{1,3}\b|\$?\b\d+:\$?\d+\b", s):
            raise Unsupported("whole row or column")
        ranges: List[Tuple[str, str]] = []

        def rng(m):
            sh = m.group(1) or m.group(2) or sheet
            ranges.append((sh, f"{m.group(3)}{m.group(4)}:{m.group(5)}{m.group(6)}"))
            return f"__R{len(ranges) - 1}__"
        s = RANGE_RE.sub(rng, s)

        def cell(m):
            sh = m.group(1) or m.group(2) or sheet
            ranges.append((sh, f"{m.group(3)}{m.group(4)}"))
            return f"__R{len(ranges) - 1}__"
        s = CELL_RE.sub(cell, s)

        def name(m):
            w = m.group(0)
            if w.upper() in FUNCS or w.upper() in ("TRUE", "FALSE") or re.match(r"^__[RS]\d+__$", w):
                return w
            if w in self.names:
                ref = self.names[w]
                mm = re.match(r"^(?:'([^']+)'|([^!]+))!\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?$", ref)
                if not mm:
                    raise Unsupported("name " + w)
                sh = mm.group(1) or mm.group(2)
                a = f"{mm.group(3)}{mm.group(4)}" + (f":{mm.group(5)}{mm.group(6)}" if mm.group(5) else "")
                ranges.append((sh, a))
                return f"__R{len(ranges) - 1}__"
            raise XlError("#NAME?")
        s = re.sub(r"[^\W\d][\w.]*(?![\w.])", lambda m: name(m)
                   if not s[m.end():m.end() + 1] == "(" else m.group(0), s)
        s = s.replace("^", "**").replace("<>", "!=")
        s = re.sub(r"(?<![<>!=])=(?!=)", "==", s)
        s = s.replace("&", "+")
        if "%" in s:
            raise Unsupported("percent literal")
        self._ranges, self._strings = ranges, strings
        return s

    def _value(self, sheet: str, coord: str) -> Any:
        key = (sheet, coord)
        if key in self.cache:
            return self.cache[key]
        if key in self.busy:
            raise XlError("#REF!")
        if sheet not in self.wb.sheetnames:
            raise XlError("#REF!")
        v = self.wb[sheet][coord].value
        if isinstance(v, str) and v.startswith("="):
            self.busy.add(key)
            try:
                v = self.eval_formula(v, sheet)
            finally:
                self.busy.discard(key)
        self.cache[key] = v
        return v

    def _range(self, sheet: str, a: str):
        if sheet not in self.wb.sheetnames:
            raise XlError("#REF!")
        if ":" not in a:
            v = self._value(sheet, a)
            return v
        out = []
        for row in self.wb[sheet][a]:
            for c in row:
                out.append(self._value(sheet, c.coordinate))
        return out

    def eval_formula(self, formula: str, sheet: str) -> Any:
        saved = getattr(self, "_ranges", None), getattr(self, "_strings", None)
        py = self._translate(formula, sheet)
        ranges, strings = self._ranges, self._strings
        try:
            tree = ast.parse(py.strip(), mode="eval")
        except SyntaxError:
            raise Unsupported("syntax")
        try:
            return self._ev(tree.body, ranges, strings)
        finally:
            self._ranges, self._strings = saved

    def _ev(self, n, R, S):
        if isinstance(n, ast.Constant):
            return n.value
        if isinstance(n, ast.Name):
            m = re.match(r"^__([RS])(\d+)__$", n.id)
            if m and m.group(1) == "R":
                sh, a = R[int(m.group(2))]
                return self._range(sh, a)
            if m:
                return S[int(m.group(2))].strip('"')
            if n.id.upper() in ("TRUE", "FALSE"):
                return n.id.upper() == "TRUE"
            raise XlError("#NAME?")
        if isinstance(n, ast.UnaryOp):
            v = self._ev(n.operand, R, S)
            if isinstance(n.op, ast.USub):
                return -self._num(v)
            if isinstance(n.op, ast.UAdd):
                return self._num(v)
            raise Unsupported("unary")
        if isinstance(n, ast.BinOp):
            a, b = self._ev(n.left, R, S), self._ev(n.right, R, S)
            if isinstance(n.op, ast.Add) and (isinstance(a, str) or isinstance(b, str)):
                return f"{a}{b}"
            a, b = self._num(a), self._num(b)
            try:
                if isinstance(n.op, ast.Add):
                    return a + b
                if isinstance(n.op, ast.Sub):
                    return a - b
                if isinstance(n.op, ast.Mult):
                    return a * b
                if isinstance(n.op, ast.Div):
                    return a / b
                if isinstance(n.op, ast.Pow):
                    return a ** b
            except ZeroDivisionError:
                raise XlError("#DIV/0!")
            raise Unsupported("operator")
        if isinstance(n, ast.Compare):
            a = self._ev(n.left, R, S)
            ok = True
            for op, c in zip(n.ops, n.comparators):
                b = self._ev(c, R, S)
                a0 = 0 if a is None else a
                b0 = 0 if b is None else b
                ok = ok and {ast.Eq: a0 == b0, ast.NotEq: a0 != b0, ast.Lt: a0 < b0, ast.LtE: a0 <= b0,
                             ast.Gt: a0 > b0, ast.GtE: a0 >= b0}[type(op)]
                a = b
            return ok
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            f = n.func.id.upper()
            if f == "IF":
                t = self._ev(n.args[0], R, S)
                if t:
                    return self._ev(n.args[1], R, S) if len(n.args) > 1 else True
                return self._ev(n.args[2], R, S) if len(n.args) > 2 else False
            if f == "IFERROR":
                try:
                    return self._ev(n.args[0], R, S)
                except XlError:
                    return self._ev(n.args[1], R, S)
            args = [self._ev(a, R, S) for a in n.args]
            if f == "SUM":
                return sum(_nums(args))
            if f == "AVERAGE":
                xs = list(_nums(args))
                if not xs:
                    raise XlError("#DIV/0!")
                return sum(xs) / len(xs)
            if f == "MIN":
                xs = list(_nums(args))
                return min(xs) if xs else 0
            if f == "MAX":
                xs = list(_nums(args))
                return max(xs) if xs else 0
            if f == "COUNT":
                return len(list(_nums(args)))
            if f == "ABS":
                return abs(self._num(args[0]))
            if f == "ROUND":
                return round(self._num(args[0]), int(self._num(args[1])) if len(args) > 1 else 0)
            if f == "AND":
                return all(bool(x) for x in _flat(args))
            if f == "OR":
                return any(bool(x) for x in _flat(args))
        raise Unsupported("function")

    @staticmethod
    def _num(v):
        if v is None:
            return 0
        if isinstance(v, bool):
            return int(v)
        if isinstance(v, (int, float)):
            return v
        if isinstance(v, list):
            raise XlError("#VALUE!")
        try:
            return float(v)
        except (TypeError, ValueError):
            raise XlError("#VALUE!")


FORMULA_LIMIT = 4000


def evaluate(wb, limit: int = FORMULA_LIMIT) -> Dict[str, Any]:
    """{"values": {"Sheet!B3": 40000, ...}, "errors": [{"cell", "formula", "error"}], "unsupported": n}"""
    ev = Evaluator(wb)
    values: Dict[str, Any] = {}
    errors: List[Dict[str, str]] = []
    unsupported = 0
    n = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                v = c.value
                if not (isinstance(v, str) and v.startswith("=")):
                    continue
                n += 1
                if n > limit:
                    return {"values": values, "errors": errors, "unsupported": unsupported, "truncated": True}
                ev.cache.clear()
                try:
                    r = ev.eval_formula(v, ws.title)
                    values[f"{ws.title}!{c.coordinate}"] = r
                except XlError as e:
                    errors.append({"cell": f"{ws.title}!{c.coordinate}", "formula": v[:80], "error": e.code})
                except Unsupported:
                    unsupported += 1
                except (RecursionError, ValueError, TypeError, KeyError, IndexError):
                    unsupported += 1
    return {"values": values, "errors": errors, "unsupported": unsupported}
