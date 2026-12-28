"""`canongraph templates ...` — the person's view of their template library.

    canongraph templates add <file> [--name N] [--description D] [--tag T]... [--replace]
    canongraph templates list [--tag T] [--kind K]
    canongraph templates show <name> [--at layouts|slides|...] [--cap N]
    canongraph templates remove <name>
    canongraph templates samples                       install the three fictional samples
    canongraph templates fill <name> --spec spec.json [--out path] [--file-name N]
    canongraph templates outputs [--stale]             what was built from templates, and what is stale

add / list / show / remove / samples need no memory. fill and outputs use the resolved memory (its
documents check the citations; its outputs/ folder and event log keep the build) and are LOG-STORE-ONLY.
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any

ACTIONS = ("add", "list", "show", "remove", "samples", "fill", "outputs")


def add_parser(sub, add_global_flags) -> None:
    p = sub.add_parser("templates", help="your templates library: decks, memos, models, house style; "
                                         "fill them from a memory's cited facts")
    add_global_flags(p, subparser=True)
    p.add_argument("action", choices=ACTIONS)
    p.add_argument("target", nargs="?", help="a file (add) or a template name")
    p.add_argument("--name", default=None)
    p.add_argument("--description", default="")
    p.add_argument("--tag", action="append", default=None)
    p.add_argument("--kind", default=None, choices=("pptx", "docx", "xlsx", "text"))
    p.add_argument("--replace", action="store_true")
    p.add_argument("--at", default=None, help="show: one part of the structure")
    p.add_argument("--cap", type=int, default=None)
    p.add_argument("--spec", default=None, help="fill: a JSON file (or '-' for stdin)")
    p.add_argument("--out", default=None, help="fill: write here instead of the memory's outputs/")
    p.add_argument("--file-name", default=None, dest="file_name")
    p.add_argument("--stale", action="store_true")
    p.add_argument("--json", action="store_true")


def _emit(args, obj: Any) -> int:
    err = isinstance(obj, dict) and obj.get("error")
    if getattr(args, "json", False) or not isinstance(obj, str):
        print(json.dumps(obj, indent=1, default=str), file=sys.stderr if err else sys.stdout)
    else:
        print(obj)
    return 1 if err else 0


def run(args, open_log) -> int:
    from . import service as SV
    act = args.action
    if act == "add":
        if not args.target:
            print("name the file to add.", file=sys.stderr)
            return 2
        # cg368: template_add keeps the same line as ingest_file; the person at a terminal names their
        # own file (the same isatty test as `ingest`), a script or an agent shelling out does not
        import contextlib
        from .. import server as _S
        with (_S.explicit_ingest_grant() if sys.stdin.isatty() else contextlib.nullcontext()):
            return _emit(args, SV.template_add(args.target, name=args.name, description=args.description,
                                               tags=args.tag, replace=args.replace))
    if act == "list":
        r = SV.template_list(tag=(args.tag or [None])[0], kind=args.kind)
        if args.json:
            return _emit(args, r)
        for m in r["templates"]:
            print(f"{m['name']}  [{m['kind']}]  {m['description']}  {','.join(m['tags'])}".rstrip())
        if not r["templates"]:
            print("No templates yet. `canongraph templates samples` installs three fictional ones.")
        return 0
    if act == "show":
        if not args.target:
            print("name the template.", file=sys.stderr)
            return 2
        return _emit(args, SV.template_show(args.target, at=args.at, max_chars=args.cap))
    if act == "remove":
        return _emit(args, SV.template_remove(args.target or ""))
    if act == "samples":
        return _emit(args, SV.template_samples())
    if os.getenv("CG_READ_ONLY") == "1" and act == "fill":
        print("CG_READ_ONLY=1: filling records an output; unset it to allow.", file=sys.stderr)
        return 3
    log, r = open_log(args)
    try:
        dd = getattr(r, "data_dir", None)
        from ..profile import configured_actor
        ctx = SV.Ctx(store=log, outputs_dir=os.path.join(dd, "outputs") if dd else None,
                     actor=configured_actor(getattr(r, "meta", None) or {}) or "user", data_dir=dd)
        SV.use_ctx(ctx)
        try:
            if act == "outputs":
                return _emit(args, SV.template_outputs(stale_only=args.stale))
            if not args.target or not args.spec:
                print("usage: canongraph templates fill <name> --spec spec.json [--out path]", file=sys.stderr)
                return 2
            raw = sys.stdin.read() if args.spec == "-" else open(args.spec, encoding="utf-8").read()
            return _emit(args, SV.template_fill(args.target, raw, name=args.file_name, out=args.out))
        finally:
            SV.use_ctx(None)
    finally:
        try:
            log.close()
        except Exception:  # noqa: BLE001
            pass
