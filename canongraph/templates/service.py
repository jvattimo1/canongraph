"""The actions behind the templates library, one set of functions for every caller:

    manage(action="template_add"|"template_list"|"template_show"|"template_remove"|
                   "template_fill"|"template_outputs"|"template_samples", args={...})
    read(doc="@template:<name>" [, at=...])        the structure, compact and capped
    canongraph templates add|list|show|remove|fill|outputs|samples        (the CLI)

Templates are per user (under the CanonGraph home, outside every memory). A fill reads nothing
from the memory itself: the agent gathers cited facts with search / read / run_script and passes
them in the fill spec; the engine checks each citation against the memory (does the document
exist, does the quote appear in it) and records what it built."""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import uuid
import zipfile
from typing import Any, Callable, Dict, List, Optional

from . import fill as FILL
from . import outputs as OUT
from . import store as TS
from . import structure as ST

TEMPLATE_DOC = "@template:"
LIST_DOC = "@templates"
DEFAULT_CAP = 4000
_OUT_EXT = {".potx": ".pptx", ".dotx": ".docx", ".xltx": ".xlsx", ".xltm": ".xlsm"}
def _S():
    from .. import server
    return server


class Ctx:
    """The memory a fill is made against (None store = no citation checks, no record)."""

    def __init__(self, store=None, outputs_dir: Optional[str] = None, actor: str = "assistant",
                 data_dir: Optional[str] = None):
        self.store, self.outputs_dir, self.actor, self.data_dir = store, outputs_dir, actor, data_dir


_CTX: Optional[Ctx] = None


def use_ctx(ctx: Optional[Ctx]) -> None:
    """The CLI binds its own (log-store-only) memory here; the server resolves its own."""
    global _CTX
    _CTX = ctx


def server_ctx() -> Ctx:
    S = _S()
    r = S._resolved()
    dd = getattr(r, "data_dir", None)
    return Ctx(store=S._store(), outputs_dir=os.path.join(dd, "outputs") if dd else None,
               actor=S._actor(), data_dir=dd)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().casefold()


_NO_WORDS = "the quoted words are not in the document text (quote copied exactly?)"
_MARKS = " \"\u201c\u201d\n"
_CELL_IN = re.compile(r"(?:^|\|)\s*\$?[A-Z]{1,3}\$?\d+: ", re.I | re.M)
_CELL_AT = re.compile(r"(?:(.+)!)?\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?", re.I | re.S)


def _no_place(loc: str) -> str:
    return f"the document has no place \"{loc[:60]}\" (copy the locator search or read printed)"


def _sheet_name(s: str) -> str:
    """A sheet's name for comparing: Excel takes "FEES" and "Fees" for one, and writes 'Ann''s'!A1."""
    import unicodedata
    s = s.strip()
    if len(s) > 1 and s[0] == s[-1] == "'":
        s = s[1:-1].replace("''", "'")
    return _norm(unicodedata.normalize("NFC", s))


