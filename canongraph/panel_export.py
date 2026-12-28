"""cg144 "Send to": write a panel's rows to a file the person can open in Excel (.xlsx) or any
spreadsheet (.csv).

It reuses the way the app already hands a person a built file: the file goes in the project's
`outputs/` folder (the same place `template_fill` writes) and is recorded as an `output_built` event
(`templates/outputs.py`) listing the documents the rows came from, so the Outputs list says when it
is out of date and `POST /v1/outputs/open` opens it or shows it in Finder. Nothing new writes files.

Rules: the panel is run fresh; a run with `problems` (or a withheld panel) is refused, never written
half-way; rows are the ones the panel itself drew (it caps them at 500). Every row carries its
source (document + place). A figure is a real number (or date) cell, never text; a currency figure
names the panel's currency CODE in the column heading and invents no symbol. Text that a
spreadsheet would run as a formula (starts with = + - @ tab or CR) is stored as plain text."""
from __future__ import annotations

import csv
import datetime as _dt
import io
import os
import re
from typing import Any, Dict, List, Optional, Tuple

FORMATS = ("xlsx", "csv")
SOURCE = "Source"
_DANGER = ("=", "+", "-", "@", "\t", "\r")
_STATE = {"fresh": "Up to date", "stale": "Out of date: a document changed",
          "maybe": "Might be out of date: a document changed", "unrun": "Not run yet",
          "edited": "Out of date: its saved script changed", "unknown": "Not checked"}
_ISO_DAY = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?$")
_SHEET_BAD = re.compile(r"[\[\]:*?/\\]")


class ExportError(ValueError):
    def __init__(self, msg: str, code: str = "bad_request"):
        super().__init__(msg)
        self.code = code


# ── columns ──────────────────────────────────────────────────────────────────────────────────

def columns(display: Dict[str, Any]) -> List[Dict[str, Any]]:
    """[{key, header, format, currency}] for a display: the table's own columns, else the keys the
    display names (with the label the display gives them where it gives one)."""
    o, t = display["options"], display["type"]
    if t == "table":
        return [{"key": c["key"], "header": c["label"], "format": c.get("format"),
                 "currency": c.get("currency")} for c in o["columns"]]
    if t == "list":
        out = [{"key": o["title"], "header": o["title"]}]
        if o.get("detail"):
            out.append({"key": o["detail"], "header": o["detail"]})
        return out
    if t == "number":
        return [{"key": o["value"], "header": o["label"], "format": o.get("format"),
                 "currency": o.get("currency")}]
    if t == "chart":
        return [{"key": o["x"], "header": o["x"]}] + [
            {"key": y, "header": y, "format": o.get("format", "number"), "currency": o.get("currency")}
            for y in o["y"]]
    if t == "timeline":
        return [{"key": o["date"], "header": o["date"], "format": "date"},
                {"key": o["label"], "header": o["label"]}]
    return [{"key": o["label"], "header": o["label"]}, {"key": o["done"], "header": o["done"]}]


def _header(c: Dict[str, Any]) -> str:
    h = str(c["header"])
    return f"{h} ({c['currency']})" if c.get("format") == "currency" and c.get("currency") else h


def source_text(cite: Optional[Dict[str, Any]]) -> str:
    """"Harbor review.pdf, p. 4": the document and where in it, as the app shows it."""
    if not cite or not cite.get("doc_id"):
        return ""
    doc = str(cite["doc_id"])
    doc = os.path.basename(doc.rstrip("/")) or doc
    loc = cite.get("locator")
    where = str(loc) if loc not in (None, "") else (
        f"p. {cite['page']}" if cite.get("page") not in (None, "") else "")
    return doc + (", " + where if where else "")


def guard(s: str) -> str:
    """CSV: a text a spreadsheet would run as a formula gets a leading apostrophe-free marker the
    standard way (OWASP): a single quote in front, so it opens as the same visible text."""
    return "'" + s if s and s[0] in _DANGER else s


# ── cells ────────────────────────────────────────────────────────────────────────────────────

def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def _fractions(cols: List[Dict[str, Any]], rows: List[List[Any]]) -> None:
    """A percent column has one unit, as the screen reads it (lib/panels.ts percentPoints): any value
    above 1 in size means the column is in percent points, else it holds fractions. Every percent is
    turned into a fraction here."""
    for j, c in enumerate(cols):
        if c.get("format") == "percent" and any(_is_num(r[j]) and abs(r[j]) > 1 for r in rows):
            for r in rows:
                if _is_num(r[j]):
                    r[j] = r[j] / 100.0


