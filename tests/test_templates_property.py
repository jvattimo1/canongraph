"""Many small random workbooks, filled with random rows: every figure in a saved file must be what the
new rows add up to, or the fill must say it is not ok. The expected figures are worked out in plain
Python; the saved formulas are computed by a small evaluator of its own. Fixed seed, invented data."""
import random
import re

import pytest

openpyxl = pytest.importorskip("openpyxl")

from openpyxl.formula.tokenizer import Tokenizer  # noqa: E402
from openpyxl.utils import get_column_letter as col, range_boundaries  # noqa: E402
from openpyxl.workbook.defined_name import DefinedName  # noqa: E402
from openpyxl.worksheet.table import Table  # noqa: E402

from canongraph.templates import fill as FILL  # noqa: E402


class V(list):
    """The cells of a range; arithmetic and comparisons go cell by cell, as inside SUMPRODUCT."""

    def _each(self, other, op):
        other = other if isinstance(other, list) else [other] * len(self)
        return V(op(a or 0, b or 0) for a, b in zip(self, other))

    def __mul__(self, o):
        return self._each(o, lambda a, b: a * b)

    def __gt__(self, o):
        return self._each(o, lambda a, b: a > b)


def _nums(args):
    for a in args:
        for x in a if isinstance(a, list) else [a]:
            if isinstance(x, (int, float)) and not isinstance(x, bool):
                yield x


def _matches(x, want):
    if isinstance(want, str) and want.startswith(">"):
        return isinstance(x, (int, float)) and x > float(want[1:])
    return x == want


FUNCS = {
    "SUM": lambda *a: sum(_nums(a)), "COUNT": lambda *a: len(list(_nums(a))),
    "COUNTA": lambda *a: sum(x is not None for x in a[0]),
    "AVERAGE": lambda *a: sum(_nums(a)) / len(list(_nums(a))) if list(_nums(a)) else None,
    "MAX": lambda *a: max(_nums(a), default=0), "MIN": lambda *a: min(_nums(a), default=0),
    "SUMPRODUCT": lambda a: sum(a), "ROUND": lambda x, n: round(x, int(n)),
    "COUNTIF": lambda r, w: sum(_matches(x, w) for x in r),
    "SUMIF": lambda r, w, s=None: sum(y or 0 for x, y in zip(r, r if s is None else s) if _matches(x, w)),
}


def evaluate(wb, sheet, formula):
    def cell(sh, r, c):
        v = wb[sh].cell(r, c).value
        return evaluate(wb, sh, v) if isinstance(v, str) and v.startswith("=") else v

    def area(sh, ref):
        c1, r1, c2, r2 = range_boundaries(ref.replace("$", ""))
        r1, r2 = r1 or 1, r2 or wb[sh].max_row
        got = V(cell(sh, r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1))
        return got if ":" in ref else got[0]

    env = {"area": area, **FUNCS}
    out = []
    for t in Tokenizer(formula).items:
        if t.type == "FUNC":
            out.append(t.value)                             # "SUM(" and ")"
        elif t.type == "OPERAND" and t.subtype == "RANGE":
            prefix, _bang, ref = t.value.rpartition("!")
            sh = prefix.strip("'") or sheet
            table = re.fullmatch(r"(\w+)\[(.+)\]", ref)
            if table:
                sh, tab = next((s.title, s.tables[table[1]]) for s in wb if table[1] in s.tables)
                c1, r1, _c2, r2 = range_boundaries(tab.ref)
                c = c1 + [wb[sh].cell(r1, c1 + i).value for i in range(10)].index(table[2])
                ref = f"{col(c)}{r1 + 1}:{col(c)}{r2}"
            elif ref in wb.defined_names:
                sh, ref = wb.defined_names[ref].attr_text.split("!")
            out.append(f"area({sh!r}, {ref!r})")
        elif t.type == "OPERATOR-INFIX":
            out.append({"=": "==", "^": "**", "<>": "!="}.get(t.value, t.value))
        else:
            out.append(t.value)
    try:
        return eval("".join(out), env)                      # noqa: S307 - formulas this file wrote
    except ZeroDivisionError:
        return None
    except NameError:
        return "a function that cannot be followed"


ODD = ("plus", "index", "offset", "part")                   # written so they cannot follow new rows


