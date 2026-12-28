"""`canongraph ledger ...` — the person's view of the ledger and their edits, LOG-STORE-ONLY (the
ledger materializes nothing, so the CLI never opens the graph and runs beside a live server).

    canongraph ledger [show]                    the ledger as the agent sees it at session start
    canongraph ledger session-start             the SessionStart hook's payload (silent when empty)
    canongraph ledger line <id> | history | calibration
    canongraph ledger add <kind> <text> [--cite C]... [--project P] [--about ID] [--p X] [--by D]
    canongraph ledger edit <id> <text>          a new version of the line (the old one stays in history)
    canongraph ledger drop <id> <reason>        retire a line (kept in history)
    canongraph ledger for|against <hyp id> <text> --cite C
    canongraph ledger verdict <hyp id> "supported: why"
    canongraph ledger outcome <pred id> yes|no --cite C
    canongraph ledger undo [<id>]               take back the newest change (on that line)
    canongraph ledger redo [<id>]               take back the newest undo (the change is back)
    canongraph ledger how | projects            every "how we work" line / every project's summary
    canongraph ledger consolidate [--dry-run]
    canongraph ledger share on|off              share this memory's lessons with your other memories
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Any, List, Optional

from . import consolidate as CO
from . import render as R
from . import service as SV
from .fold import current, read_events, undone_ops
from .session import anchor, shared_lessons

ACTIONS = ("show", "session-start", "line", "history", "calibration", "how", "projects", "add",
           "edit", "drop", "for", "against", "verdict", "outcome", "undo", "redo", "consolidate",
           "share")
WRITES = ("add", "edit", "drop", "for", "against", "verdict", "outcome", "undo", "redo",
          "consolidate", "share")


def add_parser(sub, add_global_flags) -> None:
    p = sub.add_parser("ledger", help="the project ledger: what sessions concluded, decided and left "
                                      "open, hypotheses, forecasts (log-store-only)")
    add_global_flags(p, subparser=True)
    p.add_argument("action", nargs="?", default="show", choices=ACTIONS)
    p.add_argument("rest", nargs="*", help="the action's arguments (an id, a kind, the text)")
    p.add_argument("--cite", action="append", default=None,
                   help='"document · locator" or "user" (repeatable)')
    p.add_argument("--project", default=None)
    p.add_argument("--about", default=None, help="the line this revises / answers")
    p.add_argument("--p", type=float, default=None, help="a forecast's probability (outcome: 1 or 0)")
    p.add_argument("--by", default=None, help="a forecast's resolution date or quarter")
    p.add_argument("--cap", type=int, default=None, help="character budget of the rendered ledger")
    p.add_argument("--json", action="store_true")
    p.add_argument("--dry-run", action="store_true", dest="dry_run")


def _ctx(log, r) -> SV.Ctx:
    from ..profile import configured_actor
    from ..slim import _resolve_doc

    def ver(doc_id: str) -> Optional[str]:
        try:
            vs = log.document_versions(doc_id)
        except Exception:  # noqa: BLE001
            return None
        return vs[-1]["document_version_id"] if vs else None
    actor = configured_actor(getattr(r, "meta", None) or {}) or "user"
    return SV.Ctx(store=log, actor=actor, session="cli-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime()),
                  origin="user", resolve_doc=lambda ref: _resolve_doc(log, ref), doc_version=ver)


def _since_docs(log, r) -> Optional[str]:
    root = getattr(r, "root", None) or getattr(r, "data_dir", None)
    prev = anchor(root, int(log.head_event_id()))
    if prev is None:
        return None
    docs: List[str] = []
    for _eid, d in CO._arrivals(log, prev):
        if d not in docs:
            docs.append(d)
    if not docs:
        return "No new documents since the last session."
    return (f"{len(docs)} new or updated document(s) since the last session: " + ", ".join(docs[:8])
            + (" …" if len(docs) > 8 else "") + " — call what_changed for what they changed.")


def _out(args, ok: bool, msg: str, data: Any = None) -> int:
    if getattr(args, "json", False):
        print(json.dumps({"ok": ok, "message": msg, **({"data": data} if data else {})}, default=str))
    else:
        print(msg, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


def run(args, open_log) -> int:
    act = args.action or "show"
    rest = list(args.rest or [])
    if act in WRITES:
        if os.getenv("CG_READ_ONLY") == "1":
            print("CG_READ_ONLY=1: the ledger is read-only here.", file=sys.stderr)
            return 3
        from .. import server as _S                 # the same gate the server's writes use
        refusal = _S._data_write_refusal("remember")
        if refusal is not None:
            print(f"not saved: {refusal['error']}", file=sys.stderr)
            return 3
    log, r = open_log(args)
    try:
        led = current(log)
        if act in ("show", "session-start"):
            if act == "session-start" and not led.entries:
                return 0                            # silent: nothing recorded yet
            flags = CO.flags(log, led)
            since = _since_docs(log, r) if act == "session-start" else None
            text = R.render(led, memory=getattr(r, "name", ""), flags=flags, since=since,
                            shared=shared_lessons(getattr(r, "name", None), led),
                            cap=args.cap or (7000 if act == "session-start" else None))
            if args.json:
                print(json.dumps({"text": text, "chars": len(text), "lines_in_force": len(led.active())}))
            else:
                print(text)
            return 0
        if act == "line":
            got = R.render_line(led, rest[0]) if rest else None
            return _out(args, got is not None, got or "name a line id (the [id] the ledger shows).")
        if act == "history":
            evs = read_events(log)
            print(R.render_history(evs, cap=args.cap, undone=undone_ops(evs)))
            return 0
        if act == "calibration":
            print(R.render_calibration(led))
            return 0
        if act == "how":
            print(R.render_how(led, flags=CO.flags(log, led),
                               shared=shared_lessons(getattr(r, "name", None), led), cap=args.cap))
            return 0
        if act == "projects":
            print(R.render_projects(led))
            return 0
        ctx = _ctx(log, r)
        if act == "add":
            if len(rest) < 2:
                return _out(args, False, "usage: canongraph ledger add <kind> <text> [--cite ...]")
            ok, msg, data = SV.record(ctx, rest[0], " ".join(rest[1:]), about=args.about,
                                      cite=args.cite, project=args.project, p=args.p, by=args.by)
            return _out(args, ok, msg, data)
        if act == "edit":
            if len(rest) < 2 or rest[0] not in led.entries:
                return _out(args, False, "usage: canongraph ledger edit <id> <new text>")
            e = led.entries[rest[0]]
            head = e["versions"][-1]
            ok, msg, data = SV.add_line(ctx, e["type"], " ".join(rest[1:]), about=e["id"],
                                        cite=args.cite if args.cite else None, project=args.project,
                                        p=(args.p if args.p is not None else
                                           head.get("p") if e["type"] == "prediction" else None),
                                        by=args.by or head.get("by"))
            return _out(args, ok, msg, data)
        if act == "drop":
            if len(rest) < 2:
                return _out(args, False, "usage: canongraph ledger drop <id> <reason>")
            return _out(args, *SV.drop_line(ctx, rest[0], " ".join(rest[1:])))
        if act in ("for", "against"):
            if len(rest) < 2:
                return _out(args, False, f"usage: canongraph ledger {act} <hyp id> <text> --cite ...")
            return _out(args, *SV.add_evidence(ctx, act, rest[0], " ".join(rest[1:]), args.cite))
        if act == "verdict":
            if len(rest) < 2:
                return _out(args, False, 'usage: canongraph ledger verdict <hyp id> "supported: why"')
            return _out(args, *SV.set_verdict(ctx, rest[0], " ".join(rest[1:]), args.p))
        if act == "outcome":
            if len(rest) < 2:
                return _out(args, False, "usage: canongraph ledger outcome <pred id> yes|no --cite ...")
            return _out(args, *SV.resolve_prediction(ctx, rest[0], " ".join(rest[1:]), args.cite, args.p))
        if act == "undo":
            ok, msg, data = SV.undo(ctx, rest[0] if rest else None)
            return _out(args, ok, msg, data)
        if act == "redo":
            ok, msg, data = SV.redo(ctx, rest[0] if rest else None)
            return _out(args, ok, msg, data)
        if act == "consolidate":
            p = CO.plan(led)
            if args.dry_run:
                print(json.dumps(p) if args.json else
                      f"would merge {len(p['merge'])} duplicate(s): {p['merge']}; "
                      f"possible contradictions: {p['contradict'] + p['opposite'] + p['reordered']}; "
                      f"may restate (not merged): {p['maybe_dup']}")
                return 0
            ctx.actor, ctx.origin = "consolidation", "consolidation"
            res = CO.run(ctx)
            print(json.dumps(res) if args.json else
                  f"merged {len(res['merged'])} duplicate(s); {len(res['contradictions'])} possible "
                  f"contradiction(s) flagged; {res['lines_in_force']} line(s) in force")
            return 0
        if act == "share":
            if not rest or rest[0] not in ("on", "off"):
                return _out(args, False, "usage: canongraph ledger share on|off")
            return _out(args, *SV.set_share(ctx, rest[0] == "on"))
        return _out(args, False, f"unknown action {act}")
    finally:
        try:
            log.close()
        except Exception:  # noqa: BLE001
            pass