def _date_of(v: Any) -> Optional[_dt.date]:
    if isinstance(v, str):
        m = _ISO_DAY.match(v.strip())
        if m:
            try:
                return _dt.date(int(m[1]), int(m[2]), int(m[3]))
            except ValueError:
                return None
    return None


def csv_cell(v: Any, c: Dict[str, Any]) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "Yes" if v else "No"
    if _is_num(v):
        if c.get("format") == "percent":
            return _numtext(round(v * 100, 6)) + "%"
        return _numtext(v)
    return guard(str(v))


def _numtext(v: float) -> str:
    if isinstance(v, int):
        return str(v)
    return ("%.10g" % v)


def table(run: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[str], List[List[Any]]]:
    """(columns, headers, rows) where each row is the raw cell values then the source text."""
    cols = columns(run["display"])
    headers = [_header(c) for c in cols] + [SOURCE]
    rows = [[r["cells"].get(c["key"]) for c in cols] + [source_text(r.get("cite"))] for r in run["rows"]]
    _fractions(cols, rows)
    return cols, headers, rows


# ── writers ──────────────────────────────────────────────────────────────────────────────────

def write_csv(run: Dict[str, Any], dest: str) -> int:
    cols, headers, rows = table(run)
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow([guard(h) for h in headers])
    for r in rows:
        w.writerow([csv_cell(v, c) for v, c in zip(r[:-1], cols)] + [guard(r[-1])])
    with open(dest, "w", encoding="utf-8-sig", newline="") as f:   # BOM: Excel reads UTF-8
        f.write(buf.getvalue())
    return len(rows)


def _put_text(cell, s: str, bold: bool = False) -> None:
    cell.value = s
    if s and s[0] in _DANGER:
        cell.data_type = "s"            # stored as a string, never parsed as a formula
    if bold:
        from openpyxl.styles import Font
        cell.font = Font(bold=True)


def _sheet_name(title: str) -> str:
    s = _SHEET_BAD.sub(" ", title or "").strip().strip("'")[:31].strip()
    return s or "Panel"


def write_xlsx(run: Dict[str, Any], dest: str, about: List[Tuple[str, str]]) -> int:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    cols, headers, rows = table(run)
    wb = Workbook()
    ws = wb.active
    ws.title = _sheet_name(run.get("title") or run.get("name") or "")
    _put_text(ws.cell(row=1, column=1), str(run.get("title") or run.get("name") or ""))
    ws.cell(row=1, column=1).font = Font(bold=True, size=14)
    hr = 3
    for j, h in enumerate(headers, 1):
        _put_text(ws.cell(row=hr, column=j), h, bold=True)
    for i, r in enumerate(rows, hr + 1):
        for j, v in enumerate(r, 1):
            cell = ws.cell(row=i, column=j)
            c = cols[j - 1] if j <= len(cols) else {}
            fmt = c.get("format")
            if v is None:
                continue
            if isinstance(v, bool):
                cell.value = v
            elif _is_num(v):
                if fmt == "percent":
                    cell.value, cell.number_format = v, "0.0%"
                elif fmt == "currency":
                    cell.value, cell.number_format = v, "#,##0.00"
                elif fmt == "number":
                    cell.value, cell.number_format = v, "#,##0.00" if isinstance(v, float) else "#,##0"
                else:
                    cell.value = v
            elif fmt == "date" and _date_of(v):
                cell.value, cell.number_format = _date_of(v), "yyyy-mm-dd"
            else:
                _put_text(cell, str(v))
    ws.freeze_panes = ws.cell(row=hr + 1, column=1)
    for j, h in enumerate(headers, 1):
        width = max([len(str(h))] + [len(str(r[j - 1])) for r in rows[:200] if r[j - 1] is not None])
        ws.column_dimensions[get_column_letter(j)].width = min(60, max(10, width + 2))
    ab = wb.create_sheet("About")
    for i, (k, v) in enumerate(about, 1):
        _put_text(ab.cell(row=i, column=1), k, bold=True)
        _put_text(ab.cell(row=i, column=2), v)
    ab.column_dimensions["A"].width = 18
    ab.column_dimensions["B"].width = 90
    wb.save(dest)
    return len(rows)