def make(rng, path):
    """A workbook and what each of its figures means: {(sheet, label): function of the new rows}."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    wide, had = rng.randint(2, 6), rng.randint(1, 4)
    total, share = rng.random() < 0.6, wide > 2 and rng.random() < 0.5
    head = ["Item"] + [f"N{j}" for j in range(1, wide)]
    if share:
        head[-1] = "Share"
    if wide - share > 2 and rng.random() < 0.15:
        head[2] = head[1]                                   # two columns under one heading
    ws.append(head)
    last = had + 1
    for i in range(had):
        row = [f"S{i}"] + [rng.randint(1, 90) for _ in range(wide - 1)]
        if share:
            row[-1] = f"=B{i + 2}/B${last + 1}" if total else f"=B{i + 2}/SUM(B$2:B${last})"
        ws.append(row)
    ws.add_table(Table(displayName="T1", ref=f"A1:{col(wide)}{last}"))
    means = {}
    span = f"B2:B{last}"
    b = lambda rows: [r[1] for r in rows]  # noqa: E731
    if total:
        ws.append(["Total", f"=SUM({span})"])
        means["Data", "Total"] = lambda rows: sum(b(rows))
    if rng.random() < 0.4:
        wb.defined_names["costs"] = DefinedName("costs", attr_text=f"Data!$B$2:$B${last}")
    named = "costs" in wb.defined_names
    pool = {
        "sum": (f"=SUM(Data!{span})", lambda r: sum(b(r))),
        "count": (f"=COUNT(Data!{span})", lambda r: len(r)),
        "counta": (f"=COUNTA(Data!A2:A{last})", lambda r: len(r)),
        "max": (f"=MAX(Data!{span})", lambda r: max(b(r), default=0)),
        "mean": (f"=ROUND(AVERAGE(Data!{span}),4)", lambda r: round(sum(b(r)) / len(r), 4) if r else None),
        "big": (f'=SUMIF(Data!{span},">40")', lambda r: sum(x for x in b(r) if x > 40)),
        "weighted": (f"=SUMPRODUCT((Data!{span}>40)*Data!{span})", lambda r: sum(x for x in b(r) if x > 40)),
        "column": ("=SUM(Data!B:B)" + ("-SUM(Data!B:B)/2" if total else ""), None),
        "structured": ("=SUM(T1[N1])" if wide > 2 or not share else f"=SUM(Data!{span})", lambda r: sum(b(r))),
        "named": ("=SUM(costs)" if named else f"=MIN(Data!{span})",
                  lambda r: sum(b(r)) if named else min(b(r), default=0)),
        "plus": ("=" + "+".join(f"Data!B{i}" for i in range(2, last + 1)), lambda r: sum(b(r))),
        "index": (f"=SUM(INDEX(Data!B:B,2):INDEX(Data!B:B,{last}))", lambda r: sum(b(r))),
        "offset": (f"=SUM(OFFSET(Data!B2,0,0,{had},1))", lambda r: sum(b(r))),
        "part": (f"=SUM(Data!B2:B{max(2, last - 1)})", lambda r: sum(b(r))),
    }
    if rng.random() < 0.6:
        other = wb.create_sheet("Other")
        kinds = rng.sample(sorted(pool), rng.randint(1, 3))
        if rng.random() < 0.7:
            kinds = [k for k in kinds if k not in ODD]
        for i, k in enumerate(kinds, 1):
            other.append([k, pool[k][0]])
            means["Other", k] = pool[k][1]
    if total and rng.random() < 0.3:
        ws.append(["Twice", f"=B{last + 1}*2"])
        means["Data", "Twice"] = lambda rows: 2 * sum(b(rows))
    if rng.random() < 0.2:
        ws.append([None])
        top = ws.max_row + 1
        ws.append(["Item2", "M"])
        ws.append(["x", 5])
        ws.append(["y", 6])
        ws.append(["Total2", f"=SUM(B{top + 1}:B{top + 2})"])
        ws.add_table(Table(displayName="T2", ref=f"A{top}:B{top + 2}"))
        means["Data", "Total2"] = lambda rows: 11
    if ("Other", "column") in means:            # a whole column also takes in whatever else the column holds
        extra = 22 if ("Data", "Total2") in means else 0
        times = 1 + total + 2 * (("Data", "Twice") in means)
        means["Other", "column"] = lambda rows: (times * sum(b(rows)) + extra) / (2 if total else 1) \
            if total else sum(b(rows)) + extra
    wb.save(path)
    return had, wide, share, total, head, means


# what a total sent with the rows might be called; the last two are ordinary names
LABELS = ["Total", "Total USD", "TOTAL EUR", "Total 2026", "Total of above", "Overall total", "Sum", "All",
          "Grand total:", "Subtotal", None, "Everything", "V0"]


def send(rng, wide, share, total, head):
    rows, shown = [], []
    for i in range(rng.randint(1, 8)):
        row = [f"V{i}"] + [rng.randint(1, 90) for _ in range(wide - 1)]
        if share:
            row[-1] = None
        shown.append(row)
        if rng.random() < 0.06:
            row[0] = "Total"                                # a vendor that happens to be called so
        form = rng.random()
        if form < 0.15:
            rows.append(dict(zip(head[:wide - share], row)))
        elif form < 0.25 and share:
            rows.append(row[:-1])
        else:
            rows.append(row)
    if rng.random() < 0.3:                                  # a total sent with the rows: never a row of its own
        label = rng.choice(LABELS)
        if label in (None, "Everything", "V0") and (not total or len(shown) < 2):
            label = "Total"             # under an ordinary name, only a template that totals can tell
        figures = [sum(r[j] for r in shown) for j in range(1, wide - share)]
        at = len(rows) if rng.random() < 0.7 else rng.randint(0, len(rows))
        if label not in (None, "Everything", "V0") and rng.random() < 0.3:
            figures[0] += rng.randint(1, 9)                 # a wrong total
        elif at < len(rows):
            figures = [sum(r[j] for r in shown[:at]) for j in range(1, wide - share)]
            if label in (None, "Everything", "V0") or not at:
                at = len(rows)
                figures = [sum(r[j] for r in shown) for j in range(1, wide - share)]
        if label in ("Total", "All", "Sum") and at < len(rows) \
                and figures != [sum(r[j] for r in shown[:at]) for j in range(1, wide - share)]:
            shown.insert(at, [label, *figures] + ([None] if share else []))     # a vendor of that name
        rows.insert(at, [label, *figures])
    return rows, shown


def test_every_filled_workbook_is_right_or_says_it_is_not(tmp_path):
    rng = random.Random(24122026)
    right = refused = 0
    wrong = []
    for case in range(200):
        path, out = str(tmp_path / f"{case}.xlsx"), str(tmp_path / f"{case}o.xlsx")
        had, wide, share, total, head, means = make(rng, path)
        rows, shown = send(rng, wide, share, total, head)
        fields = [("table:T1", {"rows": rows})]
        inside = rng.random() < 0.1
        if inside:                                          # a single cell of the table, sent as well
            fields.insert(rng.randint(0, 1), (f"Data!B{rng.randint(2, had + 1)}", 777))
        rep, _ = FILL.fill(path, "xlsx", {"fields": dict(fields)}, out, None)
        assert not (inside and rep["ok"]), (case, fields, rep)
        if not rep["ok"]:
            refused += 1
            continue
        right += 1
        wb = openpyxl.load_workbook(out)
        ws = wb["Data"]
        _x, top, _y, end = range_boundaries(ws.tables["T1"].ref)
        data = [[ws.cell(r, c).value for c in range(1, wide + 1)] for r in range(top + 1, end + 1)]
        kept = [r for r in data if r[0] is not None]
        if [r[:wide - share] for r in kept] != [r[:wide - share] for r in shown]:
            wrong.append((case, "rows", kept, shown))
        whole = sum(r[1] for r in shown)
        if share:
            for i, r in enumerate(kept):
                got = evaluate(wb, "Data", r[-1]) if r[-1] else None
                if got is None or abs(got - shown[i][1] / whole) > 1e-9:
                    wrong.append((case, "share", r[-1], got))
        for (sheet, label), meant in means.items():
            if label in ODD and len(shown) <= had:
                continue                                     # nothing moved: the template's own formula stands
            below = end + 1 if sheet == "Data" else 1       # a vendor may be called "Total" too
            formula = next(row[1].value for row in wb[sheet].iter_rows(min_row=below) if row[0].value == label)
            got, want = evaluate(wb, sheet, formula), meant(shown)
            if got != want and (not isinstance(got, (int, float)) or want is None or abs(got - want) > 1e-9):
                wrong.append((case, sheet, label, formula, got, want))
    print("right", right, "refused", refused)
    assert not wrong, wrong[:5]
    assert right >= 90 and refused >= 20, (right, refused)     # neither all refused nor all waved through
