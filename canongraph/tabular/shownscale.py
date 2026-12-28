"""24 Dec 2026 - spreadsheets read before cells shown in thousands were stored as shown are read again.

A databook headed "USD'000" that keeps full dollars in its cells and shows them in thousands used to be
stored as full dollars under "USD k": every figure a thousand times too large. New imports are right
(`extract/workbook.format_scale`); this pass puts right what a project already holds. Once per project
(`derived/shown_scale.json`), every spreadsheet read by an older reader whose stored original uses such a
format is read again from that original, as dropping the file again would: a new version of the same
document, with its text, tables and figures. Every other spreadsheet is left exactly as it is. Nothing is
fetched, no model is asked by this pass itself, and a file that cannot be read stays as it was.

The same pass reads again a Word or PowerPoint file, or a workbook with cell comments, that holds text the
older reader left out (tracked insertions, footnotes, text boxes, speaker notes, diagrams): only a file
whose text gains something besides its page headers and footers. And a spreadsheet whose list was cut in
two where blank rows stand between its headings and its records (`split_table`), or whose first record
became its headings (`amount_in_heading`).

WHEN: like the re-check of stored calls (`calls/recheck.py`): the engine's own thread, the project quiet,
the shared turn (`idle.turn`), one project at a time with the open one first, a cursor kept, so a quit in
the middle goes on from there.
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import threading
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

_log = logging.getLogger("canongraph")

NAME = "shown_scale"
VERSION = 2                      # 2: Word and PowerPoint text the older reader left out
PASS_LIMIT = 25                  # spreadsheets READ AGAIN in one pass (looking at one costs little)
POLL_S = 60.0
MAX_BYTES = 200_000_000
_PARSERS = ("openpyxl", "cg-xlsb", "cg-xls", "python-docx", "python-pptx")
_EXTS = (".xlsx", ".xlsm", ".xlsb", ".xls", ".xlt", ".docx", ".docm", ".dotx", ".pptx", ".pptm")
_WATCH: Dict[str, Any] = {}


def uses_scaled_format(data: bytes, name: str) -> bool:
    """Does any number in this spreadsheet have a format that divides what it shows? An .xlsx says
    in one small part which formats exist; only when one of them divides is the workbook read."""
    from ..extract import from_bytes
    from ..extract.workbook import format_scale
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            part = next((n for n in z.namelist() if n.lower() == "xl/styles.xml"), None)
            if part is not None:
                import html
                codes = re.findall(rb'formatCode="([^"]*)"', z.read(part))
                if not any(format_scale(html.unescape(c.decode("utf-8", "ignore"))) != 1 or
                           format_scale(html.unescape(c.decode("utf-8", "ignore")), negative=True) != 1
                           for c in codes):
                    return False
    except (zipfile.BadZipFile, KeyError, OSError, RuntimeError):
        pass                             # an .xls is not a zip: read below
    return bool((from_bytes(data, name).meta or {}).get("cells_shown_scaled"))


def gains_text(data: bytes, name: str, stored: Optional[str]) -> bool:
    """Does reading this file now give a line its stored text lacks?"""
    from ..extract import from_bytes
    if os.path.splitext(name)[1].lower() in (".xlsx", ".xlsm"):
        try:                             # a large workbook is not read to learn it has no comments
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if not any(re.match(r"xl/(?:threaded)?comments", n, re.IGNORECASE) for n in z.namelist()):
                    return False
        except (zipfile.BadZipFile, OSError):
            return False
    elif not name.lower().endswith((".docx", ".docm", ".dotx", ".pptx", ".pptm")):
        return False
    had = {" ".join(ln.split()) for ln in str(stored or "").split("\n")}
    return any(ln not in had and not ln.startswith(("[header] ", "[footer] "))
               for ln in (" ".join(x.split()) for x in from_bytes(data, name).text.split("\n")) if ln)


def split_table(tables: List[Dict[str, Any]]) -> bool:
    """Do the stored tables show one list cut in two: a heading (nearly) alone, and below it in the same
    columns a table whose "headings" are its first record ("2026", "Alder Foods", "500000")?"""
    from .extract import period_of
    from .model import parse_cell

    def cols(t):
        m = re.fullmatch(r"([A-Z]+)\d+:([A-Z]+)\d+", str(t.get("range") or ""))
        return tuple((len(x), x) for x in m.groups()) if m else None

    def record(t) -> bool:
        labels = [str(c.get("label") or "") for c in t["columns"]]
        return len(labels) >= 3 and any(parse_cell(x)[1] in ("int", "real") and not period_of(x) for x in labels)
    for a in tables:
        for b in tables:
            if a is not b and a.get("sheet") and a.get("sheet") == b.get("sheet") and int(a.get("row_count") or 0) <= 3 \
                    and int(a.get("header_row") or 0) < int(b.get("header_row") or 0) and cols(a) and cols(b) \
                    and cols(a) == cols(b) and record(b):
                return True
    return False


def amount_in_heading(tables: List[Dict[str, Any]]) -> bool:
    """Does a stored table have a round amount for a heading ("BASELINE 200000")? The older reader took
    200000 for a year and month, and the first record for a row of headings."""
    for t in tables:
        for c in t["columns"]:
            m = re.search(r"(?:^|\s)((?:19|20)\d\d|2100)(\d\d)(?:\d\d)?$", str(c.get("label") or ""))
            if m and not 1 <= int(m.group(2)) <= 12:
                return True
    return False


def _misread(tables: List[Dict[str, Any]]) -> bool:
    return split_table(tables) or amount_in_heading(tables)


def _state(store) -> Dict[str, Any]:
    from .. import derived
    got = derived.load_any(store, NAME)
    st = {"version": None, "cursor": None, "again": 0}
    if got and isinstance(got[1], dict):
        st.update({k: got[1][k] for k in st if k in got[1]})
    return st


def project_due(name: str) -> bool:
    """Read from the project's state file, without opening the project."""
    try:
        from ..profile import resolve_read_profile
        p = Path(resolve_read_profile(name).data_dir) / "derived" / f"{NAME}.json"
    except Exception:  # noqa: BLE001
        return False
    try:
        return (json.loads(p.read_text(encoding="utf-8")).get("view") or {}).get("version") != VERSION
    except (OSError, ValueError, AttributeError):
        return True


