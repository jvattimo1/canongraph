"""The ledger on the agent's slim surface (no new tool: the seven-tool budget holds):

    remember(text, kind=..., about, cite, project, p, by)   writes a ledger line / evidence / verdict /
                                                            outcome / drop / undo (kind=note, the
                                                            default, is the old searchable note)
    read(doc="@ledger", at=...)                             the ledger: the session-start view by
                                                            default; at=<project> | <line id> |
                                                            "history" | "calibration"
    the server's instructions                               a short head of the ledger at initialize
                                                            (Claude Code keeps 4,096 characters)

Off by default until the eval shows it helps; `CG_LEDGER=on` turns it on (the surface is then exactly the cg60/cg61 one).
"""
from __future__ import annotations

import os
import re
import threading
from typing import Any, Dict, List, Optional, Union

from . import consolidate as CO
from . import render as R
from . import service as SV
from .fold import current, read_events, undone_ops
from .session import anchor, session_id, shared_lessons

LEDGER_DOC = "@ledger"


def enabled() -> bool:
    return os.getenv("CG_LEDGER", "off").strip().lower() not in ("off", "0", "false", "no")


def _S():
    from .. import server
    return server


def _doc_version(store):
    def f(doc_id: str) -> Optional[str]:
        try:
            vs = store.document_versions(doc_id)
        except Exception:  # noqa: BLE001
            return None
        return vs[-1]["document_version_id"] if vs else None
    return f


def _resolver(store):
    from ..slim import _resolve_doc

    def f(ref: str):
        return _resolve_doc(store, ref)
    return f


def server_ctx() -> SV.Ctx:
    S = _S()
    s = S._store()

    def after() -> None:
        try:
            s.apply_incremental(floor=S._demote_floor())
        except Exception:  # noqa: BLE001 - the event is in the log; the watermark catches up later
            pass
    return SV.Ctx(store=s, actor=S._actor(), session=session_id(), origin="agent",
                  resolve_doc=_resolver(s), doc_version=_doc_version(s), after_write=after)


def _root(r) -> Optional[str]:
    return getattr(r, "root", None) or getattr(r, "data_dir", None)


def _since_text(S, store) -> str:
    r = S._resolved()
    prev = anchor(_root(r), int(store.head_event_id()))
    if prev is None:
        return "This is the first session on this memory (or its first with the ledger)."
    from .. import slim
    try:
        txt = slim.what_changed(since=str(prev))
    except Exception as e:  # noqa: BLE001
        return f"what_changed failed ({type(e).__name__}); call what_changed."
    return re.sub(r"\n\(next time: since=\d+\)\s*$", "", txt).strip()


def _mirror_text(S, store):
    """The document as the read tool shows it (the cg63 mirror), for the quote check."""
    def f(doc_id: str) -> str:
        from .. import mirror
        m = mirror.get(store, S._asset_store(), getattr(S._resolved(), "data_dir", None), doc_id,
                       write=False)
        return "\n".join(m.shown(u.text) for u in m.units) if m else ""
    return f


def read_ledger(at: Optional[str] = None) -> str:
    S = _S()
    s = S._store()
    led = current(s)
    a = str(at or "").strip()
    if a.casefold() == "history":
        evs = read_events(s)
        return R.render_history(evs, undone=undone_ops(evs))
    if a.casefold() in ("calibration", "forecasts"):
        return R.render_calibration(led)
    if a.casefold() == "projects":
        return R.render_projects(led)
    flags = CO.flags(s, led, mirror_text=_mirror_text(S, s))
    if a.casefold() == "how":
        r = S._resolved()
        return R.render_how(led, flags=flags, shared=shared_lessons(getattr(r, "name", None), led))
    if a and re.fullmatch(r"[a-z][0-9a-f]{4,16}", a) and a in led.entries:
        return R.render_line(led, a, flags) or f"no ledger line {a}."
    r = S._resolved()
    if a:
        got = R.render_project(led, a, flags=flags)
        if got is not None:
            return got
        projects = sorted({e.get("project") or "(no project)" for e in led.active()})
        return (f'no project or line "{a}" in the ledger. Projects: ' + (", ".join(projects) or "none")
                + '. at="how" | "projects" | "history" | "calibration" | a line id also work.')
    since = _since_text(S, s)
    text = R.render(led, memory=getattr(r, "name", ""), flags=flags, since=since,
                    shared=shared_lessons(getattr(r, "name", None), led), session=session_id())
    try:
        from .. import recallcheck
        extra = recallcheck.session_line(S)
    except Exception:  # noqa: BLE001
        extra = None
    return text + ("\n" + extra if extra else "")


