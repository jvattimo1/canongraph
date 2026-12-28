"""REST for the templates library and the outputs built from it (cg70 app UX).

    GET  /v1/doc-templates                  the library: name, kind, description, tags, size, added
    POST /v1/doc-templates                  {path, name?, description?, tags?, replace?}  add a file
    POST /v1/doc-templates/samples          install the three fictional samples
    POST /v1/doc-templates/remove           {name}  remove a template (outputs already built stay)
    POST /v1/doc-templates/look-up          {name, project?, start?}  the sample's parts and where the
                                            open project has passages on each (reads only)
    POST /v1/doc-templates/request          {name, project?, version?, leave_out?, note?}  the request
                                            for the person's AI app, as text
    GET  /v1/doc-templates/{name}           one template's structure, shaped for display
    GET  /v1/outputs                        what was built from templates in THIS memory, each with
                                            its template, source documents, date and staleness
    POST /v1/outputs/open                   {file, reveal?}  open a built file (or show it in Finder)

`doc-templates`, not `templates`: /v1/templates is the topology starter list. The library is per
user (outside every memory); outputs belong to the open memory. Writes carry the same read-only and
writer-role guards as every write route. A template file is read from a path the page names, so it
goes through the same confinement as ingest_file (inside the home folder, nothing hidden).
`outputs/open` only ever opens a file the memory recorded as an output, resolved inside the
memory's outputs folder: the page cannot use it to open an arbitrary location."""
from __future__ import annotations

import asyncio
import sqlite3
import os
import subprocess
import sys
from typing import Any, Dict, List, Optional

from ..handoff import _one_line
from . import outputs as OUT
from . import service as SV
from . import store as TS
from . import structure as ST

ACCEPTS = sorted(TS.KINDS)
_CAP = 40
NOTE_CAP = 1000
REQUEST_CAP = 100_000        # bytes; the app that is started takes at most 128 KB


def _S():
    from .. import server
    return server


def _guard(S) -> None:
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()


def _row(m: Dict[str, Any]) -> Dict[str, Any]:
    return {"name": m["name"], "kind": m["kind"], "ext": m.get("ext"), "description": m.get("description", ""),
            "tags": m.get("tags", []), "bytes": m.get("bytes"), "added_at": m.get("added_at"),
            "sample": "sample" in (m.get("tags") or [])}


def _items(rows: List[Any], cap: int = _CAP) -> List[Dict[str, str]]:
    out = [{"label": str(a)[:120], "detail": str(b)[:160]} for a, b in rows[:cap]]
    if len(rows) > cap:
        out.append({"label": f"and {len(rows) - cap} more", "detail": ""})
    return out


def display_structure(meta: Dict[str, Any], st: Dict[str, Any]) -> Dict[str, Any]:
    """The template's structure as {facts, groups, fields} for the Templates screen: no markup, short
    strings, every list capped. `fields` are the {{tokens}} an agent fills."""
    k = st["kind"]
    facts: List[Dict[str, str]] = []
    groups: List[Dict[str, Any]] = []

    def group(title: str, rows: List[Any]) -> None:
        if rows:
            groups.append({"title": title, "count": len(rows), "items": _items(rows)})

    if k == "pptx":
        w, h = st.get("slide_size_in") or (None, None)
        if w:
            facts.append({"label": "Slide size", "value": f"{w} x {h} in"})
        fonts = (st.get("theme") or {}).get("fonts") or {}
        if fonts.get("major"):
            facts.append({"label": "Fonts", "value": f"{fonts.get('major')} / {fonts.get('minor')}"})
        facts.append({"label": "Slides in the file", "value": str(len(st.get("slides") or []))})
        group("Layouts and placeholders", [
            (lay["name"], ", ".join(f"{p['name']} ({p['type']})" for p in lay["placeholders"]) or "no placeholders")
            for lay in st.get("layouts") or []])
        group("Slides", [(f"{s['n']}. {s['layout']}", ", ".join(sh["name"] for sh in s["shapes"])) for s in st.get("slides") or []])
        colors = (st.get("theme") or {}).get("colors") or {}
        group("Theme colours", list(colors.items()))
    elif k == "docx":
        pg = st.get("page_in")
        if pg:
            facts.append({"label": "Page size", "value": f"{pg[0]} x {pg[1]} in"})
        group("Headings", [(h["text"], h["style"]) for h in st.get("headings") or []])
        group("Styles in use", [(a, f"used {b} times") for a, b in (st.get("styles") or {}).items()])
        group("Content controls", [(c.get("tag") or c.get("alias") or "(unnamed)", c.get("text") or "")
                                   for c in st.get("content_controls") or []])
        group("Bookmarks", [(b, "") for b in st.get("bookmarks") or []])
        group("Tables", [(f"Table {t['index']}", f"{t['rows']} x {t['cols']}, header {', '.join(map(str, t['header']))}")
                         for t in st.get("tables") or []])
    elif k == "xlsx":
        facts.append({"label": "Sheets", "value": str(len(st.get("sheets") or []))})
        group("Sheets", [(s["name"], f"{s['dims']}: {s['input_count']} input cells, {s['formula_count']} formulas")
                         for s in st.get("sheets") or []])
        group("Named ranges", [(n["name"], n["ref"]) for n in st.get("named_ranges") or []])
        group("Tables", [(t["name"], f"{t['ref']}: {', '.join(map(str, t['headers']))}")
                         for s in st.get("sheets") or [] for t in s.get("tables") or []])
    else:
        facts.append({"label": "Length", "value": f"{st.get('lines', 0)} lines, {st.get('chars', 0)} characters"})
        group("Sections", [(h["text"], f"line {h['line']}") for h in st.get("headings") or []])
    return {"name": meta["name"], "kind": k, "description": meta.get("description", ""),
            "tags": meta.get("tags", []), "facts": facts, "groups": groups,
            "fields": list(st.get("tokens") or [])[:60]}