class _Checker:
    """Checks a citation against the memory and collects the document versions a fill used."""

    def __init__(self, store):
        self.store = store
        self.sources: Dict[str, Dict[str, str]] = {}
        self._text: Dict[str, str] = {}
        self._mirrors: Dict[str, Any] = {}

    def __call__(self, c: Dict[str, str]) -> Optional[str]:
        if self.store is None:
            return None
        from ..slim import _resolve_doc
        did, cands = _resolve_doc(self.store, c["doc"])
        if did is None:
            return ("matches several documents (" + ", ".join(cands[:4]) + ")") if cands \
                else "no such document in this memory"
        c["doc"] = did
        try:
            vs = self.store.document_versions(did)
        except Exception:  # noqa: BLE001
            vs = []
        entry = self.sources.setdefault(did, {"doc_id": did})
        if vs:
            entry["version_id"] = vs[-1]["document_version_id"]
        if c.get("loc") and not entry.get("loc"):
            entry["loc"] = c["loc"][:80]
        q, placed = c.get("quote"), False
        if q:
            said = self._cells(did, c.get("loc") or "", q)
            if said:
                return said
            placed = said == ""
        if q and not placed:
            if did not in self._text:
                d = self.store.get_document(did) or {}
                self._text[did] = _norm(d.get("text") or "")
            tries = (_norm(q), _norm(q.strip("\"'\u201c\u201d\u2018\u2019")))
            if _CELL_IN.search(q.strip(_MARKS)):                       # "B5: 1" is not in "B5: 123456"
                found = any(re.search(rf"(?<!\w){re.escape(t)}(?!\w|[.,]\d)", self._text[did]) for t in tries)
            else:
                found = any(t in self._text[did] for t in tries)
            if not found:
                return _NO_WORDS
        if c.get("loc") and not placed and not self._has_place(did, c["loc"]):
            return _no_place(c["loc"])
        return None

    def _mirror(self, did: str):
        from .. import mirror, slim
        m = self._mirrors.get(did)
        if m is None:
            _s, assets, data_dir = slim._mirror_ctx()
            m = self._mirrors[did] = mirror.get(self.store, assets, data_dir, did, write=False)
        return m

    def _cells(self, did: str, loc: str, quote: str) -> Optional[str]:
        """A quote of workbook cells as `read` shows them ("A5: Total | B5: 500000"): each address must hold
        exactly those words, on the sheet and in reach of the cells the citation names. "" = it does, a
        reason = it does not, None = not such a quote, or not a workbook."""
        from .. import mirror
        from ..slim import _place_tries
        try:
            quote = quote.strip()
            if quote[:1] in ('"', "\u201c"):               # one mark round the whole quote; a closing one
                quote = quote[1:].rstrip()                # alone is the cell's own (B3: 24")
                quote = quote[:-1].strip() if quote[-1:] in ('"', "\u201d") else quote
            if not _CELL_IN.search(quote):
                return None
            m = self._mirror(did)
            if m is None or m.kind != "sheet":
                return None
            lines = [ln.strip() for ln in quote.split("\n") if ln.strip()]
            said = {(r, c): _norm(s) for ln in lines for r, c, s in mirror._grid_cells(ln)}
            whole = all(re.match(r"[A-Z]{1,3}\d+: ", ln) for ln in lines)
            # one unit is one sheet; the reader adds " (hidden)" to a hidden one
            sheets = [(u.key, {(r, c): _norm(s) for ln in u.text.split("\n") for r, c, s in mirror._grid_cells(ln)})
                      for u in m.units]

            def named(want: str) -> list:
                want = _sheet_name(want)
                return [x for x in sheets if _sheet_name(x[0]) == want] \
                    or [x for x in sheets if _sheet_name(x[0]) == want + " (hidden)"]
            on, at = [], None
            for place in _place_tries(loc):              # as given first, then without search's endings
                on = named(place)
                at = None if on else _CELL_AT.fullmatch(place)
                if at and at[1]:
                    on = named(at[1])
                    if not on:
                        return _NO_WORDS
                if on or at:
                    break

            def near(r: int, c: int) -> bool:
                if not at:
                    return True
                cols = sorted(mirror._col_num(x.upper()) for x in (at[2], at[4] or at[2]))
                rows = sorted((int(at[3]), int(at[5] or at[3])))
                return rows[0] <= r <= rows[1] and cols[0] <= c <= cols[1]

            def holds(held) -> bool:
                if whole and any(near(*k) for k in said) and all(held.get(k) == s for k, s in said.items()):
                    return True                          # else words of one cell that only look like an address
                return any(near(*k) and s.split(": ", 1)[1] == _norm(quote) for k, s in held.items())
            if on:
                return "" if any(holds(held) for _name, held in on) else _NO_WORDS
            true = [name for name, held in sheets if holds(held)]
            if not true:
                return _NO_WORDS
            differs = [name for name, held in sheets if name not in true and any(k in held for k in said)]
            if len(true) > 1 or differs:
                both = [name for name, _held in sheets if name in true + differs]
                cell = at[0] if at else mirror._col_letters(min(said)[1]) + str(min(said)[0]) if said else "A1"
                return ("more than one sheet has that cell ("
                        + ", ".join(both[:4]) + f"): name the right one in loc, as the sheet's name, \"!\" and {cell}")
            # a place that is neither a cell nor a sheet ("row 5") is judged like any other place
            return "" if at or not loc.strip() or self._has_place(did, loc) else _no_place(loc)
        except Exception:  # noqa: BLE001 - what cannot be read is judged by the document's text
            return None

    def knows(self, word: str) -> Optional[bool]:
        """Is the word anywhere in the project's documents? None when that cannot be told."""
        try:
            if self.store is None or not self.store.query("SELECT 1 AS x FROM document LIMIT 1"):
                return None
            table, mq = self.store.fts_match(f'"{word}"')
            return bool(self.store.query(f"SELECT 1 AS x FROM {table} WHERE {table} MATCH ? LIMIT 1", (mq,)))
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _within(m, place: str) -> bool:
        """A cell far outside the sheet's figures, or a minute long after the call ended, is not there."""
        from .. import mirror
        secs = lambda t: sum(int(x) * 60 ** i for i, x in enumerate(reversed(t.split(":"))))  # noqa: E731
        if m.kind == "call" and re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", place):
            turns = [secs(k) for k in m.keys() if re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", k)]
            return not turns or secs(place) <= max(turns) + 600
        cell = re.fullmatch(r".*!\$?([A-Z]{1,3})\$?(\d+)(?::\$?[A-Z]{1,3}\$?\d+)?", place)
        if m.kind == "sheet" and cell:
            picked = mirror.select(m, place)[0]
            used = [c for i in picked for line in m.units[i].text.split("\n") for c in mirror._grid_cells(line)]
            if used:
                return int(cell[2]) <= max(r for r, _c, _s in used) + 20 \
                    and mirror._col_num(cell[1]) <= max(c for _r, c, _s in used) + 10
        return True

    def _has_place(self, did: str, loc: str) -> bool:
        """Lenient: the reader opens it, or every page / slide / line it names exists and every heading
        it names is in the text. What cannot be checked passes."""
        from .. import mirror, slim
        try:
            m = self._mirror(did)
            if m is None:
                return True
            place = slim._place_tries(loc)[-1]
            full = (self.store.get_document(did) or {}).get("text") or ""
            text, lines = _norm(full), full.count("\n") + 1
            if slim._find_place(m, loc)[0]:
                # read falls back to the line number: the heading named must really be in the text
                head = re.fullmatch(r"(.+?), (?:line|para) \d+(?:, pp?\.\d+(?:-\d+)?)?", place)
                if head and m.kind in ("text", "call") and place.lower() not in map(str.lower, m.keys()) \
                        and any(_norm(p) not in text for p in re.split(r"\s*(?: > | · | — )\s*", head[1])
                                if not (m.kind == "call" and _norm(p) == "call details")):   # search's own name
                    return False
                return self._within(m, place)
            for part in re.split(r"\s*(?: > |, | · | — )\s*", place):
                nm = re.fullmatch(r"(pp?\.?|pages?|slides?|line|para|paragraph|row)\s*(\d+)(?:\s*-\s*(\d+))?",
                                  part, re.I)
                if nm:
                    kind, last = nm.group(1).lower(), int(nm.group(3) or nm.group(2))
                    if kind in ("line", "para", "paragraph", "row"):
                        if last > lines:
                            return False
                    elif m.kind in ("pdf", "slides"):
                        if not mirror.select(m, part)[0]:
                            return False
                    elif last > lines:                    # no document has more pages than lines
                        return False
                elif "!" in part:
                    if not mirror.select(m, part)[0] or not self._within(m, part):
                        return False
                elif re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?|turn \d+", part):
                    if m.kind != "call" or not self._within(m, part):
                        return False
                elif re.fullmatch(r"table(?: \d+)?|body|subject(?: line)?|header|footer", part, re.I):
                    continue                              # parts that cannot be looked up
                elif m.kind != "call" and _norm(part) not in text and _norm(part) not in map(_norm, m.keys()):
                    return False
            return True
        except Exception:  # noqa: BLE001 - a place that cannot be read is not called wrong
            return True


# ── actions ─────────────────────────────────────────────────────────────────────────────────

def _brief(m: Dict[str, Any]) -> Dict[str, Any]:
    return {"name": m["name"], "kind": m["kind"], "description": m.get("description", ""),
            "tags": m.get("tags", []), "file": m["file"], "added_at": m.get("added_at")}


def template_add(path: str, name: Optional[str] = None, description: str = "",
                 tags: Optional[List[str]] = None, replace: bool = False) -> Dict[str, Any]:
    """Store a template (pptx/potx, docx/dotx, xlsx/xltx, or a text/markdown file) in the user's
    templates library, outside every memory. name defaults to the file name; description and tags
    say what it is for. replace=true overwrites a template of the same name."""
    try:
        if isinstance(tags, str):
            tags = [t for t in re.split(r"[,\s]+", tags) if t]
        # cg368: the same line as `ingest_file` (and as the REST route always drew): a path named by a
        # caller is read only inside the allowed folders, never a hidden one or the app's own
        from .. import server as _S
        try:
            path = _S._confine_ingest_path(str(path or ""))
        except _S.IngestPathRefused as e:
            return {"error": str(e), "reason": e.reason}
        m, st = TS.add_with_structure(path, name=name, description=description, tags=tags,
                                      replace=bool(replace))
    except (TS.TemplateError, OSError) as e:
        return {"error": str(e)}
    toks = st.get("tokens", [])
    return {"added": _brief(m), "fields": toks[:40] + ([f"...and {len(toks) - 40} more"] if len(toks) > 40 else []),
            "next": f'read(doc="@template:{m["name"]}") shows its structure'}


def template_list(tag: Optional[str] = None, kind: Optional[str] = None) -> Dict[str, Any]:
    """List the stored templates (name, kind, description, tags). Filter by tag or kind."""
    rows = [_brief(m) for m in TS.listing()
            if (not tag or TS.slug(tag) in m.get("tags", [])) and (not kind or m["kind"] == kind)]
    return {"templates": rows, "count": len(rows), "home": TS.root()}


def read_template(ref: str, at: Optional[str] = None, max_chars: Optional[int] = None) -> str:
    """The text behind read(doc="@template:<name>"): the template's structure, compact and capped."""
    name = ref[len(TEMPLATE_DOC):] if ref.casefold().startswith(TEMPLATE_DOC) else ref
    cap = max(500, min(int(max_chars or DEFAULT_CAP), 12000))
    if not name.strip():
        rows = TS.listing()
        if not rows:
            return "No templates yet. Add one: manage(action=\"template_add\", args={\"path\": ...})."
        return "\n".join(f"@template:{m['name']} [{m['kind']}] {m.get('description', '')}".rstrip() for m in rows)
    try:
        m = TS.get(name)
        words = re.fullmatch(r"text(?::(\d+))?", (at or "").strip().lower())
        if words:
            from . import pieces
            from .lookup import version_of
            return pieces.render(m["name"], TS.path_of(m), m["kind"], int(words[1] or 1), cap, version_of(m))
        st = ST.read_structure(TS.path_of(m), m["kind"])
    except (TS.TemplateError, OSError, ValueError) as e:
        return str(e)
    return ST.render_compact(m, st, cap, at)


def template_show(name: str, at: Optional[str] = None, max_chars: Optional[int] = None) -> str:
    """The structure of one template (same text as read(doc="@template:<name>")): pptx layouts and
    placeholders, docx headings / content controls / bookmarks / tables, xlsx sheets / named ranges
    / input vs formula cells, text {{placeholders}}. at narrows it to one part; at="text" lists every
    paragraph with its number (a finished sample with no fields is filled by those: "p:<n>")."""
    return read_template(TEMPLATE_DOC + str(name), at, max_chars)


def template_remove(name: str) -> Dict[str, Any]:
    """Remove a template from the library (outputs already built from it stay)."""
    try:
        m = TS.remove(name)
    except TS.TemplateError as e:
        return {"error": str(e)}
    return {"removed": m["name"]}


def template_samples(install: bool = True) -> Dict[str, Any]:
    """Install the three fictional sample templates (a 5-slide project update deck, a 2-page memo,
    a small summary model) so there is something to try on first run."""
    import tempfile
    from . import samples
    tmp = tempfile.mkdtemp(prefix="cg-samples-")
    try:
        built = samples.build_all(tmp)
        added = []
        for nm, p in built.items():
            _k, desc, tags = samples.SAMPLES[nm]
            if not install:
                continue
            try:
                m = TS.add(p, name=nm, description=desc, tags=tags + ["sample"], replace=True)
                added.append(m["name"])
            except TS.TemplateError as e:
                return {"error": str(e)}
        return {"installed": added}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _compact_report(rep: Dict[str, Any], cap: int = 12) -> Dict[str, Any]:
    out = {"ok": rep["ok"], "filled": len(rep["filled"]), "citations": rep["citations"]}
    if rep.get("reason"):
        out["reason"] = rep["reason"]
    for k in ("left_as_in_template", "cannot_change", "unfilled", "unused_keys", "overflow", "formula_errors", "warnings",
              "figures_not_in_quote", "uncited"):
        v = rep.get(k) or []
        if v:
            out[k] = v[:cap] + ([f"...and {len(v) - cap} more"] if len(v) > cap else [])
    if rep.get("computed"):
        out["computed"] = dict(list(rep["computed"].items())[:10])
    if rep.get("notes"):
        out["notes"] = rep["notes"]
    return out


def _old_numbers(meta: Dict[str, Any], spec: Dict[str, Any]) -> Optional[str]:
    """Why this spec's paragraph numbers cannot be used: they belong to one version of the sample."""
    from .lookup import version_of
    fields = spec.get("fields")
    numbered = isinstance(fields, dict) and any(str(k).strip().startswith("p:") for k in fields)
    given = spec.get("version")
    if given == version_of(meta) or not (numbered or given):
        return None
    again = f'read(doc="@template:{meta["name"]}", at="text") prints the numbers and the "version" to send in the spec'
    return (f"the sample changed since its paragraphs were read, so nothing was built: {again}" if given else
            f"the \"p:\" numbers need the version of the sample they were read from, so nothing was built: {again}")


def _unique_path(d: str, base: str, ext: str) -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    p = os.path.join(d, f"{base}-{stamp}{ext}")
    i = 2
    while os.path.lexists(p):            # lexists: a dangling link at the name is a name taken
        p = os.path.join(d, f"{base}-{stamp}-{i}{ext}")
        i += 1
    return p


def _place(part: str, dest: str, ext: str) -> str:
    """Copy the built file to `dest`, creating it exclusively (never through a link, never over a
    file); a name taken in the meantime gets the next free one. Returns where it went."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    for _ in range(20):
        try:
            fd = os.open(dest, flags, 0o644)
        except FileExistsError:
            dest = _unique_path(os.path.dirname(dest), os.path.basename(os.path.splitext(dest)[0]), ext)
            continue
        with os.fdopen(fd, "wb") as out, open(part, "rb") as src:
            shutil.copyfileobj(src, out)
        return dest
    raise OSError("no free name for the output")


def template_fill(template: str, spec: Any, name: Optional[str] = None, out: Optional[str] = None) -> Dict[str, Any]:
    """Fill a template from a fill spec and write a real file under the memory's outputs/ folder.
    spec = {"fields": {"<key>": "text" | 12.5 | ["bullet", ...] | {"text"|"bullets"|"rows"|"value",
    "format", "cites": ["doc · locator", {"doc", "loc", "quote"}]}}, "slides": [...] (pptx: new slides
    from layouts), "sources_slide"/"sources_section": true}. Keys are the template's {{tokens}},
    content-control tags and bookmarks (docx), "table:<n>" (docx) / "table:<shape name>" (pptx) /
    "table:<TableName>" (xlsx) for rows, "p:<n>" for a paragraph of a finished sample (read at="text"
    numbers them and prints the "version" to send beside "fields"; null takes it out; {"text", "link":
    {"text", "url"}} puts a link in it), "Sheet!B3", a named range (xlsx). read(doc="@template:<name>")
    lists them. pptx: a slides entry may give "after": n (template slide) or "slide": n (edit it), and
    "remove": [n] drops template slides. name = the output's file name (default: the template's); out = an explicit path
    instead of outputs/. Returns the path and a validation report (unfilled placeholders,
    overflow, formula errors, unchecked or unfound citations). A cited figure its quote does not give
    is listed in figures_not_in_quote to be looked at; that alone does not make ok false, since a
    figure worked out from cited inputs is normal. "source_marks": false keeps [n] off the pages (a deck then has its sources in the speaker
    notes only). cannot_change lists sample content this tool cannot reach (pictures, chart data): tell
    the person, do not build again for it. The build is recorded so
    what_changed can say when it goes stale. out=<path> (optional) names where the file goes instead: a file that is already there is never
    written over (the output gets its own name beside it; the answer's `output` is where it went), the
    file keeps the template's own type, and a path outside the person's document folders, in a hidden
    folder or in the app's own folders is refused. """
    ctx = _CTX or (server_ctx() if _safe_server() else Ctx())
    try:
        meta = TS.get(template)
    except TS.TemplateError as e:
        return {"error": str(e)}
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except ValueError:
            return {"error": "spec must be a JSON object: {\"fields\": {...}}"}
    if not isinstance(spec, dict):
        return {"error": "spec must be a JSON object: {\"fields\": {...}}"}
    refusal = _write_refusal(ctx)
    if refusal:
        return refusal
    old = _old_numbers(meta, spec)
    if old:
        return {"error": old, "reason": "sample_changed"}
    ext = _OUT_EXT.get(meta["ext"], meta["ext"])
    base = TS.slug(name or meta["name"]) or meta["name"]
    if out:
        dest = os.path.abspath(os.path.expanduser(str(out)))
        # cg371: an AI app naming where the file goes keeps the same line as a file it asks to be read
        # (inside the allowed folders, nothing hidden, never the app's own folders)
        from .. import server as _S
        from ..authz import REQUEST_SURFACE as _SURFACE
        ai_app = _SURFACE.get() == "mcp"
        if ai_app and meta["ext"] in (".xlsm", ".xltm"):
            # s4 M4: a macro workbook carries its macros into the output; an AI app does not get to put
            # one in a folder of its choosing. Without out= it goes to the project's outputs folder.
            return {"error": "this template carries macros, so an AI app may not write it to a path it "
                             "names. Leave out `out` (the file is built in the project's outputs folder), "
                             "or ask the person to build it in the app.",
                    "reason": "macro_workbook"}
        if ai_app:
            try:
                dest = _S._confine_ingest_path(dest)
            except _S.IngestPathRefused as e:
                return {"error": str(e).replace("refusing to read that path", "refusing to write to that path"),
                        "reason": e.reason}
        if os.path.isdir(dest):
            dest = _unique_path(dest, base, ext)
        else:
            stem, e = os.path.splitext(dest)
            if e.lower() in _OUT_EXT or not e:
                dest = stem + ext
            elif ai_app and e.lower() != ext:
                # cg371 review M1: an AI app does not choose what KIND of file is made (a text template
                # filled to "conftest.py" or "x.command" is a program, written from a document's words)
                dest = dest + ext
            # cg371: a file that is already there is never written over, and so never removed when a
            # fill fails (the clean-up below deleted whatever sat at `dest`): the output gets its own name
            if os.path.lexists(dest):
                dest = _unique_path(os.path.dirname(dest), os.path.basename(os.path.splitext(dest)[0]), ext)
    else:
        if not ctx.outputs_dir:
            return {"error": "no memory is open to keep outputs in; pass out=<path>"}
        os.makedirs(ctx.outputs_dir, exist_ok=True)
        dest = _unique_path(ctx.outputs_dir, base, ext)
    checker = _Checker(ctx.store)
    # cg371 review M2: the file is built under a name of its own and then PUT at `dest` in one step
    # that fails if anything is there (a file, a link) - so nothing that appeared while the fill ran
    # is written over, followed or removed. A name taken meanwhile gets the next free one.
    part = os.path.join(os.path.dirname(dest) or ".", f".cg-fill-{uuid.uuid4().hex[:10]}{ext}")
    try:
        rep, book = FILL.fill(TS.path_of(meta), meta["kind"], spec, part, checker, checker.knows)
        dest = _place(part, dest, ext)
    except (ValueError, KeyError, IndexError, OSError, zipfile.BadZipFile) as e:
        return {"error": f"fill failed: {type(e).__name__}: {str(e)[:300]}"}
    finally:
        try:
            if os.path.lexists(part):
                os.unlink(part)
        except OSError:
            pass
    res: Dict[str, Any] = {"output": dest, "file": os.path.basename(dest), "template": meta["name"],
                           "validation": _compact_report(rep)}
    if ctx.store is not None:
        oid = "o" + __import__("hashlib").sha1((dest + str(time.time())).encode()).hexdigest()[:8]
        try:
            OUT.record(ctx.store, ctx.actor, template=meta["name"], kind=meta["kind"],
                       file=os.path.basename(dest), sources=list(checker.sources.values()),
                       citations=len(book.items), validation=rep, output_id=oid, job=None if out else base)
            res["recorded"] = oid
            res["sources"] = sorted(checker.sources)
        except Exception as e:  # noqa: BLE001 - the file is built; say the record failed
            res["warning"] = f"built, but could not record it: {type(e).__name__}"
    return res


def _safe_server() -> bool:
    try:
        _S()._resolved()
        return True
    except Exception:  # noqa: BLE001
        return False


def _write_refusal(ctx: Ctx) -> Optional[Dict[str, Any]]:
    if ctx.store is None:
        return None
    try:
        return _S()._data_write_refusal("template_fill")
    except Exception:  # noqa: BLE001
        return None


def template_outputs(stale_only: bool = False) -> Dict[str, Any]:
    """The outputs built from templates in this memory, newest first, each with the template, its
    sources and whether it is stale (a source changed or was removed since it was built)."""
    ctx = _CTX or server_ctx()
    rows = []
    for r in OUT.jobs(ctx.store):
        if stale_only and not r["status"]["stale"]:
            continue
        rows.append({"file": r["file"], "template": r["template"], "built": r["at"],
                     "sources": [s["doc_id"] for s in r.get("sources", [])],
                     "stale": r["status"]["stale"], "changed": r["status"]["changed"],
                     "removed": r["status"]["removed"], "valid": r["validation"]["ok"],
                     **({"earlier_versions": [e["file"] for e in r["earlier"]]} if r["earlier"] else {})})
    return {"outputs": rows, "count": len(rows),
            "folder": ctx.outputs_dir}


def panel_export(name: str, format: str = "xlsx") -> Dict[str, Any]:
    """Send a saved PANEL to a file the person can open: format = "xlsx" (a sheet with a Source
    column per row, plus an About sheet) or "csv". The panel is run fresh; one that has problems or
    is withheld is refused. The file is written under the project's outputs/ folder and recorded
    like any built output (the person finds it in the app's Outputs list or Panels screen)."""
    from .. import panel_export as PE
    try:
        return PE.export(_S(), name, format)
    except PE.ExportError as e:
        return {"error": str(e), "code": e.code}


# ── the manage table ────────────────────────────────────────────────────────────────────────

ACTIONS = {"template_add": (template_add, "write"), "template_list": (template_list, "read"),
           "template_show": (template_show, "read"), "template_remove": (template_remove, "write"),
           "template_fill": (template_fill, "write"), "template_outputs": (template_outputs, "read"),
           "template_samples": (template_samples, "write"),
           "panel_export": (panel_export, "write")}


def manage_actions(role_guard: Callable[[Any, str], Any]) -> Dict[str, Any]:
    """{action: (callable, kind, required_role)} for slim.manage. A write is role-guarded like every
    other write verb; the reads are plain."""
    out = {}
    for nm, (fn, kind) in ACTIONS.items():
        if kind == "write":
            out[nm] = (role_guard(fn, "writer"), "write", "writer")
        else:
            out[nm] = (fn, "read", "")
    return out