# ── the export ───────────────────────────────────────────────────────────────────────────────

def _about(run: Dict[str, Any], project: str, rows: int) -> List[Tuple[str, str]]:
    out = [("Panel", str(run.get("title") or run.get("name") or "")),
           ("Project", project),
           ("Panel ran", str(run.get("ran_at") or "")),
           ("State", _STATE.get(run.get("state"), str(run.get("state") or ""))),
           ("Rows", str(rows) + (" (the panel's limit; there are more)" if run.get("truncated") else "")),
           ("Exported", _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")),
           ("Sources", "Figures come from the project's documents. The Source column lists the document "
                    "and the place in it each row was read from.")]
    for n in run.get("notes") or []:
        out.append(("Note", str(n)))
    if run.get("uncited_rows"):
        out.append(("Note", f"{run['uncited_rows']} row(s) have no source document."))
    return out


def _sources(store, run: Dict[str, Any]) -> List[Dict[str, str]]:
    seen: Dict[str, Dict[str, str]] = {}
    for r in run["rows"]:
        did = (r.get("cite") or {}).get("doc_id")
        if not did or did in seen:
            continue
        try:
            if store.get_document(did) is None:
                continue
            vs = store.document_versions(did)
        except Exception:  # noqa: BLE001
            continue
        e = {"doc_id": did}
        if vs:
            e["version_id"] = vs[-1]["document_version_id"]
        seen[did] = e
    return list(seen.values())


def export(S, name: str, fmt: str, run: Optional[Dict[str, Any]] = None,
           outputs_dir: Optional[str] = None) -> Dict[str, Any]:
    """Run the panel and write it. Returns {file, output, format, rows, truncated, state, recorded}
    or raises ExportError with a sentence for the person. `run` is for tests; `outputs_dir` too."""
    from . import panels as _pn
    from .templates import outputs as OUT, service as SV
    fmt = str(fmt or "").lower()
    if fmt not in FORMATS:
        raise ExportError(f"the format must be one of {', '.join(FORMATS)}")
    refusal = S._data_write_refusal("panel_export")
    if refusal:
        raise ExportError(refusal["error"], refusal.get("reason") or "forbidden")
    if run is None:
        run = _pn.run(S, name)
    if run.get("error"):
        raise ExportError(run["error"], run.get("code") or "bad_request")
    if run.get("state") == "withheld" or run.get("problems"):
        why = " ".join(run.get("problems") or []) or "this panel is withheld"
        raise ExportError(f"Nothing was exported: {why}", "not_exportable")
    if not run.get("rows"):
        raise ExportError("Nothing was exported: the panel has no rows yet.", "not_exportable")
    ctx = SV.server_ctx()
    folder = outputs_dir or ctx.outputs_dir
    if not folder:
        raise ExportError("no project is open to keep the file in", "no_project")
    os.makedirs(folder, exist_ok=True)
    from .templates import store as TS
    base = TS.slug(run.get("title") or name) or TS.slug(name) or "panel"
    dest = SV._unique_path(folder, base, "." + fmt)
    try:
        if fmt == "csv":
            n = write_csv(run, dest)
        else:
            try:
                project = str(S._resolved().name)
            except Exception:  # noqa: BLE001
                project = ""
            n = write_xlsx(run, dest, _about(run, project, len(run["rows"])))
    except OSError as exc:
        if os.path.exists(dest):
            os.unlink(dest)
        raise ExportError(f"the file could not be written: {exc.strerror or type(exc).__name__}", "write_failed")
    res: Dict[str, Any] = {"file": os.path.basename(dest), "output": dest, "format": fmt, "rows": n,
                           "truncated": bool(run.get("truncated")), "state": run.get("state"),
                           "folder": folder}
    if ctx.store is not None and outputs_dir is None:
        oid = "o" + __import__("hashlib").sha1((dest + str(__import__("time").time())).encode()).hexdigest()[:8]
        try:
            OUT.record(ctx.store, ctx.actor, template=f"panel: {run.get('name') or name}", kind=fmt,
                       file=os.path.basename(dest), sources=_sources(ctx.store, run),
                       citations=sum(1 for r in run["rows"] if r.get("cite")),
                       validation={"ok": True}, output_id=oid)
            res["recorded"] = oid
        except Exception as exc:  # noqa: BLE001 - the file is written; say the record failed
            res["warning"] = f"written, but could not record it: {type(exc).__name__}"
    return res