def _candidates(store) -> List[str]:
    from ..extract import office
    out = []
    for d in store.current_documents():
        if os.path.splitext(d["doc_id"])[1].lower() not in _EXTS:
            continue
        vs = store.document_versions(d["doc_id"])
        v = vs[-1] if vs else {}
        if v.get("asset_id") and v.get("parser") in _PARSERS and \
                office.parser_is_stale(v.get("parser"), v.get("parser_version")):
            out.append(d["doc_id"])
    return sorted(out)


def check_project(S, limit: int = PASS_LIMIT, stop=None) -> Dict[str, Any]:
    """One pass over the open (bound) project. {looked, again, done}."""
    from .. import derived, idle
    from ..calls import notcall, recheck
    from . import service as TS
    store = S._store()
    st = _state(store)
    if st["version"] == VERSION:
        return {"looked": 0, "again": 0, "done": True}
    looked = again = 0
    done = True
    for doc_id in _candidates(store):
        if st["cursor"] is not None and doc_id <= st["cursor"]:
            continue
        if again >= limit or (stop is not None and stop()) or idle.busy_reason(S):
            done = False
            break
        looked += 1
        try:
            data = recheck._original(S, doc_id, MAX_BYTES)
            name = os.path.basename(doc_id)
            sheet = not name.lower().endswith((".docx", ".docm", ".dotx", ".pptx", ".pptm"))
            if data and ((sheet and (_misread(TS.list_tables(store, doc_id)) or uses_scaled_format(data, name))) or gains_text(
                    data, name, None if sheet else (store.get_document(doc_id) or {}).get("text"))):
                tok = recheck._as_app()
                try:
                    res = notcall._ingest(S, name, doc_id, data)
                finally:
                    S._REQUEST_ACTOR.reset(tok)
                again += bool(res.get("extracted"))
        except Exception:  # noqa: BLE001 - one file never stops the pass; it stays as it was
            _log.warning("a file could not be read again", exc_info=True)
        st["cursor"] = doc_id
        derived.save(store, NAME, (0,), st)
    st["again"] += again
    if done:
        st.update(version=VERSION, cursor=None)
    derived.save(store, NAME, (0,), st)
    if again:
        _log.info("%d files were read again by the newer readers", again)
    return {"looked": looked, "again": again, "done": done}


def run_once(S, stop=None) -> Dict[str, Any]:
    from .. import idle
    from ..calls import recheck
    if idle.busy_reason(None) is not None:
        return {"did": None, "reason": "busy"}
    for name in recheck.project_order(S):
        if not project_due(name):
            continue
        tk = idle.turn("figures", S)
        if tk is None:
            return {"did": None, "reason": "waiting"}
        try:
            with S._bind_profile(name):
                out = check_project(S, stop=stop)
        finally:
            tk.release()
        return {"did": name, **out}
    return {"did": None, "reason": "idle"}


def watch(S) -> None:
    """The desktop engine's scheduler: one thread, a look every POLL_S."""
    if _WATCH.get("thread"):
        return
    stop = threading.Event()

    def loop() -> None:
        from .. import bgpriority
        bgpriority.mark()
        bgpriority.never_create()
        while not stop.wait(POLL_S):
            try:
                if run_once(S, stop=stop.is_set).get("reason") == "idle":
                    return               # every project is done: nothing more to look at in this run
            except Exception:  # noqa: BLE001 - try again next time
                _log.debug("reading spreadsheets again", exc_info=True)
    _WATCH["stop"] = stop
    _WATCH["thread"] = threading.Thread(target=loop, name="cg-shown-scale", daemon=True)
    _WATCH["thread"].start()


def stop_watch(wait: float = 5.0) -> None:
    t, ev = _WATCH.pop("thread", None), _WATCH.pop("stop", None)
    if ev is not None:
        ev.set()
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(wait)