def outputs_listing() -> Dict[str, Any]:
    """The open memory's built outputs, newest first. Each carries the source documents by NAME (the
    id, which for a file is its name), the build date, whether it is stale and why, and whether the file is
    still on disk. No path leaves the engine: the page asks to open a file by its recorded name."""
    S = _S()
    ctx = SV.server_ctx()
    store = ctx.store
    rows: List[Dict[str, Any]] = []

    def there(file: str) -> bool:
        return bool(ctx.outputs_dir and os.path.isfile(os.path.join(ctx.outputs_dir, file)))
    for r in OUT.jobs(store):
        st = r["status"]
        srcs = []
        for s in r.get("sources") or []:
            gone = s["doc_id"] in st["removed"]
            srcs.append({"doc_id": s["doc_id"], "name": s["doc_id"], "changed": s["doc_id"] in st["changed"], "removed": gone})
        checked = r.get("validation") or {}
        ok, kept = bool(checked.get("ok", True)), checked.get("kept") or {}
        rows.append({"output_id": r.get("output_id"), "file": r["file"], "template": r["template"], "kind": r.get("kind"),
                     "built_at": r.get("at"), "citations": r.get("citations", 0), "sources": srcs,
                     "stale": st["stale"], "valid": ok,
                     # a picture or a chart alone is only counted; one that names the old subject needs a look
                     "look": not ok or bool(kept.get("look")),
                     "kept_pictures": int(kept.get("pictures") or 0), "kept_charts": int(kept.get("charts") or 0),
                     "exists": there(r["file"]),
                     "earlier": [{"file": e["file"], "built_at": e.get("at"), "exists": there(e["file"])} for e in r["earlier"]]})
    return {"outputs": rows, "count": len(rows), "stale": sum(1 for r in rows if r["stale"]),
            "folder_exists": bool(ctx.outputs_dir and os.path.isdir(ctx.outputs_dir))}


def stale_outputs() -> List[Dict[str, Any]]:
    """For the what-changed digest: the outputs whose sources moved, compact."""
    ctx = SV.server_ctx()
    out = []
    for r in OUT.jobs(ctx.store):
        st = r["status"]
        if st["stale"]:
            out.append({"file": r["file"], "template": r["template"], "built_at": r.get("at"),
                        "changed": len(st["changed"]), "removed": len(st["removed"])})
    return out


def _open_command(path: str, reveal: bool) -> Optional[List[str]]:
    if sys.platform == "darwin":
        return ["/usr/bin/open", "-R", path] if reveal else ["/usr/bin/open", path]
    if sys.platform.startswith("linux"):
        return ["xdg-open", os.path.dirname(path) if reveal else path]
    return None