def remember(text: str, kind: str = "note", about: Optional[str] = None,
             cite: Optional[Union[str, List[str]]] = None, project: Optional[str] = None,
             p: Optional[float] = None, by: Optional[str] = None, title: Optional[str] = None) -> str:
    """The slim `remember` with the ledger: kind=note (default) saves a searchable note document;
    the other kinds write the project ledger (see read(doc="@ledger"))."""
    from .. import slim
    k = str(kind or "note").strip().lower()
    if k in ("note", ""):
        return slim.remember(text, title)
    slim.saved_something()          # a ledger line is a save too: no reminder after it
    S = _S()
    refusal = S._data_write_refusal("remember")
    if refusal is not None:
        return f"not saved: {refusal['error']}"
    try:
        ok, msg, _data = SV.record(server_ctx(), k, text, about=about, cite=cite, project=project,
                                   p=p, by=by)
    except ValueError as e:
        return f"not saved: {e}"
    if ok:
        _note_write(about, cite, _data)
    return msg if ok else f"not saved: {msg}"


def _note_write(about, cite, data) -> None:
    """cg265: a ledger line is a write like a note: the session log records it, under the documents it
    cites (the ledger scrubs a line when a document it cites is forgotten, and the log must then clear
    that call's first line too), or under the line's own id when it cites none. Never raises."""
    try:
        from .. import session_log as _sl
        ids = []
        try:
            cites, _err = SV.parse_cites(server_ctx(), cite)
            ids = [str(c["doc_id"]) for c in cites or [] if c.get("doc_id")]
        except Exception:  # noqa: BLE001
            ids = []
        for i in dict.fromkeys(ids or [str((data or {}).get("id") or about or "")]):
            _sl.wrote("ledger", i)
    except Exception:  # noqa: BLE001
        pass


# ── the instructions head ───────────────────────────────────────────────────────────────────

INSTRUCTIONS_LEDGER = ' Start each session with read(doc="@ledger"): the project ledger.'


def instructions_head(max_chars: int = 2800, timeout_s: float = 3.0) -> str:
    """The ledger head for the server's instructions, from a LOG-ONLY read of the memory (the
    backend is still warming up when the client initializes). Empty on any failure or timeout."""
    out: Dict[str, str] = {}

    def work() -> None:
        try:
            from ..profile import resolve_profile
            from ..viewer import _open_log_store
            r = resolve_profile()
            log = _open_log_store(r)
            try:
                led = current(log)
                anchor(_root(r), int(log.head_event_id()))
                out["text"] = R.render_brief(led, memory=r.name, cap=max_chars)
            finally:
                log.close()
        except Exception:  # noqa: BLE001 - instructions never fail a session start
            out["text"] = ""
    t = threading.Thread(target=work, name="canongraph-ledger-head", daemon=True)
    t.start()
    t.join(timeout_s)
    return out.get("text", "")


def consolidate_quietly() -> None:
    """The startup consolidation pass (deterministic duplicate merges). Never raises."""
    S = _S()
    try:
        if os.getenv("CG_READ_ONLY") == "1":
            return
        ctx = server_ctx()
        ctx.actor, ctx.origin = "consolidation", "consolidation"
        CO.run(ctx)
    except Exception:  # noqa: BLE001
        S.logger.debug("ledger consolidation skipped", exc_info=True)