def open_output(file: str, reveal: bool = False) -> Dict[str, Any]:
    """Open (or reveal in the file manager) one RECORDED output. Raises ValueError with a sentence."""
    ctx = SV.server_ctx()
    if not ctx.outputs_dir:
        raise ValueError("this memory has no outputs folder yet")
    name = os.path.basename(str(file or ""))
    if not name or name != file or not any(r["file"] == name for r in OUT.latest(ctx.store)):
        raise ValueError("that is not a file this memory built")
    path = os.path.join(ctx.outputs_dir, name)
    if not os.path.isfile(path):
        raise FileNotFoundError("the file is no longer in the outputs folder")
    cmd = _open_command(path, bool(reveal))
    if cmd is None:
        raise ValueError("opening files is not supported on this system")
    subprocess.run(cmd, check=False, timeout=15)
    return {"opened": name, "revealed": bool(reveal)}


def routes():
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    async def rest_list(request):
        rows = [_row(m) for m in TS.listing()]
        from . import samples
        return JSONResponse({"templates": rows, "count": len(rows), "accepts": ACCEPTS,
                             "samples": {"names": sorted(samples.SAMPLES),
                                         "installed": sorted(r["name"] for r in rows if r["name"] in samples.SAMPLES)}})

    async def rest_add(request):
        S = _S()
        _guard(S)
        body = await S._rest_body(request)
        path = S._require_str(body, "path")
        for k in ("name", "description"):
            if body.get(k) is not None and not isinstance(body[k], str):
                raise S._RestError(400, f"'{k}' must be a string")
        try:
            resolved = S._confine_ingest_path(path)
        except S.IngestPathRefused as e:
            raise S._RestError(400, str(e), reason=e.reason)
        from ..lanes import light       # cg156: a template is outside every project: never queued
        # One line when an add arrives and one when it ends (2 Dec 2026: a row said "Adding..." for
        # half an hour with the engine idle and nothing to say whether the request ever arrived).
        # The file's type and size only: a template's name can be a client's.
        import os as _os
        import time as _time
        t0 = _time.monotonic()
        try:
            from .. import enginelog as _elog
            _elog.event("template_add", stage="start",
                        kind=_os.path.splitext(resolved)[1].lower() or "?",
                        bytes=_os.path.getsize(resolved) if _os.path.exists(resolved) else -1)
        except Exception:  # noqa: BLE001
            _elog = None
        ok = False
        try:
            out = await light(SV.template_add, resolved, body.get("name") or None,
                              body.get("description") or "", body.get("tags"), bool(body.get("replace")))
            ok = not out.get("error")
        finally:
            try:
                if _elog is not None:
                    _elog.event("template_add", stage="end", ok=ok,
                                seconds=round(_time.monotonic() - t0, 2))
            except Exception:  # noqa: BLE001
                pass
        if out.get("error"):
            raise S._RestError(400, out["error"], reason="template_refused")
        return JSONResponse(out)

    async def rest_samples(request):
        S = _S()
        _guard(S)
        out = await asyncio.to_thread(SV.template_samples)
        if out.get("error"):
            raise S._RestError(400, out["error"])
        return JSONResponse(out)

    def _asked(S, body):
        """The template a look-up or a request names, for the project the page shows."""
        name, project = S._require_str(body, "name"), body.get("project")
        active = S._resolved().name
        if project is not None and project != active:
            raise S._RestError(409, "another project is open now", reason="project_changed")
        try:
            return TS.get(name), active
        except TS.TemplateError as e:
            raise S._RestError(404, str(e), reason="unknown_template")

    async def _aside(active, fn, *args):
        """On the look-up's own thread, with the request's own project and role."""
        import contextvars
        from . import lookup as LU
        S, ctx = _S(), contextvars.copy_context()
        try:
            return await asyncio.get_running_loop().run_in_executor(LU.pool(), lambda: ctx.run(fn, *args))
        except Exception as e:                       # noqa: BLE001 - a damaged file raises whatever its reader raises
            if S._resolved().name != active:         # the project was closed under the read
                raise S._RestError(409, "another project is open now", reason="project_changed")
            if isinstance(e, sqlite3.Error):
                raise S._RestError(503, "the project's search index could not be read just now", reason="index_unavailable")
            raise S._RestError(400, f"cannot read this template: {_one_line(e)}", reason="unreadable")

    async def rest_look_up(request):
        S = _S()
        from . import lookup as LU
        body = await S._rest_body(request)
        start = body.get("start", 0)
        if not isinstance(start, int) or isinstance(start, bool) or start < 0:
            raise S._RestError(400, "'start' must be a number from 0")
        meta, active = _asked(S, body)
        out = await _aside(active, lambda: LU.run(meta, S._store(), start))
        if S._resolved().name != active:             # the person moved on while it ran
            raise S._RestError(409, "another project is open now", reason="project_changed")
        return JSONResponse({**out, "project": active})

    async def rest_request(request):
        S = _S()
        from . import lookup as LU
        from ..handoff import build_sample_prompt
        body = await S._rest_body(request)
        meta, active = _asked(S, body)
        note, leave = body.get("note") or "", body.get("leave_out") or []
        if not isinstance(note, str) or len(note) > NOTE_CAP:
            raise S._RestError(400, f"the note can be at most {NOTE_CAP} characters", reason="note_too_long")
        lists = {"leave_out": leave, "not_found": body.get("not_found") or [], "not_looked": body.get("not_looked") or []}
        for k, v in lists.items():
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise S._RestError(400, f"'{k}' must be a list of part ids")
        marks = body.get("source_marks")
        if marks is not None and not isinstance(marks, bool):
            raise S._RestError(400, "'source_marks' must be true or false")
        changed = S._RestError(409, "the sample changed since you chose its parts", reason="sample_changed")
        if body.get("version", LU.version_of(meta)) != LU.version_of(meta):
            raise changed
        parts, more = await _aside(active, LU.parts_of, meta)
        by = {p["id"]: p for p in parts}
        if any(x not in by for v in lists.values() for x in v):
            raise changed
        if parts and not more and len(set(leave)) == len(parts):
            raise S._RestError(400, "every part is left out, so there is nothing to make", reason="nothing_left")
        out, none, later = (set(lists[k]) for k in ("leave_out", "not_found", "not_looked"))
        text = build_sample_prompt(active, meta["name"], meta["kind"], note=note,
                                   leave_out=[p["how"] for p in parts if p["id"] in out],
                                   not_found=[p["how"] for p in parts if p["id"] in none - out],
                                   not_looked=[p["how"] for p in parts if p["id"] in later - out - none],
                                   source_marks=marks)
        if len(text.encode("utf-8")) > REQUEST_CAP:
            raise S._RestError(400, "the request is too long to hand over: the sample has very long field names, or "
                                    "too many parts are left out", reason="request_too_long")
        return JSONResponse({"request": text, "template": meta["name"], "project": active})

    async def rest_remove(request):
        S = _S()
        _guard(S)
        body = await S._rest_body(request)
        out = SV.template_remove(S._require_str(body, "name"))
        if out.get("error"):
            raise S._RestError(404, out["error"], reason="unknown_template")
        return JSONResponse(out)

    async def rest_show(request):
        S = _S()
        try:
            meta = TS.get(request.path_params["name"])
            st = await asyncio.to_thread(ST.read_structure, TS.path_of(meta), meta["kind"])
        except TS.TemplateError as e:
            raise S._RestError(404, str(e), reason="unknown_template")
        except (OSError, ValueError) as e:
            raise S._RestError(400, f"cannot read this template: {e}", reason="unreadable")
        return JSONResponse(display_structure(meta, st))

    async def rest_outputs(request):
        return JSONResponse(await asyncio.to_thread(outputs_listing))

    async def rest_open(request):
        S = _S()
        _guard(S)  # it starts a program on this machine: a write for the guards' purposes
        body = await S._rest_body(request)
        try:
            return JSONResponse(await asyncio.to_thread(open_output, S._require_str(body, "file"), bool(body.get("reveal"))))
        except FileNotFoundError as e:
            raise S._RestError(404, str(e), reason="missing_file")
        except ValueError as e:
            raise S._RestError(400, str(e))

    return [Route("/v1/doc-templates", rest_list, methods=["GET"]),
            Route("/v1/doc-templates", rest_add, methods=["POST"]),
            Route("/v1/doc-templates/samples", rest_samples, methods=["POST"]),
            Route("/v1/doc-templates/remove", rest_remove, methods=["POST"]),
            Route("/v1/doc-templates/look-up", rest_look_up, methods=["POST"]),
            Route("/v1/doc-templates/request", rest_request, methods=["POST"]),
            Route("/v1/doc-templates/{name}", rest_show, methods=["GET"]),
            Route("/v1/outputs", rest_outputs, methods=["GET"]),
            Route("/v1/outputs/open", rest_open, methods=["POST"])]
